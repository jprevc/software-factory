"""The factory numbers: what the dashboard's Metrics tab and ``/api/report`` both read.

One function per window and repo filter. It works out the Runs by kind (with Stuck and Asked you), the Agent PR
outcomes, cost, Rounds, lead time, and Deploys with Incidents.
"""

import statistics
from collections import Counter
from collections.abc import Collection
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any

from django.db.models import Count

from .charts import Bin, make_bins
from .config import current
from .local import deployed_at
from .models import Deploy, Event, Run, UsageReading, WorkItem
from .pipeline import PITCH_KINDS

WINDOW_DAYS: dict[str, int | None] = {"7d": 7, "30d": 30, "90d": 90, "all": None}
# The Run kinds the Runs chart stacks, bottom first. Audit, retro and the Sweeps share the last ramp step.
RUN_KIND_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Triage", (Run.Kind.TRIAGE,)),
    ("Implement", (Run.Kind.IMPLEMENT,)),
    ("Steward", (Run.Kind.STEWARD,)),
    ("Audit, retro & sweep", (Run.Kind.AUDIT, Run.Kind.RETRO, Run.Kind.SWEEP, Run.Kind.SECURITY_SWEEP)),
]
# A steward stops after this many Rounds (ADR 0011); the Rounds histogram has a bucket per count up to ROUNDS_TOP.
ROUND_LIMIT = 2
ROUNDS_TOP = 5


def short_repo(repo: str) -> str:
    """``owner/name`` as ``name``."""
    return repo.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class Window:
    """A span of whole days, first to last inclusive, cut into ``bins`` of one ``grain`` (day or week)."""

    key: str
    first: date
    last: date
    grain: str
    bins: list[Bin]

    def index(self, moment: datetime | date | None) -> int | None:
        """The bin a moment falls in, or None when it is outside the window."""
        if moment is None:
            return None
        day = moment.date() if isinstance(moment, datetime) else moment
        for i, b in enumerate(self.bins):
            if b.start <= day < b.end:
                return i if self.first <= day <= self.last else None
        return None


def default_window() -> str:
    """Returns the Config tab's default Metrics window."""
    return current().metrics_window


def make_window(key: str, today: date, earliest: date | None) -> Window:
    """The window for ``key`` (7d, 30d, 90d or all; anything else is the Config tab's default), ending on ``today``.

    :param earliest: the first day with data, where ``all`` starts; ``today`` when there is none.
    """
    if key not in WINDOW_DAYS:
        key = default_window()
    days = WINDOW_DAYS[key]
    first = today - timedelta(days=days - 1) if days else min(earliest or today, today)
    binned = make_bins(first, today)
    return Window(key, first, today, binned.grain, binned.bins)


@dataclass(frozen=True)
class RunNumbers:
    """Runs in a window: counts per bin for each Run kind group, and per bin Stuck and Asked you counts."""

    by_kind: dict[str, list[int]]
    stuck: list[int]
    asked_you: list[int]

    @property
    def total(self) -> int:
        """Returns the total across all kinds and bins."""
        return sum(sum(v) for v in self.by_kind.values())


@dataclass(frozen=True)
class PrOutcomes:
    """Agent PRs closed in a window by close date, as merged or closed unmerged, plus how many are open now."""

    merged: list[int]
    closed: list[int]
    open: int


@dataclass(frozen=True)
class LeadTime:
    """One deployed Agent PR: ``start`` (its origin filed, or the PR opened) to ``end`` (deployed, or merged)."""

    repo: str
    number: int
    start: datetime
    end: datetime
    ends_at: str  # "deployed", or "merged" for a repo with no autodeploy

    @property
    def seconds(self) -> float:
        """Returns how long the item took, in seconds, never below 0."""
        return max(0.0, (self.end - self.start).total_seconds())

    @property
    def name(self) -> str:
        """Returns the item as "app#12"."""
        return f"{short_repo(self.repo)}#{self.number}"


@dataclass(frozen=True)
class RoundNumbers:
    """Agent PRs opened in a window by how many Rounds they took: ``buckets`` is 0 to ROUNDS_TOP, the last meaning that many or more."""

    buckets: list[int]
    prs: int
    rounds: int
    past_limit: int

    @property
    def per_pr(self) -> float:
        """Returns the average number of Rounds per PR, 0 when there are no PRs."""
        return self.rounds / self.prs if self.prs else 0.0


@dataclass(frozen=True)
class DeployNumbers:
    """Deploys per bin (``deployed``, and ``failed`` for everything else, held back included) and Incidents filed per bin."""

    deployed: list[int]
    failed: list[int]
    incidents: list[int]


@dataclass(frozen=True)
class FactoryNumbers:
    """The numbers for one window and repo filter (short repo names; empty means every repo)."""

    window: Window
    repos: frozenset[str]
    runs: RunNumbers
    pr_outcomes: PrOutcomes
    cost: dict[str, list[float]]  # estimated dollars per Run kind group per bin
    rounds: RoundNumbers
    lead_times: list[LeadTime]  # Agent PRs deployed (or merged) inside the window
    deploys: DeployNumbers


def repo_names() -> list[str]:
    """The short names of every repo with a Run or an Agent PR, sorted, for the filter chips."""
    names = set(Run.objects.values_list("repo", flat=True))
    names |= set(WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR).values_list("repo", flat=True))
    return sorted({short_repo(n) for n in names})


def earliest_day() -> date | None:
    """The first day any Run or Agent PR was recorded, where the ``all`` window starts."""
    moments = [r.finished_at or r.started_at for r in Run.objects.only("started_at", "finished_at")]
    moments += list(WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR).values_list("created_at", flat=True))
    days = [m.date() for m in moments if m]
    return min(days) if days else None


def _wanted(repo: str, repos: Collection[str]) -> bool:
    return not repos or short_repo(repo) in repos


def runs_in(window: Window, *, repos: Collection[str] = ()) -> list[tuple[Run, int]]:
    """The Runs counted in ``window`` with their bin: a Run counts on the day it finished, or started if it has not."""
    found = []
    for run in Run.objects.select_related("work_item"):
        i = window.index(run.finished_at or run.started_at)
        if i is not None and _wanted(run.repo, repos):
            found.append((run, i))
    return found


def factory_numbers(window: Window, *, repos: Collection[str] = (), apps: dict[str, str] | None = None) -> FactoryNumbers:
    """Work out the numbers for ``window``, limited to the short repo names in ``repos`` (none: all repos).

    A Run counts on the day it finished, or started where it has not finished.

    :param apps: repo -> app for the repos an autodeploy rolls out (see ``local.autodeploy_apps``). A repo not in it
        ends at merged. A Deploy belongs to the filter when its app is one of the chosen repos' apps or is named like
        a chosen repo; Incidents are filed on the Board, belong to no repo and are always counted.
    """
    apps = apps or {}
    count = len(window.bins)
    by_kind = {name: [0] * count for name, _ in RUN_KIND_GROUPS}
    group_of = {kind: name for name, kinds in RUN_KIND_GROUPS for kind in kinds}
    stuck, asked = [0] * count, [0] * count
    cost = {name: [0.0] * count for name, _ in RUN_KIND_GROUPS}
    for run, i in runs_in(window, repos=repos):
        by_kind[group_of[run.kind]][i] += 1
        stuck[i] += run.is_stuck
        asked[i] += run.asked_you
        cost[group_of[run.kind]][i] += run.cost_usd or 0.0

    merged, closed, still_open = [0] * count, [0] * count, 0
    for pr in WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR):
        if not _wanted(pr.repo, repos):
            continue
        if pr.state == "open":
            still_open += 1
            continue
        j = window.index(pr.closed_at)
        if j is not None:
            (merged if pr.state == "merged" else closed)[j] += 1
    return FactoryNumbers(
        window,
        frozenset(repos),
        RunNumbers(by_kind, stuck, asked),
        PrOutcomes(merged, closed, still_open),
        cost,
        _rounds(window, repos),
        _lead_times(window, repos, apps),
        _deploys(window, repos, apps),
    )


def _rounds(window: Window, repos: Collection[str]) -> RoundNumbers:
    taken = dict(
        Run.objects.filter(kind=Run.Kind.STEWARD, work_item__kind=WorkItem.Kind.AGENT_PR)
        .values_list("work_item_id").annotate(n=Count("id"))
    )
    buckets, total, past = [0] * (ROUNDS_TOP + 1), 0, 0
    for pr in WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR):
        if not _wanted(pr.repo, repos) or window.index(pr.created_at) is None:
            continue
        n = taken.get(pr.pk, 0)
        buckets[min(n, ROUNDS_TOP)] += 1
        total += n
        past += n > ROUND_LIMIT
    return RoundNumbers(buckets, sum(buckets), total, past)


def _lead_times(window: Window, repos: Collection[str], apps: dict[str, str]) -> list[LeadTime]:
    origins = {(w.repo, w.number): w for w in WorkItem.objects.exclude(kind=WorkItem.Kind.AGENT_PR)}
    found: list[LeadTime] = []
    for pr in WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR, state="merged"):
        if not _wanted(pr.repo, repos):
            continue
        end = deployed_at(pr, apps)
        origin = origins.get((pr.origin_repo, pr.origin_number)) if pr.origin_number else None
        start = (origin.created_at if origin else None) or pr.created_at
        if end is None or start is None or window.index(end) is None:
            continue
        found.append(LeadTime(pr.repo, pr.number, start, end, "deployed" if pr.repo in apps else "merged"))
    return found


def _deploys(window: Window, repos: Collection[str], apps: dict[str, str]) -> DeployNumbers:
    count = len(window.bins)
    chosen = {app for repo, app in apps.items() if short_repo(repo) in repos} | set(repos)
    deployed, failed, incidents = [0] * count, [0] * count, [0] * count
    for d in Deploy.objects.all():
        i = window.index(d.at)
        if i is not None and (not repos or d.app in chosen):
            (deployed if d.result == "deployed" else failed)[i] += 1
    for at in WorkItem.objects.filter(kind=WorkItem.Kind.INCIDENT).values_list("created_at", flat=True):
        if (i := window.index(at)) is not None:
            incidents[i] += 1
    return DeployNumbers(deployed, failed, incidents)


# What the Owner is asked for: these labels on an open issue or Incident, or any open Agent PR (waiting to be merged).
WAITING_LABELS = frozenset({"needs-info", "ready-for-human", "grill", "human", "large", "close"})
KIND_ORDER = ("implement", "triage", "steward", "audit", "retro", "sweep", "security-sweep")


def _hours(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 3600


def _in(window: Window, moment: datetime | None) -> bool:
    return moment is not None and window.index(moment) is not None


@dataclass
class PitchCounts:
    """How many Pitches were filed, approved, parked and declined."""

    filed: int = 0
    approved: int = 0
    parked: int = 0
    declined: int = 0


@dataclass
class SecurityCounts:
    """How many Security findings were filed, closed and turned into Incidents."""

    filed: int = 0
    closed: int = 0
    to_incident: int = 0


@dataclass
class OutcomeRow:
    """The Runs of one kind: how many, how they ended, what they cost, and their median minutes and turns."""

    kind: str
    runs: int
    results: dict[str, int]
    cost: float
    median_minutes: float
    median_turns: float


@dataclass
class MergedPr:
    """An Agent PR that merged, with how long it took and how many Rounds."""

    repo: str
    number: int
    title: str
    url: str
    hours_to_merge: float | None
    rounds: int


@dataclass
class WaitingItem:
    """An item waiting on the Owner, with its kind and labels."""

    repo: str
    number: int
    title: str
    url: str
    kind: str
    labels: list[str]


@dataclass
class TopRun:
    """One of the costliest Runs, with its result, cost and turns."""

    repo: str
    issue: int | None
    kind: str
    result: str
    url: str
    cost: float
    turns: int | None
    tools: dict[str, int]


def pitch_numbers(window: Window) -> dict[str, PitchCounts]:
    """Per Pitch kind, what the Owner did with Pitches in ``window``, from Work items and label Events only."""
    out: dict[str, PitchCounts] = {}

    def row(item: WorkItem) -> PitchCounts:
        kind = next((k for k in PITCH_KINDS if k in item.labels), "other")
        return out.setdefault(kind, PitchCounts())

    pitches = {p.pk: p for p in WorkItem.objects.filter(kind=WorkItem.Kind.PITCH)}
    for p in pitches.values():
        if _in(window, p.created_at):
            row(p).filed += 1
    approved: set[int] = set()
    for e in Event.objects.filter(work_item__in=pitches.keys()).order_by("at"):
        if not _in(window, e.at):
            continue
        p = pitches[e.work_item_id or 0]
        if e.kind == "labeled" and e.detail in ("needs-triage", "ready-for-agent"):
            if p.pk not in approved:   # one count for both labels
                approved.add(p.pk)
                row(p).approved += 1
        elif e.kind == "labeled" and e.detail == "later":
            row(p).parked += 1
        elif e.kind == "closed" and e.detail == "not_planned":
            row(p).declined += 1
    return dict(sorted(out.items()))


def security_numbers(window: Window) -> dict[str, SecurityCounts]:
    """Per severity, the Security findings filed, closed and handed to loop 2 (`incident` added) in ``window``."""
    out: dict[str, SecurityCounts] = {}
    items = {s.pk: s for s in WorkItem.objects.filter(kind=WorkItem.Kind.SECURITY)}

    def row(item: WorkItem) -> SecurityCounts:
        level = next((lb.split(":", 1)[1] for lb in item.labels if lb.startswith("severity:")), "unknown")
        return out.setdefault(level, SecurityCounts())

    for s in items.values():
        if _in(window, s.created_at):
            row(s).filed += 1
        if s.state != "open" and _in(window, s.closed_at):
            row(s).closed += 1
    for e in Event.objects.filter(work_item__in=items.keys(), kind="labeled", detail="incident"):
        if _in(window, e.at):
            row(items[e.work_item_id or 0]).to_incident += 1
    return dict(sorted(out.items()))


def report_numbers(window: Window) -> dict[str, Any]:
    """The factory numbers ``/api/report`` serves for ``window``: plain JSON values, no sessions."""
    runs = [r for r, _ in runs_in(window)]
    data = factory_numbers(window)
    cost = sum(r.cost_usd or 0 for r in runs)
    by_kind: list[OutcomeRow] = []
    for kind in KIND_ORDER:
        k = [r for r in runs if r.kind == kind]
        if k:
            by_kind.append(OutcomeRow(
                kind=kind, runs=len(k), results=dict(Counter(r.result or "none" for r in k).most_common()),
                cost=round(sum(r.cost_usd or 0 for r in k), 2),
                median_minutes=round(statistics.median((r.duration_s or 0) / 60 for r in k), 1),
                median_turns=statistics.median(r.turns or 0 for r in k),
            ))
    agent_prs = list(WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR))
    merged = [p for p in agent_prs if p.state == "merged" and window.index(p.closed_at) is not None]
    rounds = Counter(r.work_item_id for r in Run.objects.filter(kind=Run.Kind.STEWARD, work_item__kind=WorkItem.Kind.AGENT_PR))
    merged_out = [
        MergedPr(p.repo, p.number, p.title, p.url,
                 round(_hours(p.created_at, p.closed_at), 1) if p.created_at and p.closed_at else None, rounds[p.pk])
        for p in sorted(merged, key=lambda p: (p.closed_at is None, p.closed_at))
    ]
    hours: list[float] = [m.hours_to_merge for m in merged_out if m.hours_to_merge is not None]
    waiting = [
        WaitingItem(w.repo, w.number, w.title, w.url, w.kind, w.labels)
        for w in WorkItem.objects.filter(state="open", kind__in=[WorkItem.Kind.ISSUE, WorkItem.Kind.AGENT_PR, WorkItem.Kind.INCIDENT])
        .order_by("repo", "number")
        if w.kind == WorkItem.Kind.AGENT_PR or WAITING_LABELS & set(w.labels)
    ]
    top = sorted(runs, key=lambda r: -(r.cost_usd or 0))[:3]
    skills = Counter(s for r in runs for s in r.skills)
    impl = [r for r in runs if r.kind == Run.Kind.IMPLEMENT]
    pitches, security = pitch_numbers(window), security_numbers(window)
    return {
        "totals": {
            "runs": data.runs.total, "cost": round(cost, 2), "stuck": sum(data.runs.stuck),
            "asked_you": sum(data.runs.asked_you), "merged": len(merged_out),
            "opened": sum(1 for p in agent_prs if window.index(p.created_at) is not None),
            "median_hours_to_merge": round(statistics.median(hours), 1) if hours else None,
            "impl_no_result": sum(1 for r in impl if r.result.startswith("none")),
            "pitches_filed": sum(k.filed for k in pitches.values()),
            "pitches_approved": sum(k.approved for k in pitches.values()),
            "security_findings": sum(k.filed for k in security.values()),
        },
        "pitches": {k: asdict(v) for k, v in pitches.items()},
        "security": {k: asdict(v) for k, v in security.items()},
        "outcomes": [asdict(o) for o in by_kind],
        "merged": [asdict(m) for m in merged_out],
        "waiting": [asdict(w) for w in waiting],
        "top_runs": [
            asdict(TopRun(
                r.repo, r.work_item.number if r.work_item else None, r.kind, r.result, r.url,
                round(r.cost_usd or 0, 2), r.turns, dict(sorted(r.tools.items(), key=lambda x: -x[1])[:5])))
            for r in top
        ],
        "skills": dict(skills.most_common()),
        "tdd_implement_runs": sum("tdd" in r.skills for r in impl),
        "implement_runs": len(impl),
    }


def latest_usage() -> dict[str, Any] | None:
    """The newest UsageReading as {windows, taken_at}, or None."""
    row = UsageReading.objects.order_by("-taken_at").first()
    return {"windows": row.windows, "taken_at": row.taken_at.isoformat()} if row else None
