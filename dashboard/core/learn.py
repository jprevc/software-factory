"""The Dashboard's side of `host/factory-learn`: live Owner feedback goes into the private ledger, and discovery asks it before starting work.

Collection reads the Owner's reviews, comments, closed PRs and `factory:` notes from the repos in `run-targets` and hands them to
`factory-learn`'s own `ingest`, so hostile words, duplicates and merged PRs are dropped there, once, for fixtures and live alike.
`gate` is the same code discovery calls before a candidate becomes a Task. The ledger is a private file on the host; only counts reach the page.
"""

import importlib.machinery
import importlib.util
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

from django.utils import timezone

from .discovery import Opportunity
from .github import Client, GitHubError
from .models import LearnIngest

MARGIN = timedelta(hours=1)  # re-read this much before the last run: the ledger drops what it already has
_module: ModuleType | None = None


def factory_learn() -> ModuleType:
    """The `host/factory-learn` script as a module: the one implementation of ingest and gate."""
    global _module  # noqa: PLW0603
    if _module is None:
        path = Path(os.environ.get("FACTORY_LEARN") or Path(__file__).resolve().parents[2] / "host" / "factory-learn")
        spec = importlib.util.spec_from_loader("factory_learn", importlib.machinery.SourceFileLoader("factory_learn", str(path)))
        assert spec and spec.loader
        _module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_module)
    return _module


def ledger_path() -> Path:
    """The private ledger file on the host."""
    return Path(os.environ.get("FACTORY_LEARN_LEDGER") or Path.home() / ".config" / "factory-learn" / "ledger.json")


def run_targets() -> list[str]:
    """The repos in `run-targets`, as `host/factory-run` reads that file: one owner/name per line, `#` comments ignored."""
    path = Path(os.environ.get("FACTORY_RUN_TARGETS") or Path.home() / ".config" / "factory-relay" / "run-targets")
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    return [r for line in lines if (r := line.split("#", 1)[0].strip())]


def _login(row: dict[str, Any]) -> str:
    return str((row.get("user") or {}).get("login") or "")


def fetch_events(client: Client, repo: str, since: datetime | None) -> list[dict[str, Any]]:
    """The comments, reviews and closures of one repo as `factory-learn` events. Closures come last, after the feedback that explains them."""
    stamp = f"{since:%Y-%m-%dT%H:%M:%SZ}" if since else ""
    tail = f"&since={stamp}" if since else ""
    events: list[dict[str, Any]] = []
    for c in client.get(f"/repos/{repo}/issues/comments?sort=updated&direction=desc{tail}"):
        events.append({"kind": "comment", "id": f"issue:{c['id']}", "repo": repo, "pr": int(c["issue_url"].rsplit("/", 1)[1]), "author": _login(c), "body": c.get("body") or ""})
    for c in client.get(f"/repos/{repo}/pulls/comments?sort=updated&direction=desc{tail}"):
        events.append({"kind": "comment", "id": f"review:{c['id']}", "repo": repo, "pr": int(c["pull_request_url"].rsplit("/", 1)[1]), "author": _login(c), "body": c.get("body") or ""})
    closes: list[dict[str, Any]] = []
    for pr in client.get(f"/repos/{repo}/pulls?state=closed&sort=updated&direction=desc"):
        if stamp and pr["updated_at"] < stamp:
            continue
        n = pr["number"]
        for r in client.get(f"/repos/{repo}/pulls/{n}/reviews"):
            if r.get("body"):
                events.append({"kind": "review", "id": r["id"], "repo": repo, "pr": n, "author": _login(r), "body": r["body"]})
        closers = [e for e in client.get(f"/repos/{repo}/issues/{n}/events") if e["event"] == "closed"]
        who = str((closers[-1].get("actor") or {}).get("login") or "") if closers else ""
        # The PR's title is the only description of the rejected work there is: it says both what and how.
        closes.append({"kind": "close", "id": f"close:{repo}#{n}", "repo": repo, "pr": n, "author": who, "body": "", "merged": bool(pr.get("merged_at")),
                       "objective": pr["title"], "solution": pr["title"]})
    return events + closes


def ingest_live(client: Client, repos: list[str], *, owner: str, now: datetime | None = None, since: datetime | None = None) -> LearnIngest:
    """Reads the Owner's feedback from `repos` into the ledger and records the run. A repo that cannot be read is skipped, not fatal."""
    learn = factory_learn()
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger = learn.load(path)
    before = len(ledger["seen"])
    events: list[dict[str, Any]] = []
    failed = 0
    for repo in repos:
        try:
            events += fetch_events(client, repo, since)
        except GitHubError:
            failed += 1
    learn.ingest(ledger, events, owner=owner)
    learn.save(path, ledger)
    return LearnIngest.objects.create(at=now or timezone.now(), events=len(ledger["seen"]) - before, fetched=len(events), failed_repos=failed)


def since_last() -> datetime | None:
    """Where the next read starts: a little before the last run."""
    last = LearnIngest.objects.order_by("-at").first()
    return last.at - MARGIN if last else None


def gate(repo: str, op: Opportunity) -> tuple[bool, str]:
    """Whether discovery may start the opportunity: False with the reason when it repeats work the Owner rejected.

    A closed PR keeps no evidence, so the candidate offers none: nothing proves it new, and a repeat waits for the Owner.
    """
    path = ledger_path()
    if not path.exists():
        return True, "no ledger yet"
    learn = factory_learn()
    return learn.gate(learn.load(path), {"repo": repo, "title": op.area, "objective": op.area, "solution": op.area, "evidence": []})


def summary() -> dict[str, Any] | None:
    """What the page shows: when the ledger last ingested, how many events that run added and in all."""
    last = LearnIngest.objects.order_by("-at").first()
    if last is None:
        return None
    return {"at": last.at, "events": last.events, "total": sum(LearnIngest.objects.values_list("events", flat=True))}
