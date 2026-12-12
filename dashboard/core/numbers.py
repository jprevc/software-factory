"""The factory numbers: what the dashboard's Metrics tab and ``/api/report`` both read.

One function per window and repo filter. It works out the Runs by kind (with Stuck and Asked you) and the Agent PR
outcomes; cost, Rounds, lead time and Deploys add to :class:`FactoryNumbers` alongside them.
"""

import statistics
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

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


def runs_in(window: Window, repos: Collection[str] = ()) -> list[tuple[Run, int]]:
    """The Runs counted in ``window`` with their bin: a Run counts on the day it finished, or started if it has not."""
    found = []
    for run in Run.objects.select_related("work_item"):
        i = window.index(run.finished_at or run.started_at)
        if i is not None and _wanted(run.repo, repos):
            found.append((run, i))
    return found


def factory_numbers(window: Window, repos: Collection[str] = ()) -> FactoryNumbers:
    """Work out the numbers for ``window``, limited to the short repo names in ``repos`` (none: all repos).

    A Run counts on the day it finished, or started where it has not finished.
    """
    count = len(window.bins)
    by_kind = {name: [0] * count for name, _ in RUN_KIND_GROUPS}
    group_of = {kind: name for name, kinds in RUN_KIND_GROUPS for kind in kinds}
    stuck, asked = [0] * count, [0] * count
    for run, i in runs_in(window, repos):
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
        j = window.index(pr.closed_at)
        if j is not None:
            (merged if pr.state == "merged" else closed)[j] += 1
    return FactoryNumbers(window, frozenset(repos), RunNumbers(by_kind, stuck, asked), PrOutcomes(merged, closed, still_open))


# What the Owner is asked for: these labels on an open issue or Incident, or any open Agent PR (waiting to be merged).
WAITING_LABELS = frozenset({"needs-info", "ready-for-human", "grill", "human", "large", "close"})
KIND_ORDER = ("implement", "triage", "steward", "audit", "retro")


def _hours(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 3600


def report_numbers(window: Window) -> dict[str, Any]:
    """The factory numbers ``/api/report`` serves for ``window``: plain JSON values, no sessions."""
    runs = [r for r, _ in runs_in(window)]
    data = factory_numbers(window)
    cost = sum(r.cost_usd or 0 for r in runs)
    by_kind = []
    for kind in KIND_ORDER:
        k = [r for r in runs if r.kind == kind]
        if k:
            by_kind.append({
                "kind": kind, "runs": len(k), "results": dict(Counter(r.result or "none" for r in k).most_common()),
                "cost": round(sum(r.cost_usd or 0 for r in k), 2),
                "median_minutes": round(statistics.median((r.duration_s or 0) / 60 for r in k), 1),
                "median_turns": statistics.median(r.turns or 0 for r in k),
            })
    agent_prs = list(WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR))
    merged = [p for p in agent_prs if p.state == "merged" and window.index(p.closed_at) is not None]
    rounds = Counter(r.work_item_id for r in Run.objects.filter(kind=Run.Kind.STEWARD, work_item__kind=WorkItem.Kind.AGENT_PR))
    merged_out = [
        {"repo": p.repo, "number": p.number, "title": p.title, "url": p.url,
         "hours_to_merge": round(_hours(p.created_at, p.closed_at), 1) if p.created_at and p.closed_at else None,
         "rounds": rounds[p.pk]}
        for p in sorted(merged, key=lambda p: (p.closed_at is None, p.closed_at))
    ]
    hours: list[float] = [m["hours_to_merge"] for m in merged_out if isinstance(m["hours_to_merge"], float)]
    waiting = [
        {"repo": w.repo, "number": w.number, "title": w.title, "url": w.url, "kind": w.kind, "labels": w.labels}
        for w in WorkItem.objects.filter(state="open", kind__in=[WorkItem.Kind.ISSUE, WorkItem.Kind.AGENT_PR, WorkItem.Kind.INCIDENT])
        .order_by("repo", "number")
        if w.kind == WorkItem.Kind.AGENT_PR or WAITING_LABELS & set(w.labels)
    ]
    top = sorted(runs, key=lambda r: -(r.cost_usd or 0))[:3]
    skills = Counter(s for r in runs for s in r.skills)
    impl = [r for r in runs if r.kind == Run.Kind.IMPLEMENT]
    return {
        "totals": {
            "runs": data.runs.total, "cost": round(cost, 2), "stuck": sum(data.runs.stuck),
            "asked_you": sum(data.runs.asked_you), "merged": len(merged_out),
            "opened": sum(1 for p in agent_prs if window.index(p.created_at) is not None),
            "median_hours_to_merge": round(statistics.median(hours), 1) if hours else None,
            "impl_no_result": sum(1 for r in impl if r.result.startswith("none")),
        },
        "outcomes": by_kind,
        "merged": merged_out,
        "waiting": waiting,
        "top_runs": [
            {"repo": r.repo, "issue": r.work_item.number if r.work_item else None, "kind": r.kind, "result": r.result,
             "url": r.url, "cost": round(r.cost_usd or 0, 2), "turns": r.turns,
             "tools": dict(sorted(r.tools.items(), key=lambda x: -x[1])[:5])}
            for r in top
        ],
        "skills": dict(skills.most_common()),
        "tdd_implement_runs": sum("tdd" in r.skills for r in impl),
        "implement_runs": len(impl),
    }
