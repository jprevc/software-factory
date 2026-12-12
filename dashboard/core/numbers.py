"""The factory numbers: what the dashboard's Metrics tab and ``/api/report`` both read.

One function per window and repo filter. It works out the Runs by kind (with Stuck and Asked you) and the Agent PR
outcomes; cost, Rounds, lead time and Deploys add to :class:`FactoryNumbers` alongside them.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .charts import Bin, make_bins
from .models import Run, WorkItem

WINDOW_DAYS: dict[str, int | None] = {"7d": 7, "30d": 30, "90d": 90, "all": None}
DEFAULT_WINDOW = "30d"
# The Run kinds the Runs chart stacks, bottom first. Audit and retro share the last ramp step.
RUN_KIND_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Triage", (Run.Kind.TRIAGE,)),
    ("Implement", (Run.Kind.IMPLEMENT,)),
    ("Steward", (Run.Kind.STEWARD,)),
    ("Audit & retro", (Run.Kind.AUDIT, Run.Kind.RETRO)),
]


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
class FactoryNumbers:
    """The numbers for one window and repo filter (short repo names; empty means every repo)."""

    window: Window
    repos: frozenset[str]
    runs: RunNumbers
    pr_outcomes: PrOutcomes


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


def factory_numbers(window: Window, repos: Collection[str] = ()) -> FactoryNumbers:
    """Work out the numbers for ``window``, limited to the short repo names in ``repos`` (none: all repos).

    A Run counts on the day it finished, or started where it has not finished.
    """
    count = len(window.bins)
    by_kind = {name: [0] * count for name, _ in RUN_KIND_GROUPS}
    group_of = {kind: name for name, kinds in RUN_KIND_GROUPS for kind in kinds}
    stuck, asked = [0] * count, [0] * count
    for run in Run.objects.select_related("work_item"):
        i = window.index(run.finished_at or run.started_at)
        if i is None or not _wanted(run.repo, repos):
            continue
        by_kind[group_of[run.kind]][i] += 1
        stuck[i] += run.is_stuck
        asked[i] += run.asked_you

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
    return FactoryNumbers(window, frozenset(repos), RunNumbers(by_kind, stuck, asked), PrOutcomes(merged, closed, still_open))
