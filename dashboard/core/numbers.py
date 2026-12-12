"""The factory numbers: what the dashboard's Metrics tab and ``/api/report`` both read.

One function per window and repo filter. It works out the Runs by kind (with Stuck and Asked you), the Agent PR
outcomes, cost, Rounds, lead time, and Deploys with Incidents.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db.models import Count

from .charts import Bin, make_bins
from .local import deployed_at
from .models import Deploy, Run, WorkItem

WINDOW_DAYS: dict[str, int | None] = {"7d": 7, "30d": 30, "90d": 90, "all": None}
DEFAULT_WINDOW = "30d"
# The Run kinds the Runs chart stacks, bottom first. Audit and retro share the last ramp step.
RUN_KIND_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Triage", (Run.Kind.TRIAGE,)),
    ("Implement", (Run.Kind.IMPLEMENT,)),
    ("Steward", (Run.Kind.STEWARD,)),
    ("Audit & retro", (Run.Kind.AUDIT, Run.Kind.RETRO)),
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


def make_window(key: str, today: date, earliest: date | None) -> Window:
    """The window for ``key`` (7d, 30d, 90d or all; anything else is the default), ending on ``today``.

    :param earliest: the first day with data, where ``all`` starts; ``today`` when there is none.
    """
    days = WINDOW_DAYS.get(key, WINDOW_DAYS[DEFAULT_WINDOW])
    if key not in WINDOW_DAYS:
        key = DEFAULT_WINDOW
    first = today - timedelta(days=days - 1) if days else min(earliest or today, today)
    grain, bins = make_bins(first, today)
    return Window(key, first, today, grain, bins)


@dataclass(frozen=True)
class RunNumbers:
    """Runs in a window: counts per bin for each Run kind group, and per bin Stuck and Asked you counts."""

    by_kind: dict[str, list[int]]
    stuck: list[int]
    asked_you: list[int]

    @property
    def total(self) -> int:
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
        return max(0.0, (self.end - self.start).total_seconds())

    @property
    def name(self) -> str:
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


def factory_numbers(window: Window, repos: Collection[str] = (), apps: dict[str, str] | None = None) -> FactoryNumbers:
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
    for run in Run.objects.select_related("work_item"):
        i = window.index(run.finished_at or run.started_at)
        if i is None or not _wanted(run.repo, repos):
            continue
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
        i = window.index(pr.closed_at)
        if i is not None:
            (merged if pr.state == "merged" else closed)[i] += 1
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
