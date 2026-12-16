"""The Report tab's numbers: the follow-through ledger, the number board and the evidence.

Everything here is derived on read from the stored Reports, Runs and Work items; nothing derived is saved.
A *metric* is a key in ``config/report-metrics.json``; its value for a week comes from that Report's ``factory``,
``sessions`` or ``detail`` JSON.
"""

import json
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings

from .models import Report, Run, WorkItem
from .numbers import short_repo

SESSION_KEYS = frozenset({"sessions", "input_tokens", "cache_share", "big_results", "extra_reads", "tool_errors", "compactions"})
NOW = "now"
BAR_STEP, BAR_HEIGHT = 10, 24


# -- metrics

@dataclass(frozen=True)
class Metric:
    """A metric a Report tracks: its key, label, unit and whether higher or lower is better."""

    key: str
    label: str
    unit: str
    better: str  # higher, lower or none

    @property
    def is_sessions(self) -> bool:
        """Returns whether the metric comes from the sessions totals."""
        return self.key in SESSION_KEYS


def _config_path() -> Path:
    return Path(getattr(settings, "REPORT_METRICS", Path(settings.BASE_DIR).parent / "config" / "report-metrics.json"))


def metrics() -> list[Metric]:
    """The metrics in ``config/report-metrics.json``, read on every call so an edit shows without a restart."""
    data = json.loads(_config_path().read_text())["metrics"]
    return [Metric(m["key"], m["label"], m["unit"], m["better"]) for m in data]


def metric(key: str) -> Metric:
    """Returns the metric with this key, or a plain one named by the key when none is configured."""
    return next((m for m in metrics() if m.key == key), Metric(key, key, "", "none"))


def value_of(report: Report, key: str) -> float | None:
    """A metric's value in a Report: its factory totals, its sessions totals, then the sessions detail."""
    detail = report.detail if isinstance(report.detail, dict) else {}
    for source in (report.factory, report.sessions, detail):
        v = source.get(key) if isinstance(source, dict) else None
        if isinstance(v, int | float) and not isinstance(v, bool):
            return v
    return None


def fmt(key: str, value: float | None) -> str:
    """A value as the dashboard prints it, by the metric's unit."""
    if value is None:
        return "—"
    unit = metric(key).unit
    if unit == "USD":
        return f"${value:,.2f}"
    if unit == "ratio":
        return f"{value:.0%}"
    if unit == "hours":
        return f"{value:g} h"
    if unit == "tokens":
        for size, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
            if abs(value) >= size:
                return f"{value / size:.1f}{suffix}"
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


# -- verdicts

MET, MOVED, NOT_MOVED, WORSE, PENDING = "met", "moved", "not-moved", "worse", "pending"
VERDICT_WORDS = {MET: "Met", MOVED: "Moved", NOT_MOVED: "Not moved", WORSE: "Worse", PENDING: "Judged in the next Report"}


@dataclass(frozen=True)
class Verdict:
    """How a ledger item came out: its start, the next Report's actual value, and its target."""

    kind: str
    start: float | None  # the item's from, or its week's value
    actual: float | None  # the next Report's value
    target: float | None

    @property
    def word(self) -> str:
        """Returns the verdict as the word the ledger shows: "Met", "Moved", "Not moved", "Worse" or "Judged in the next Report"."""
        return VERDICT_WORDS[self.kind]


def _number(v: Any) -> float | None:
    return v if isinstance(v, int | float) and not isinstance(v, bool) else None


def verdict(item: dict[str, Any], week: Report, following: Report | None) -> Verdict:
    """Judge an audit item against the next filed Report, by its metric's better direction.

    A missing ``from`` is the item's own week's value. A metric with no better direction takes the direction from
    ``from`` to ``to``. Without a next Report, or a number in it, the item is still pending.
    """
    key = str(item.get("metric", ""))
    target = _number(item.get("to"))
    start = _number(item.get("from"))
    if start is None:
        start = value_of(week, key)
    actual = value_of(following, key) if following else None
    if actual is None or start is None or target is None:
        return Verdict(PENDING, start, actual, target)
    direction = metric(key).better
    if direction == "none":
        direction = "higher" if target >= start else "lower"
    sign = 1 if direction == "higher" else -1
    if (actual - target) * sign >= 0:
        return Verdict(MET, start, actual, target)
    gain = (actual - start) * sign
    return Verdict(MOVED if gain > 0 else NOT_MOVED if gain == 0 else WORSE, start, actual, target)


# -- the ledger

@dataclass
class LedgerRow:
    """One line of the Reports ledger: what changed or what was asked of the Owner, in a week, and how it came out."""

    week: str
    week_label: str
    kind: str  # Changed, For you, Nothing or Answer
    text: str
    detail: str = ""
    number: str = ""
    verdict: Verdict | None = None
    start_text: str = ""
    actual_text: str = ""
    target_text: str = ""
    pr_url: str = ""
    pr_ref: str = ""
    pr_state: str = ""
    link: str = ""
    selected: bool = False
    first_of_week: bool = False


def week_label(week: str) -> str:
    """Returns the week as the day and month it starts on, such as "9 Dec"."""
    d = date.fromisoformat(week)
    return f"{d.day} {d:%b}"


_PR_URL = re.compile(r"github\.com/([^/]+/[^/]+)/pull/(\d+)")


def _pr_fields(url: str) -> tuple[str, str]:
    m = _PR_URL.search(url)
    if not m:
        return url, ""
    item = WorkItem.objects.filter(repo=m.group(1), number=int(m.group(2))).first()
    return f"{short_repo(m.group(1))}#{m.group(2)}", item.state if item else ""


def _item_row(report: Report, following: Report | None, item: dict[str, Any], kind: str) -> LedgerRow:
    key = str(item.get("metric", ""))
    v = verdict(item, report, following)
    row = LedgerRow(
        week=report.week, week_label=week_label(report.week), kind=kind,
        text=str(item.get("what", "")), detail=str(item.get("why") or item.get("detail") or ""),
        number=metric(key).label, verdict=v,
        start_text=fmt(key, v.start), actual_text=fmt(key, v.actual), target_text=fmt(key, v.target),
    )
    if kind == "Changed" and item.get("pr"):
        row.pr_url = str(item["pr"])
        row.pr_ref, row.pr_state = _pr_fields(row.pr_url)
    return row


def ledger_rows(reports: list[Report], selected: str | None) -> dict[str, list[LedgerRow]]:
    """Rows per week, keyed by week, newest week first. ``reports`` is ascending by week."""
    out: dict[str, list[LedgerRow]] = {}
    for i, report in reversed(list(enumerate(reports))):
        following = reports[i + 1] if i + 1 < len(reports) else None
        label = week_label(report.week)
        audit = report.audit
        rows: list[LedgerRow] = []
        if audit is None:
            first = report.audit_markdown.strip().splitlines()[0][:160] if report.audit_markdown.strip() else "Not answered yet"
            rows.append(LedgerRow(report.week, label, "Answer", first, link=report.audit_url))
        else:
            rows += [_item_row(report, following, c, "Changed") for c in audit.get("changed") or []]
            rows += [_item_row(report, following, s, "For you") for s in audit.get("suggestions") or []]
            if not rows:
                rows.append(LedgerRow(report.week, label, "Nothing", str(audit.get("summary", ""))))
        rows[0].first_of_week = True
        for r in rows:
            r.selected = report.week == selected
        out[report.week] = rows
    return out


# -- the number board

@dataclass
class BoardRow:
    """One row of the Report board: a metric, its value, the change since last week and a bar per week."""

    label: str
    value: str
    change: str = ""
    word: str = ""  # better, worse or empty
    bars: list[tuple[str, int, str, str, bool]] = field(default_factory=list)  # title, x, y, height, selected

    @property
    def width(self) -> int:
        """Returns the width the row's bars take, one step per bar."""
        return len(self.bars) * BAR_STEP


def _board_row(m: Metric, current: float | None, previous: float | None, reports: list[Report], selected: str | None) -> BoardRow:
    row = BoardRow(m.label, fmt(m.key, current))
    if current is not None and previous is not None:
        delta = current - previous
        row.change = ("+" if delta > 0 else "−" if delta < 0 else "±") + fmt(m.key, abs(delta)).removeprefix("—")
        if delta and m.better != "none":
            row.word = "better" if (delta > 0) == (m.better == "higher") else "worse"
    values = [(r.week, value_of(r, m.key)) for r in reports]
    top = max((v for _, v in values if v is not None), default=0)
    for i, (week, v) in enumerate(values):
        v = v or 0
        height = max(1.0, (v / top if top else 0.0) * BAR_HEIGHT)  # a zero week still shows a baseline
        row.bars.append((f"Week from {week_label(week)}: {fmt(m.key, v)}", i * BAR_STEP, f"{BAR_HEIGHT - height:.1f}", f"{height:.1f}", week == selected))
    return row


def board(reports: list[Report], index: int | None, live: dict[str, float] | None, with_sessions: bool) -> tuple[list[BoardRow], list[BoardRow]]:
    """The Factory and Your sessions columns for ``reports[index]``, against the week before.

    ``index`` None is the live "so far" view: the factory column from ``live``, against the last filed Report.
    """
    selected = reports[index].week if index is not None else None
    bars_from = reports if len(reports) > 1 else []
    factory: list[BoardRow] = []
    sessions: list[BoardRow] = []
    for m in metrics():
        if m.is_sessions and not with_sessions:
            continue
        if index is None:
            if m.is_sessions:
                continue
            current = live.get(m.key) if live else None
            previous = value_of(reports[-1], m.key) if reports else None
            row = _board_row(m, current, previous, [], None)
        else:
            current = value_of(reports[index], m.key)
            previous = value_of(reports[index - 1], m.key) if index > 0 else None
            row = _board_row(m, current, previous, bars_from, selected)
        (sessions if m.is_sessions else factory).append(row)
    return factory, sessions


# -- weeks and the picker

@dataclass(frozen=True)
class Chip:
    """A week chip on the Report picker: its label, link and whether it is the one shown."""

    label: str
    url: str
    current: bool = False


def week_url(week: str | None) -> str:
    """Returns the URL of the Report for the week, or of the live one when there is no week."""
    return "/report" + (f"?week={week}" if week else "")


@dataclass(frozen=True)
class Picker:
    """The Report picker: the week chips and the Earlier and Later links."""

    chips: list[Chip]
    earlier: str | None
    later: str | None


def picker(reports: list[Report], index: int | None) -> Picker:
    """The week chips and the Earlier and Later links (None where there is nowhere to go)."""
    count = len(reports)
    if not count:
        return Picker([], None, None)
    now = index is None
    at = count - 1 if index is None else index
    start = min(max(at - 2, 0), max(count - 6, 0))
    chips = [Chip(week_label(r.week), week_url(r.week), i == index) for i, r in enumerate(reports) if start <= i < start + 6]
    if now:
        return Picker(chips, week_url(reports[-1].week), None)
    earlier = week_url(reports[at - 1].week) if at > 0 else None
    later = week_url(reports[at + 1].week) if at + 1 < count else week_url(NOW)
    return Picker(chips, earlier, later)


# -- the factory half, derived from stored Runs and Work items

@dataclass
class KindRow:
    """The Runs of one kind in a Report's period: how many, how they ended, what they cost, and their medians."""

    kind: str
    runs: int
    results: list[tuple[str, int]]
    cost: float
    median_minutes: float
    median_turns: float


@dataclass
class PrRow:
    """A merged PR in a Report's period, with how long and how many Rounds it took."""

    title: str
    url: str
    ref: str
    hours: float
    rounds: int


@dataclass
class FactoryEvidence:
    """The factory's own numbers behind a Report: Runs by kind, the costliest Runs, merged PRs and totals."""

    by_kind: list[KindRow]
    expensive: list[Run]
    merged: list[PrRow]
    totals: dict[str, float]


def _at(day: date | datetime) -> datetime:
    return day if isinstance(day, datetime) else datetime(day.year, day.month, day.day, tzinfo=UTC)


def factory_evidence(start: datetime | None, end: datetime) -> FactoryEvidence:
    """The factory's runs and merged Agent PRs between ``start`` (None: from the beginning) and ``end``."""
    def inside(moment: datetime | None) -> bool:
        return moment is not None and (start is None or moment >= start) and moment < end

    runs = [r for r in Run.objects.select_related("work_item") if inside(r.finished_at or r.started_at)]
    by_kind: list[KindRow] = []
    for kind in ("implement", "triage", "steward", "audit", "retro"):
        k = [r for r in runs if r.kind == kind]
        if not k:
            continue
        by_kind.append(KindRow(
            kind, len(k), Counter(r.result or r.conclusion or "none" for r in k).most_common(),
            sum(r.cost_usd or 0 for r in k),
            statistics.median((r.duration_s or 0) / 60 for r in k), statistics.median(r.turns or 0 for r in k)))
    expensive = sorted(runs, key=lambda r: -(r.cost_usd or 0))[:3]
    prs = [p for p in WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR, state="merged") if inside(p.closed_at)]
    rounds = Counter(r.work_item_id for r in runs if r.is_round)
    merged = [
        PrRow(p.title, p.url, f"{short_repo(p.repo)}#{p.number}",
              ((p.closed_at - p.created_at).total_seconds() / 3600) if p.created_at and p.closed_at else 0.0, rounds[p.pk])
        for p in prs
    ]
    hours = [p.hours for p in merged]
    totals: dict[str, float] = {
        "runs": len(runs), "cost": round(sum(r.cost_usd or 0 for r in runs), 2), "merged": len(merged),
        "incidents": sum(1 for i in WorkItem.objects.filter(kind=WorkItem.Kind.INCIDENT) if inside(i.created_at)),
        "impl_no_result": sum(1 for r in runs if r.kind == "implement" and r.result.startswith("none")),
    }
    if hours:
        totals["median_hours_to_merge"] = round(statistics.median(hours), 1)
    return FactoryEvidence(by_kind, expensive, merged, totals)


def period(report: Report) -> tuple[datetime, datetime]:
    """The seven days a Report covers: from the date in its title."""
    start = _at(date.fromisoformat(report.week))
    return start, start + timedelta(days=7)
