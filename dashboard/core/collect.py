"""The GitHub half of `manage.py collect`: fetch everything first, then write in one short transaction."""

import contextlib
import functools
import io
import json
import re
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .github import Client, GitHubError
from .models import ChangeStamp, Collection, EtagCache, Event, Run, WorkItem

MARGIN = timedelta(minutes=5)
KEEP_COLLECTIONS = timedelta(days=7)
MAX_PAGES = 10
RUN_PAGES = 3
BACKFILL_RUN_PAGES = 10

# Issues that have ever carried one of these are tracked: the factory's labels, and the ones that ask the Owner.
FACTORY_LABELS = frozenset(
    {"needs-triage", "ready-for-agent", "agent-working", "needs-info", "ready-for-human", "grill", "human", "large", "close", "pitch"}
)
# Ordered by precedence: a Board issue carrying several kind labels takes the first (a Security finding stays one when `incident` is added).
BOARD_KINDS = {"security": WorkItem.Kind.SECURITY, "incident": WorkItem.Kind.INCIDENT, "retro": WorkItem.Kind.RETRO, "report": WorkItem.Kind.REPORT}
SWEEP_KINDS = frozenset({"sweep", "security-sweep"})
EVENT_KINDS = frozenset({"labeled", "unlabeled", "closed", "merged", "reopened"})

_BRANCH = re.compile(r"^agent/(?:(incident|retro|report)-)?(\d+)$")
_JOB = re.compile(r"^(triage|implement|audit|retro) \((\d+)\)$")
# The steward's job is a matrix job: `steward (<pr>, <trigger>, <branch>)`.
# A Sweep's job names the swept repo, not a Work item: `sweep (<owner/repo>)`, `security-sweep (<owner/repo>)`.
_SWEEP_JOB = re.compile(r"^(sweep|security-sweep) \(([\w.-]+/[\w.-]+)\)$")
_STEWARD_JOB = re.compile(r"^steward \((\d+)(?:, [^)]*)?\)$")


def origin_of(branch: str, repo: str, board: str) -> tuple[str, int] | None:
    """Where an Agent PR came from: `agent/<n>` is an issue in the same repo, the others are Board issues."""
    m = _BRANCH.match(branch)
    if not m:
        return None
    return (board if m.group(1) else repo, int(m.group(2)))


def parse_job(name: str) -> tuple[str, int | str] | None:
    """(kind, number) of a factory agent job, or None for route, gate, explain and the callers' placeholders.

    The names are `[factory / <caller job> / ]<kind> (<number>)`; the steward's number is the PR's.
    A Sweep has no number: it is `(kind, <owner/repo>)`, the repo it swept.
    """
    parts = name.split(" / ")
    m = _JOB.match(parts[-1])
    if m:
        return m.group(1), int(m.group(2))
    m = _SWEEP_JOB.match(parts[-1])
    if m:
        return m.group(1), m.group(2)
    m = _STEWARD_JOB.match(parts[-1])
    if m:
        return "steward", int(m.group(1))
    return None


def ts(value: str | None) -> datetime | None:
    """Returns the ISO timestamp as a datetime, or None when it is empty or None."""
    return datetime.fromisoformat(value) if value else None


def comment_line(body: str) -> str | None:
    """A comment's first line, ≤160 chars; None for the factory's 🏭 status lines and empty comments."""
    lines = body.strip().splitlines()
    if not lines or lines[0].startswith("🏭"):
        return None
    return lines[0][:160]


@dataclass(frozen=True)
class CiState:
    """A commit's CI result: the state, and when its checks started and completed (None when unknown)."""

    state: str
    started_at: datetime | None
    completed_at: datetime | None


def ci_state(check_runs: list[dict[str, Any]]) -> CiState:
    """Summarise a commit's check-runs: the state, when the first one started, when the last one completed.

    Runs named "factory / ..." are ignored, as host/factory-autodeploy ignores them.
    The state is "pending" if no runs remain or any is unfinished, "green" if all finished
    as success, neutral or skipped, and "red" otherwise.
    """
    runs = [c for c in check_runs if not c["name"].startswith("factory / ")]
    started = min((s for s in (ts(c.get("started_at")) for c in runs) if s), default=None)
    if not runs or any(c["status"] != "completed" for c in runs):
        return CiState("pending", started, None)
    completed = max((s for s in (ts(c.get("completed_at")) for c in runs) if s), default=None)
    if all(c["conclusion"] in ("success", "neutral", "skipped") for c in runs):
        return CiState("green", started, completed)
    return CiState("red", started, completed)


@dataclass
class ItemData:
    """A tracked issue or PR as one collection read it, with its new Events, ready to store."""

    kind: str
    repo: str
    number: int
    fields: dict[str, Any]
    changed: bool
    events: list[dict[str, Any]] = field(default_factory=list)
    fetched_at: datetime = field(default_factory=timezone.now)


def _cached_artifacts_of(fetch_all: Callable[[], dict[int, list[dict[str, Any]]]], cache: dict[str, dict[int, list[dict[str, Any]]]], run_id: int) -> list[dict[str, Any]]:
    """Returns a run's artifacts, or [] when it has none. `fetch_all` runs once, on the first ask, and its result is kept in `cache`."""
    if "all" not in cache:
        cache["all"] = fetch_all()
    return cache["all"].get(run_id, [])


def _unexpired_artifacts_of(client: Client, repo: str, run_id: int) -> list[dict[str, Any]]:
    """Returns the artifacts of one run that have not expired, fetched from GitHub."""
    rows = client.get(f"/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100")["artifacts"]
    return [a for a in rows if not a.get("expired")]


@dataclass
class RunData:
    """A workflow Run as one collection read it, with its metrics when its artifact is there, ready to store."""

    repo: str
    run_id: int
    job: str
    kind: str
    number: int | str  # the Work item's number; a Sweep's is the swept repo
    fields: dict[str, Any]
    metrics: dict[str, Any] | None = None  # None: no artifact (yet)
    fetched_at: datetime = field(default_factory=timezone.now)


class Collector:
    """Reads one collection's worth of issues, PRs and Runs from GitHub into memory, without touching the database."""

    def __init__(self, client: Client, board: str, repos: list[str], now: datetime, since: datetime | None, known: dict[tuple[str, int], str], *, run_pages: int = RUN_PAGES):
        self.client = client
        self.board = board
        self.repos = repos
        self.now = now
        self.since = since
        self.known = known  # (repo, number) -> kind of tracked items from earlier collections
        self.items: list[ItemData] = []
        self.runs: list[RunData] = []
        self.run_pages = run_pages
        self.low = False

    # -- helpers

    def _changed(self, updated_at: str | None) -> bool:
        return self.since is None or (ts(updated_at) or self.now) >= self.since - MARGIN

    def _pages(self, path: str, *, stop_before: datetime | None = None, key: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        sep = "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            data = self.client.get(f"{path}{sep}per_page=100&page={page}")
            rows = data[key] if key else data
            out.extend(rows)
            if len(rows) < 100:
                break
            if stop_before and (ts(rows[-1].get("updated_at")) or self.now) < stop_before:
                break
        return out

    def _recent_and_open(self, path: str) -> list[dict[str, Any]]:
        """Open ones always; the others only when changed since the last collection (not in low mode)."""
        rows = {r["number"]: r for r in self._pages(f"{path}?state=open&sort=updated&direction=desc")}
        if not self.low:
            stop = None if self.since is None else self.since - MARGIN
            for r in self._pages(f"{path}?state=all&sort=updated&direction=desc", stop_before=stop):
                if self._changed(r["updated_at"]):
                    rows.setdefault(r["number"], r)
        return list(rows.values())

    def _events(self, repo: str, number: int) -> list[dict[str, Any]]:
        owner = repo.split("/")[0]
        out: list[dict[str, Any]] = []
        for e in self.client.get(f"/repos/{repo}/issues/{number}/events?per_page=100"):
            if e["event"] in EVENT_KINDS:
                out.append({
                    "source_id": f"event:{e['id']}", "kind": e["event"], "at": ts(e["created_at"]),
                    "actor": (e.get("actor") or {}).get("login", ""), "detail": (e.get("label") or {}).get("name", "") or (e.get("state_reason") or ""), "url": "",
                })
        for c in self.client.get(f"/repos/{repo}/issues/{number}/comments?per_page=100"):
            user = c.get("user") or {}
            line = comment_line(c.get("body") or "")
            if line is not None and (user.get("login") == owner or user.get("type") == "Bot"):
                out.append({
                    "source_id": f"comment:{c['id']}", "kind": "comment", "at": ts(c["created_at"]),
                    "actor": user.get("login", ""), "detail": line, "url": c["html_url"],
                })
        return out

    # -- issues, PRs

    def issues(self, repo: str) -> None:
        """Reads the repo's recently changed and open issues (not PRs) into the collector."""
        for i in self._recent_and_open(f"/repos/{repo}/issues"):
            if "pull_request" not in i:
                self._issue(repo, i)

    def _issue(self, repo: str, i: dict[str, Any]) -> None:
        is_board = repo == self.board
        labels = [lb["name"] for lb in i["labels"]]
        if is_board:
            # A tracked one stripped of its kind label keeps its kind, so it still updates (closed, relabelled).
            kind = next((k for lb, k in BOARD_KINDS.items() if lb in labels), self.known.get((repo, i["number"])))
            if kind is None:
                return
        else:
            kind = WorkItem.Kind.PITCH if "pitch" in labels else WorkItem.Kind.ISSUE
        changed = self._changed(i["updated_at"]) and not self.low
        tracked = is_board or (repo, i["number"]) in self.known or bool(FACTORY_LABELS & set(labels))
        events: list[dict[str, Any]] = []
        if not tracked and changed:
            # Not labelled now, but it may have carried a factory label once.
            events = self._events(repo, i["number"])
            tracked = any(e["kind"] in ("labeled", "unlabeled") and e["detail"] in FACTORY_LABELS for e in events)
        elif tracked and changed:
            events = self._events(repo, i["number"])
        if not tracked:
            return
        deps = i.get("issue_dependencies_summary") or {}
        self.items.append(ItemData(kind, repo, i["number"], {
            "blocked_by": deps.get("blocked_by", 0), "blocking": deps.get("blocking", 0),
            "title": i["title"], "url": i["html_url"], "state": i["state"], "labels": labels,
            "created_at": ts(i["created_at"]), "updated_at": ts(i["updated_at"]), "closed_at": ts(i.get("closed_at")),
        }, changed, events))

    def pulls(self, repo: str) -> None:
        """Reads the repo's recently changed and open PRs into the collector."""
        for p in self._recent_and_open(f"/repos/{repo}/pulls"):
            self._pull(repo, p)

    def _pull(self, repo: str, p: dict[str, Any], *, detail: dict[str, Any] | None = None) -> None:
        """`detail` is the PR as `/pulls/<n>` returns it; a list entry has no `mergeable_state`, so it is fetched."""
        branch = p["head"]["ref"]
        origin = origin_of(branch, repo, self.board)
        number = p["number"]
        state = "open" if p["state"] == "open" else ("merged" if p.get("merged_at") else "closed")
        fields: dict[str, Any] = {
            "title": p["title"], "url": p["html_url"], "state": state, "labels": [lb["name"] for lb in p["labels"]],
            "created_at": ts(p["created_at"]), "updated_at": ts(p["updated_at"]), "closed_at": ts(p.get("closed_at")),
            "branch": branch, "origin_repo": origin[0] if origin else "", "origin_number": origin[1] if origin else None,
            "ci_state": "", "ci_started_at": None, "ci_completed_at": None, "conflict": False,
        }
        if state == "open":
            detail = detail or self.client.get(f"/repos/{repo}/pulls/{number}")
            fields["conflict"] = detail.get("mergeable_state") == "dirty"
            checks = self.client.get(f"/repos/{repo}/commits/{p['head']['sha']}/check-runs?per_page=100")
            ci = ci_state(checks["check_runs"])
            fields["ci_state"], fields["ci_started_at"], fields["ci_completed_at"] = ci.state, ci.started_at, ci.completed_at
        changed = self._changed(p["updated_at"]) and not self.low
        kind = WorkItem.Kind.AGENT_PR if origin else WorkItem.Kind.OTHER_PR
        self.items.append(ItemData(kind, repo, number, fields, changed,
                                   self._events(repo, number) if changed else []))

    # -- Actions runs

    def _artifacts(self, repo: str) -> dict[int, list[dict[str, Any]]]:
        by_run: dict[int, list[dict[str, Any]]] = {}
        for a in self._pages(f"/repos/{repo}/actions/artifacts", key="artifacts"):
            if not a.get("expired") and a["name"].startswith("factory-metrics-"):
                by_run.setdefault(a["workflow_run"]["id"], []).append(a)
        return by_run

    def _metrics(self, repo: str, artifacts: list[dict[str, Any]], kind: str, number: int | str) -> dict[str, Any] | None:
        """Returns the run metrics from the artifact named for this job kind and number, or None when there is none or it cannot be read."""
        # A Sweep's artifact is named for the swept repo's name, without its owner.
        name = f"factory-metrics-{kind}-{str(number).rsplit('/', 1)[-1]}"
        for a in artifacts:
            if a["name"] == name:
                data = self.client.get_zip(f"/repos/{repo}/actions/artifacts/{a['id']}/zip")
                try:
                    with zipfile.ZipFile(io.BytesIO(data or b"")) as z:
                        return json.loads(z.read("factory-metrics.json"))
                except (KeyError, ValueError, zipfile.BadZipFile):
                    return None
        return None

    def runs_for(self, repo: str) -> None:
        """Collects the repo's factory runs: every in-progress and queued one, plus recent completed ones unless the rate limit is low."""
        listed: dict[int, dict[str, Any]] = {}
        for status in ("in_progress", "queued"):
            for r in self.client.get(f"/repos/{repo}/actions/runs?status={status}&per_page=100")["workflow_runs"]:
                listed[r["id"]] = r
        if not self.low:
            stop = None if self.since is None else self.since - MARGIN
            for page in range(1, self.run_pages + 1):
                rows = self.client.get(f"/repos/{repo}/actions/runs?status=completed&per_page=100&page={page}")["workflow_runs"]
                for r in rows:
                    if stop is None or (ts(r["updated_at"]) or self.now) >= stop:
                        listed.setdefault(r["id"], r)
                if len(rows) < 100 or (stop and (ts(rows[-1]["updated_at"]) or self.now) < stop):
                    break
        artifacts_of = functools.partial(_cached_artifacts_of, lambda: self._artifacts(repo), {})
        for run in listed.values():
            self._run(repo, run, artifacts_of)

    def _run(self, repo: str, run: dict[str, Any], artifacts_of: Callable[[int], list[dict[str, Any]]]) -> None:
        """A factory run's jobs as Runs; `artifacts_of(run id)` is asked only for a completed job, and not in low mode."""
        if not run["name"].startswith("factory"):
            return
        for job in self.client.get(f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"]:
            parsed = parse_job(job["name"])
            if parsed is None or job.get("conclusion") == "skipped":
                continue
            kind, number = parsed
            credited = number if isinstance(number, str) else repo  # a Sweep is credited to the repo it swept
            metrics = None
            if job["status"] == "completed" and not self.low:
                metrics = self._metrics(repo, artifacts_of(run["id"]), kind, number)
            self.runs.append(RunData(credited, run["id"], job["name"], kind, number, {
                "status": job["status"], "conclusion": job.get("conclusion") or "", "url": job["html_url"],
                "started_at": ts(job.get("started_at")), "finished_at": ts(job.get("completed_at")),
            }, metrics))

    # -- one item, for a Ping

    def issue_item(self, repo: str, number: int) -> None:
        """An issue's own rows (3 calls); a number that is a PR is handled as one."""
        i = self.client.get(f"/repos/{repo}/issues/{number}")
        if "pull_request" in i:
            self.pull_item(repo, number)
        else:
            self._issue(repo, i)

    def pull_item(self, repo: str, number: int) -> None:
        """A PR's rows (4 calls): the PR, its check-runs, its events and its comments."""
        p = self.client.get(f"/repos/{repo}/pulls/{number}")
        self._pull(repo, p, detail=p)

    def run_item(self, repo: str, run_id: int) -> None:
        """A factory run's Runs: the run and its jobs, then its artifacts once a job has completed."""
        run = self.client.get(f"/repos/{repo}/actions/runs/{run_id}")
        self._run(repo, run, functools.partial(_unexpired_artifacts_of, self.client, repo))

    def collect(self) -> None:
        """Collects every repo's issues, pulls and runs; a failed phase is counted as an error and the others still land."""
        # /rate_limit is free; it tells us before any history work whether to hold back.
        with contextlib.suppress(GitHubError):  # counted as an error; the response headers may still tell us
            core = self.client.get("/rate_limit")["resources"]["core"]
            self.client.remaining, self.client.limit = core["remaining"], core["limit"]
        for repo in self.repos:
            self.low = self.low or self.client.low_rate_limit
            for phase in (self.issues, self.pulls, self.runs_for):
                # The client counted the error: the other phases and what was fetched still land, and the collection is not ok.
                with contextlib.suppress(GitHubError):
                    phase(repo)
        self.low = self.low or self.client.low_rate_limit


# -- writing

def _run_fields(d: RunData, existing: Run | None) -> dict[str, Any]:
    f = dict(d.fields)
    m = d.metrics
    if m is not None:
        f["duration_s"] = (m["duration_ms"] / 1000) if m.get("duration_ms") is not None else None
        f["turns"] = m.get("turns")
        f["cost_usd"] = m.get("cost_estimate_usd")
        f["tools"] = m.get("tools") or {}
        f["skills"] = m.get("skills") or []
        f["result"] = m.get("result") or "none (no FACTORY_RESULT line)"
    elif d.fields["status"] == "completed" and not (existing and existing.duration_s is not None):
        f["result"] = d.fields["conclusion"]
        if d.fields["started_at"] and d.fields["finished_at"]:
            f["duration_s"] = (d.fields["finished_at"] - d.fields["started_at"]).total_seconds()
    return f


def bump_stamp() -> None:
    """Move the change stamp, so open Now tabs fetch a fresh body.

    Call it last, inside the caller's transaction when it has one: the stamp must not move before the rows it announces are visible.
    """
    ChangeStamp.objects.get_or_create(id=1)
    ChangeStamp.objects.filter(id=1).update(value=F("value") + 1)


def current_stamp() -> int:
    """Returns the current change stamp, 0 when none has been written."""
    return ChangeStamp.objects.values_list("value", flat=True).filter(id=1).first() or 0


def store(model: type[WorkItem] | type[Run], lookup: dict[str, Any], defaults: dict[str, Any], fetched_at: datetime) -> Any:
    """Write a row unless it already holds data fetched later than this: a slower, older collection never wins.

    A row with no `fetched_at` is always written. Whatever the outcome, the row is returned.
    """
    row = model.objects.filter(**lookup).first()
    if row is not None and row.fetched_at is not None and row.fetched_at > fetched_at:
        return row
    row, _ = model.objects.update_or_create(**lookup, defaults={**defaults, "fetched_at": fetched_at})
    return row


def linked_item(r: RunData, items: dict[tuple[str, int], WorkItem]) -> WorkItem | None:
    """The Work item a Run is on; a Sweep Run has none."""
    if not isinstance(r.number, int):
        return None
    return items.get((r.repo, r.number)) or WorkItem.objects.filter(repo=r.repo, number=r.number).first()


def write(collector: Collector, started: datetime, duration: float) -> Collection:
    """Writes what the collector read to the database in one transaction and returns the Collection that records it."""
    client = collector.client
    with transaction.atomic():
        items: dict[tuple[str, int], WorkItem] = {}
        for d in collector.items:
            item = store(WorkItem, {"repo": d.repo, "number": d.number}, {"kind": d.kind, **d.fields}, d.fetched_at)
            items[(d.repo, d.number)] = item
            Event.objects.bulk_create([Event(work_item=item, **e) for e in d.events], ignore_conflicts=True)
        for r in collector.runs:
            linked = linked_item(r, items)
            existing = Run.objects.filter(run_id=r.run_id, job=r.job).first()
            store(Run, {"run_id": r.run_id, "job": r.job}, {
                "repo": r.repo, "kind": r.kind, "work_item": linked, **_run_fields(r, existing)}, r.fetched_at)
        collection = Collection.objects.create(
            started_at=started, duration_s=duration, api_calls=client.api_calls, not_modified=client.not_modified,
            errors=client.errors, error=client.last_error[:300], repos=len(collector.repos) - 1, low_rate_limit=collector.low, ok=client.errors == 0)
        Collection.objects.filter(started_at__lt=started - KEEP_COLLECTIONS).delete()
        EtagCache.objects.all().delete()
        EtagCache.objects.bulk_create([EtagCache(url=u, etag=e, body=b) for u, (e, b) in client.trimmed_cache().items()])
    return collection


def run_collection(client: Client, board: str, repos: list[str], *, backfill_since: datetime | None = None) -> Collection:
    """One collection: read the cache and the last success, fetch everything, then write once.

    `backfill_since` replaces the last success as the anchor: the same code path, over the whole history from then on.
    """
    t0 = time.monotonic()
    started = timezone.now()
    client.cache = {c.url: (c.etag, c.body) for c in EtagCache.objects.all()}
    # A low-rate-limit collection skipped the history, so the next one must not start from it.
    last = Collection.objects.filter(ok=True, low_rate_limit=False).order_by("-started_at").first()
    known = {(w.repo, w.number): w.kind for w in WorkItem.objects.all()}
    since = backfill_since or (last.started_at if last else None)
    collector = Collector(client, board, repos, started, since, known, run_pages=BACKFILL_RUN_PAGES if backfill_since else RUN_PAGES)
    collector.collect()
    return write(collector, started, time.monotonic() - t0)
