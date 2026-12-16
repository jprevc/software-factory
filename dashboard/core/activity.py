"""The Activity tab's data: Work items joined into threads, filtered, paged and shaped for the Journeys layout.

A thread is one origin (an issue, Incident, Retro or Report) together with its Agent PR. Its entries are its
Events, Runs and Deploys in time order. Deploys tied to no Work item form one Host thread per day.
Nothing here is stored: it is all read from the tables on each request.
"""

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from django.utils import timezone

from .config import current
from .local import autodeploy_apps
from .models import Deploy, Event, Run, WorkItem

WINDOWS = {"1d": ("24 h", 1), "7d": ("7 d", 7), "14d": ("14 d", 14), "30d": ("30 d", 30)}
KINDS = ("issue", "pr", "incident", "security", "report", "retro", "pitch", "sweep", "host")
HUMAN_LABELS = frozenset({"needs-info", "needs-grilling", "ready-for-human"})
GOOD_RESULTS = frozenset({"pr", "fix", "done", "pushed", "ready", "replied", "deployed", "merged"})
# A Deploy that closes the loop: autodeploy's results, in the words the table shows.
DEPLOY_WORDS = {"deployed": "Deployed", "failed": "Deploy failed", "ci-red": "Not deployed: CI red"}
FILED_WORDS = {"issue": "Filed", "incident": "Incident opened", "security": "Security finding filed", "report": "Report filed", "retro": "Retro opened", "pitch": "Pitched"}
RUN_WORDS = {"triage": "Triage", "implement": "Implement", "steward": "Steward", "audit": "Audit", "retro": "Retro", "sweep": "Sweep", "security-sweep": "Security sweep"}
# An origin closed this soon after its PR merged was closed by the merge.
MERGE_CLOSE_SLACK = timedelta(minutes=3)
# Colour class of a Run stop: the neutral muted colour, never a kind's.
RUN_COLOUR = "run"


@dataclass
class Entry:
    """One dated line of a thread."""

    at: datetime
    label: str
    colour: str  # a kind (issue, pr, incident, report, retro, host), or RUN_COLOUR
    typ: str = ""  # filed, run, pr_open, merged, deployed, closed, comment or deploy
    detail: str = ""
    url: str = ""
    result: str = ""
    tone: str = ""  # "", good, bad or wait
    is_round: bool = False
    by_owner: bool = False  # True when the owner wrote this comment
    cost: float = 0.0


@dataclass
class Stop:
    """One step chip on a Journey; consecutive Rounds fold into one."""

    label: str
    colour: str
    at: datetime
    until: datetime | None = None
    tone: str = ""
    done: bool = False
    rounds: int = 0


@dataclass
class Thread:
    """A conversation on the Activity tab: an issue or PR with its Events, newest last."""

    key: str
    kind: str
    title: str
    url: str
    ref: str
    pr: WorkItem | None
    entries: list[Entry] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    repos: set[str] = field(default_factory=set)
    # Filled by finish():
    last: datetime = field(default_factory=timezone.now)
    state: str = ""
    waiting: bool = False
    comments: int = 0
    cost: float = 0.0

    @property
    def kinds(self) -> set[str]:
        """Returns the kinds the thread is filtered under: its own, plus "pr" when it has an Agent PR."""
        return {self.kind} | ({"pr"} if self.pr else set())

    @property
    def pr_ref(self) -> str:
        """Returns the PR's short reference such as "app#12", or "" when the thread has no PR."""
        return f"{self.pr.repo.split('/')[-1]}#{self.pr.number}" if self.pr else ""

    @property
    def stops(self) -> list[Stop]:
        """Returns the thread's stops for its line, one per entry except comments, with consecutive Rounds folded into one "Rounds ×N" stop."""
        out: list[Stop] = []
        for e in self.entries:
            if e.typ == "comment":
                continue
            tone = e.tone
            if e.is_round and out and out[-1].rounds:
                stop = out[-1]
                stop.rounds += 1
                stop.until = e.at
                stop.tone = tone or stop.tone
                stop.label = f"Rounds ×{stop.rounds}"
                continue
            out.append(Stop(e.label, e.colour, e.at, tone=tone, done=e.typ in ("merged", "deployed"), rounds=1 if e.is_round else 0))
        return out

    @property
    def event_count(self) -> int:
        """Returns how many Events the thread holds."""
        return len(self.entries)


def short(repo: str) -> str:
    """Returns the repo's name without its owner, "app" for "owner/app"."""
    return repo.split("/")[-1]


def duration(seconds: float) -> str:
    """Returns a span of seconds as "42s", "3m 05s" or "2h 07m"."""
    n = int(round(seconds))
    if n < 60:
        return f"{n}s"
    if n < 3600:
        return f"{n // 60}m {n % 60:02d}s"
    return f"{n // 3600}h {n % 3600 // 60:02d}m"


def ago(at: datetime, now: datetime) -> str:
    """Returns how long before `now` the time `at` was, as "just now", "5 min ago", "3 h ago" or "2 d ago"."""
    n = max(0, int((now - at).total_seconds()))
    if n < 90:
        return "just now"
    if n < 3600:
        return f"{n // 60} min ago"
    if n < 86400:
        return f"{n // 3600} h ago"
    return f"{n // 86400} d ago"


def day_label(at: datetime, now: datetime) -> str:
    """Returns "Today" or "Yesterday" for those local days, else the day as "Tue 9 Dec"."""
    day = timezone.localtime(at).date()
    today = timezone.localtime(now).date()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return timezone.localtime(at).strftime("%a %-d %b")


def clock(at: datetime) -> str:
    """Returns the time as "14:05" in local time."""
    return timezone.localtime(at).strftime("%H:%M")


def when(at: datetime, now: datetime) -> str:
    """HH:MM today, else "Tue 9 Dec 14:05"."""
    label = day_label(at, now)
    return clock(at) if label == "Today" else f"{label} {clock(at)}"


def load_apps() -> dict[str, str] | None:
    """repo -> app for the autodeploy repos, from apps.json; None when it can't be read (no Deployed stops then)."""
    path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
    try:
        return autodeploy_apps(json.loads(path.read_text()))
    except (OSError, ValueError, KeyError, TypeError):
        return None


# -- building the threads

def _run_entry(run: Run, round_no: int) -> Entry | None:
    at = run.started_at or run.finished_at
    if at is None:
        return None
    parts = []
    if run.duration_s is not None:
        parts.append(duration(run.duration_s))
    if run.turns is not None:
        parts.append(f"{run.turns} turns")
    if run.cost_usd is not None:
        parts.append(f"${run.cost_usd:.2f}")
    result = run.result or run.conclusion or ("running" if run.status and run.status != "completed" else "")
    tone = "wait" if run.asked_you else "bad" if run.is_stuck else "good" if result in GOOD_RESULTS else ""
    label = f"Round {round_no}" if run.is_round else RUN_WORDS.get(run.kind, run.kind)
    return Entry(at, label, RUN_COLOUR, "run", " · ".join(parts), run.url, result, tone, is_round=run.is_round, cost=run.cost_usd or 0.0)


def _kind_of(item: WorkItem) -> str:
    return "pr" if item.kind in (WorkItem.Kind.AGENT_PR, WorkItem.Kind.OTHER_PR) else item.kind


def _thread_for(item: WorkItem, items: dict[tuple[str, int], WorkItem], threads: dict[tuple[str, int], Thread], key_of: dict[int, tuple[str, int]]) -> Thread:
    """Returns the thread an item belongs to (an Agent PR joins its origin's), making the thread if it is new, and records it in `key_of`."""
    origin_key = (item.origin_repo, item.origin_number) if item.kind == WorkItem.Kind.AGENT_PR and item.origin_number and item.origin_repo else (item.repo, item.number)
    key_of[item.pk] = origin_key
    found = threads.get(origin_key)
    if found is None:
        origin = items.get(origin_key)
        head = origin or item
        found = threads[origin_key] = Thread(
            key=f"{short(origin_key[0])}-{origin_key[1]}", kind=_kind_of(head), title=head.title or "(title unknown)", url=head.url,
            ref=f"{short(origin_key[0])}#{origin_key[1]}", pr=None, labels=list(head.labels))
        found.repos.add(origin_key[0])
        if origin and origin.created_at and origin.kind != WorkItem.Kind.OTHER_PR:  # its "PR opened" says it
            found.entries.append(Entry(origin.created_at, FILED_WORDS.get(origin.kind, "Filed"), origin.kind, "filed", url=origin.url))
    return found


def _thread_of(item: WorkItem, items: dict[tuple[str, int], WorkItem], threads: dict[tuple[str, int], Thread], key_of: dict[int, tuple[str, int]]) -> Thread:
    """Returns the thread an item is already in, or makes it for an item the collector wrote after `items` was read."""
    return threads[key_of[item.pk]] if item.pk in key_of else _thread_for(item, items, threads, key_of)


def build_threads(now: datetime, apps: Mapping[str, str] | None) -> list[Thread]:
    """Every thread, newest latest-Event first. `apps` maps a repo to the app its autodeploy rolls out (None: no Deployed stops)."""
    items = {(i.repo, i.number): i for i in WorkItem.objects.all()}
    threads: dict[tuple[str, int], Thread] = {}
    key_of: dict[int, tuple[str, int]] = {}  # WorkItem pk -> its thread

    for item in items.values():
        _thread_for(item, items, threads, key_of)
    claimed: set[int] = set()
    deploys = list(Deploy.objects.order_by("at"))
    # Oldest merge first, so each Deploy goes to the earliest PR it could have carried.
    prs = sorted((i for i in items.values() if i.kind in (WorkItem.Kind.AGENT_PR, WorkItem.Kind.OTHER_PR)), key=lambda i: i.closed_at or now)
    for pr in prs:
        thread = threads[key_of[pr.pk]]
        if pr.kind == WorkItem.Kind.AGENT_PR and (thread.pr is None or (pr.created_at or now) > (thread.pr.created_at or now)):
            thread.pr = pr
        thread.repos.add(pr.repo)
        if pr.created_at:
            thread.entries.append(Entry(pr.created_at, "PR opened", "pr", "pr_open", f"#{pr.number} {pr.title}", pr.url))
        if pr.state == "merged" and pr.closed_at:
            thread.entries.append(Entry(pr.closed_at, "Merged", "pr", "merged", f"open {duration((pr.closed_at - pr.created_at).total_seconds())}" if pr.created_at else "", pr.url, "merged", "good"))
            app = apps.get(pr.repo) if apps is not None else None
            first = next((d for d in deploys if d.app == app and d.result == "deployed" and d.at > pr.closed_at and d.pk not in claimed), None) if app else None
            if first:
                claimed.add(first.pk)
                thread.entries.append(Entry(first.at, "Deployed", "pr", "deployed", f"{first.app} {first.sha[:7]} · {duration((first.at - pr.closed_at).total_seconds())} after merge", "", "deployed", "good"))
        elif pr.state == "closed" and pr.closed_at:
            thread.entries.append(Entry(pr.closed_at, "Closed unmerged", "pr", "closed", url=pr.url, result="closed", tone="bad"))
    for origin_key, thread in threads.items():
        origin = items.get(origin_key)
        merges = [e.at for e in thread.entries if e.typ == "merged"]
        if origin and origin.closed_at and origin.kind != WorkItem.Kind.OTHER_PR and not any(abs(origin.closed_at - m) < MERGE_CLOSE_SLACK for m in merges):
            thread.entries.append(Entry(origin.closed_at, "Closed", origin.kind if origin.kind != WorkItem.Kind.AGENT_PR else "pr", "closed", url=origin.url))

    # A Sweep Run has no Work item: the swept repo's Sweeps make one thread under its app.
    sweeps: dict[str, Thread] = {}
    for run in Run.objects.filter(work_item=None, kind__in=(Run.Kind.SWEEP, Run.Kind.SECURITY_SWEEP)).order_by("started_at", "pk"):
        entry = _run_entry(run, 0)
        if entry:
            thread = sweeps.setdefault(run.repo, Thread(
                key=f"sweeps-{short(run.repo)}", kind="sweep", title="Sweeps", url="", ref=short(run.repo), pr=None, repos={run.repo}))
            thread.entries.append(entry)

    runs = Run.objects.exclude(work_item=None).select_related("work_item").order_by("started_at", "pk")
    rounds: dict[int, int] = {}
    for run in runs:
        assert run.work_item is not None
        if run.is_round:
            rounds[run.work_item.pk] = rounds.get(run.work_item.pk, 0) + 1
        entry = _run_entry(run, rounds.get(run.work_item.pk, 0))
        if entry:
            _thread_of(run.work_item, items, threads, key_of).entries.append(entry)
    for e in Event.objects.filter(kind="comment").exclude(work_item=None).select_related("work_item"):
        assert e.work_item is not None
        owner = e.work_item.repo.split("/")[0]
        thread = _thread_of(e.work_item, items, threads, key_of)
        by_owner = e.actor == owner
        thread.entries.append(Entry(e.at, "You" if by_owner else "Factory", thread.kind, "comment", e.detail, e.url, by_owner=by_owner))

    host: dict[str, Thread] = {}
    for d in deploys:
        if d.pk in claimed:
            continue
        day = timezone.localtime(d.at).date().isoformat()
        thread = host.setdefault(day, Thread(key=f"host-{day}", kind="host", title="Deploys not tied to a Work item", url="", ref=day, pr=None))
        thread.entries.append(Entry(d.at, DEPLOY_WORDS.get(d.result, d.result), "host", "deploy", f"{d.app} {d.sha[:7]} · {d.subject}", "", d.result,
                                    "good" if d.result == "deployed" else "bad"))
    out = [finish(t, now) for t in [*threads.values(), *sweeps.values(), *host.values()] if t.entries]
    out.sort(key=lambda t: t.last, reverse=True)
    return out


def finish(thread: Thread, now: datetime) -> Thread:
    """Returns the thread with its entries in time order and its last time, state, waiting flag, comment count and cost filled in."""
    entries = thread.entries
    entries.sort(key=lambda e: e.at)
    thread.last = entries[-1].at
    typs = {e.typ for e in entries}
    if thread.pr and thread.pr.state == "open":
        typs.discard("closed")  # an earlier PR was closed unmerged; this one is live
    runs = [e for e in entries if e.typ == "run"]
    ended = bool(typs & {"merged", "closed"})
    thread.waiting = bool(HUMAN_LABELS & set(thread.labels)) or bool(runs and runs[-1].tone == "wait" and not ended)
    if thread.kind == "host":
        ok = sum(1 for e in entries if e.result == "deployed")
        thread.state = f"{ok} deployed" + (f" · {len(entries) - ok} not" if ok and len(entries) > ok else "") if ok else f"{len(entries)} not deployed"
    elif "deployed" in typs:
        thread.state = "Deployed"
    elif "merged" in typs:
        thread.state = "Merged"
    elif "closed" in typs:
        thread.state = "Closed"
    elif thread.pr or thread.kind == "pr":  # an Other PR is its own thread
        thread.state = "PR open"
    elif thread.waiting:
        thread.state = "Waiting on you"
    else:
        thread.state = runs[-1].label if runs else "Filed"
    thread.comments = sum(1 for e in entries if e.typ == "comment")
    thread.cost = sum(e.cost for e in entries)
    return thread


# -- the filter bar

@dataclass(frozen=True)
class Query:
    """The Activity tab's filter: which kinds, repos and window it shows."""

    kinds: frozenset[str] = frozenset()
    repos: frozenset[str] = frozenset()
    window: str = ""  # "" is the default window, which `link` leaves out
    default: str = ""

    def link(self, **over: Any) -> str:
        """The URL query for this filter with some parts changed; the default window is left out."""
        kinds = over.get("kinds", self.kinds)
        repos = over.get("repos", self.repos)
        window = over.get("window", self.window)
        params = {"kind": ",".join(sorted(kinds)), "repo": ",".join(sorted(repos)), "window": "" if window == self.default else window}
        return "?" + urlencode({k: v for k, v in params.items() if v})

    def matches(self, thread: Thread, now: datetime) -> bool:
        """Returns whether the thread passes the filter: its latest Event is in the window, and its kind and repo are among those chosen (all, when none are)."""
        if thread.last < now - timedelta(days=WINDOWS[self.window][1]):
            return False
        if self.kinds and not self.kinds & thread.kinds:
            return False
        return not self.repos or bool(self.repos & thread.repos)


def parse_query(params: Mapping[str, str]) -> Query:
    """Returns the filter the URL's query asks for, ignoring unknown kinds and windows (an unknown window falls back to the Config tab's default)."""
    kinds = frozenset(k for k in params.get("kind", "").split(",") if k in KINDS)
    repos = frozenset(r for r in params.get("repo", "").split(",") if r)
    default = current().activity_window
    window = params.get("window", default)
    return Query(kinds, repos, window if window in WINDOWS else default, default)


def toggled(values: Iterable[str], value: str) -> frozenset[str]:
    """Returns the values with `value` removed if it was in them, or added if it was not."""
    return frozenset(values) ^ {value}


@dataclass
class Row:
    """A thread as the Activity list shows it, with the day heading above it when the day changes."""

    heading: str | None
    thread: Thread
    ago: str = ""


def rows_for(threads: list[Thread], start: int, count: int, now: datetime) -> list[Row]:
    """`count` threads from `start`; a day heading wherever the day of the latest Event changes."""
    rows: list[Row] = []
    day = day_label(threads[start - 1].last, now) if start else None
    for thread in threads[start:start + count]:
        label = day_label(thread.last, now)
        rows.append(Row(label if label != day else None, thread, ago(thread.last, now)))
        day = label
    return rows
