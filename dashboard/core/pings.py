"""`manage.py collect --pings`: drain the Ping spool, fetching only the Work item or Run each file names."""

import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils import timezone

from .collect import Collector, _run_fields, bump_stamp, store
from .github import Client, GitHubError
from .models import EtagCache, Event, Run, WorkItem

# `<owner>__<repo>__<issue|run>__<n>`; a repo name may hold `_`, so the repo is matched lazily.
_NAME = re.compile(r"^([A-Za-z0-9-]+)__([A-Za-z0-9._-]+?)__(issue|run)__(\d+)$")


def parse_name(name: str) -> tuple[str, str, int] | None:
    """(repo, "issue" or "run", number) of a spool file, or None for a malformed name."""
    m = _NAME.match(name)
    return (f"{m.group(1)}/{m.group(2)}", m.group(3), int(m.group(4))) if m else None


def _differs(row: Any, defaults: dict[str, Any]) -> bool:
    return any(getattr(row, k) != v for k, v in defaults.items())


def _store(model: type[WorkItem] | type[Run], lookup: dict[str, Any], defaults: dict[str, Any], fetched_at: datetime) -> bool:
    """Write under the `fetched_at` guard; True when the row is new or now holds other data."""
    before = model.objects.filter(**lookup).first()
    if before is not None and before.fetched_at is not None and before.fetched_at > fetched_at:
        return False
    changed = before is None or _differs(before, defaults)
    store(model, lookup, defaults, fetched_at)
    return changed


def write_item(collector: Collector) -> bool:
    """Write what one Ping fetched in one transaction: the rows, the merged ETags, then the stamp if a row changed.

    No Collection row, so the timer's `since` point and Metrics are untouched.
    """
    client = collector.client
    with transaction.atomic():
        changed = False
        items: dict[tuple[str, int], WorkItem] = {}
        for d in collector.items:
            defaults = {"kind": d.kind, **d.fields}
            changed |= _store(WorkItem, {"repo": d.repo, "number": d.number}, defaults, d.fetched_at)
            items[(d.repo, d.number)] = WorkItem.objects.get(repo=d.repo, number=d.number)
            before = Event.objects.count()
            Event.objects.bulk_create([Event(work_item=items[(d.repo, d.number)], **e) for e in d.events], ignore_conflicts=True)
            changed |= Event.objects.count() != before
        for r in collector.runs:
            linked = items.get((r.repo, r.number)) or WorkItem.objects.filter(repo=r.repo, number=r.number).first()
            existing = Run.objects.filter(run_id=r.run_id, job=r.job).first()
            defaults = {"repo": r.repo, "kind": r.kind, "work_item": linked, **_run_fields(r, existing)}
            changed |= _store(Run, {"run_id": r.run_id, "job": r.job}, defaults, r.fetched_at)
        for url, (etag, body) in client.trimmed_cache().items():
            EtagCache.objects.update_or_create(url=url, defaults={"etag": etag, "body": body})
        if changed:
            bump_stamp()
    return changed


def collect_ping(client: Client, board: str, repos: list[str], repo: str, what: str, number: int) -> tuple[bool, float]:
    """Fetch one Work item or Run and write it. Returns whether a row changed, and when the fetching ended."""
    collector = Collector(client, board, repos, timezone.now(), None, {(w.repo, w.number): w.kind for w in WorkItem.objects.all()})
    {"issue": collector.issue_item, "run": collector.run_item}[what](repo, number)
    fetched = time.time()
    return write_item(collector), fetched


def drain(client: Client, board: str, repos: list[str], queue: Path, log: Callable[[str], None]) -> int:
    """Handle every file in the spool, one at a time; returns the number of files taken."""
    names = sorted(p.name for p in queue.iterdir()) if queue.is_dir() else []
    if not names:
        return 0
    try:
        core = client.get("/rate_limit")["resources"]["core"]
        client.remaining, client.limit = core["remaining"], core["limit"]
    except GitHubError:
        pass
    if client.low_rate_limit:
        # The timer covers them; kept files would restart the .path unit again and again.
        for n in names:
            (queue / n).unlink(missing_ok=True)
        log(f"rate limit low: dropped {len(names)} ping(s), the timer covers them")
        return len(names)
    client.cache = {c.url: (c.etag, c.body) for c in EtagCache.objects.all()}
    for name in names:
        path = queue / name
        try:
            arrived = path.stat().st_mtime
        except FileNotFoundError:
            continue
        path.unlink(missing_ok=True)  # before the fetch: a Ping during it writes the file again, for one follow-up run
        target = parse_name(name)
        if target is None or target[0] not in repos:
            continue
        repo, what, number = target
        try:
            changed, fetched = collect_ping(client, board, repos, repo, what, number)
        except Exception as e:  # noqa: BLE001 - one failed item is logged and not retried
            log(f"{repo} {what} {number}: failed, not retried: {e}")
            continue
        fetched_ms, stamped_ms = (round((t - arrived) * 1000) for t in (fetched, time.time()))
        log(f"{repo} {what} {number}: fetched {fetched_ms} ms, stamp {stamped_ms} ms after arrival, {'row changed' if changed else 'no row changed'}")
    return len(names)
