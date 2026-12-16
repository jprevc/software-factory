"""The chart kit: scales, ticks and bins in Python, and the geometry the chart templates draw.

There is no charting library. Each chart is a :class:`StackedChart` that ``core/chart/stacked.html`` renders as
inline SVG, with a collapsed Table twin carrying the same numbers.
"""

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

DAY_BINS_MAX_DAYS = 31
LOG_STEPS = (1, 2, 5)
COLUMN_MAX_WIDTH = 24
COLUMN_RADIUS = 4
SEGMENT_GAP = 2
# The lead time axis, in seconds: 5 min to 30 d on a log scale, with a tick at each natural step.
LEAD_LOW = 5 * 60
LEAD_HIGH = 30 * 86400
LEAD_TICKS = (300, 900, 3600, 4 * 3600, 86400, 3 * 86400, 7 * 86400, 30 * 86400)


def nice_ticks(top: float, *, target: int = 4) -> list[float]:
    """Axis ticks from 0 up to the first step multiple that covers ``top``, in steps of 1, 2, 5 or 10 times a power of ten.

    :param top: the largest value the axis must reach.
    :param target: roughly how many intervals the axis should have.
    :returns: the ticks, starting at 0; ``[0, 1]`` when ``top`` is not positive.
    """
    if top <= 0:
        return [0, 1]
    raw = top / target
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(s * magnitude for s in (1, 2, 5, 10) if raw <= s * magnitude)
    count = math.ceil(top / step - 1e-9)
    return [round(step * i, 10) for i in range(count + 1)]


def log_ticks(low: float, high: float) -> list[float]:
    """Ticks on a log axis: the 1, 2 and 5 times each power of ten that fall within ``low`` to ``high``.

    :param low: the smallest value on the axis; must be positive.
    :param high: the largest value on the axis.
    :returns: the ticks, ascending.
    """
    if low <= 0 or high < low:
        raise ValueError("a log axis needs 0 < low <= high")
    ticks: list[float] = []
    power = math.floor(math.log10(low))
    while 10**power <= high:
        for step in LOG_STEPS:
            value = step * 10.0**power
            if low <= value <= high:
                ticks.append(round(value, 10))
        power += 1
    return ticks


def log_position(value: float, low: float, high: float) -> float:
    """Where ``value`` falls on a log axis from ``low`` to ``high``: 0 at the bottom, 1 at the top, clamped."""
    span = math.log(high) - math.log(low)
    return min(1.0, max(0.0, (math.log(max(value, low)) - math.log(low)) / span))


def linear_position(value: float, top: float) -> float:
    """Where ``value`` falls on a linear axis from 0 to ``top``: 0 at the bottom, 1 at the top."""
    return value / top if top else 0.0


@dataclass(frozen=True)
class Bin:
    """One column's span of days: ``start`` to ``end`` (exclusive), its tooltip ``label`` and its axis label ``short``."""

    start: date
    end: date
    label: str
    short: str


@dataclass(frozen=True)
class Bins:
    """The bins a chart is cut into, and whether each is a day or a week."""

    grain: str
    bins: list[Bin]


def make_bins(first: date, last: date) -> Bins:
    """Cut the days ``first`` to ``last`` (inclusive) into day bins, or into week bins from Monday past 31 days.

    :returns: the grain, ``"day"`` or ``"week"``, and the bins in order.
    """
    days = (last - first).days + 1
    grain = "day" if days <= DAY_BINS_MAX_DAYS else "week"
    cur = first if grain == "day" else first - timedelta(days=first.weekday())
    size = timedelta(days=1 if grain == "day" else 7)
    bins: list[Bin] = []
    while cur <= last:
        label = f"wk {cur:%-d %b}" if grain == "week" else f"{cur:%a %-d %b}"
        bins.append(Bin(cur, cur + size, label, f"{cur:%-d %b}"))
        cur += size
    return Bins(grain, bins)


def category_bins(shorts: Sequence[str], labels: Sequence[str]) -> list[Bin]:
    """Bins for a histogram over named categories: axis label ``shorts``, tooltip ``labels``.

    They cover no days (``start`` and ``end`` are ``date.min``).
    """
    return [Bin(date.min, date.min, label, short) for short, label in zip(shorts, labels, strict=True)]


def axis_label(index: int, count: int, bin_: Bin, grain: str) -> str:
    """The x-axis label under column ``index`` of ``count``, or "" when the column goes without one."""
    if grain == "category":
        return bin_.short
    if grain == "day" and count <= 8:
        return f"{bin_.start:%a %-d}"
    step = 7 if grain == "day" else max(1, count // 7)
    if count <= 8:
        step = 1
    return bin_.short if (count - 1 - index) % step == 0 else ""


@dataclass(frozen=True)
class Series:
    """One stacked series: its ``name``, CSS ``color`` (a custom property) and a value per bin."""

    name: str
    color: str
    values: Sequence[float]


@dataclass(frozen=True)
class Lane:
    """A row of marks under the axis: its ``name``, mark ``shape`` (``dot``, ``ring`` or ``diamond``) and a count per bin."""

    name: str
    shape: str
    color: str
    counts: Sequence[int]


@dataclass(frozen=True)
class Segment:
    """One drawn piece of a column: its SVG ``path`` and CSS ``color``."""

    path: str
    color: str


@dataclass(frozen=True)
class Mark:
    """A lane mark in a column: its centre, shape, colour and the count to print beside it ("" when there is no room)."""

    x: float
    y: float
    shape: str
    color: str
    count: str


@dataclass(frozen=True)
class Column:
    """One bin's column: its hit area, ``segments``, lane ``marks`` and the ``tip`` JSON for ``data-tip``.

    ``cap`` is the value printed on top of the column ("" for none), at ``cap_x``, ``cap_y``.
    """

    slot_x: float
    slot_width: float
    segments: list[Segment]
    marks: list[Mark]
    tip: str
    cap: str = ""
    cap_x: float = 0.0
    cap_y: float = 0.0


@dataclass(frozen=True)
class Divider:
    """A dashed vertical reference line at horizontal position ``x``, with its ``label`` beside the top."""

    x: float
    label: str


@dataclass(frozen=True)
class Tick:
    """A y-axis tick: the vertical position ``y`` and its ``label``."""

    y: float
    label: str


@dataclass(frozen=True)
class XLabel:
    """An x-axis label at horizontal position ``x``."""

    x: float
    text: str


@dataclass(frozen=True)
class LaneLabel:
    """The name of a lane, drawn at the left of its row at vertical position ``y``."""

    y: float
    text: str


@dataclass(frozen=True)
class StackedChart:
    """A stacked-column chart ready to render: SVG geometry, a legend and the Table twin's header and rows.

    ``legend`` lists (name, shape, color); ``table_rows`` has one row per bin, its label first.
    """

    title: str
    headline: str
    aria: str
    width: int
    height: int
    left: float
    right: float
    baseline: float
    yticks: list[Tick]
    xlabels: list[XLabel]
    lane_labels: list[LaneLabel]
    columns: list[Column]
    legend: list[tuple[str, str, str]]
    table_header: list[str]
    table_rows: list[list[str]] = field(default_factory=list)
    divider: Divider | None = None
    kind: str = "stacked"


@dataclass(frozen=True)
class Dot:
    """One point of a scatter chart: its centre, ``color`` and the ``tip`` JSON for ``data-tip``."""

    x: float
    y: float
    color: str
    tip: str


@dataclass(frozen=True)
class MedianLine:
    """A dashed horizontal reference line at height ``y``, with its ``label`` at the right end."""

    y: float
    label: str


@dataclass(frozen=True)
class ScatterChart:
    """A scatter chart on a log y axis, ready to render. It shares the stacked chart's frame fields.

    ``table_rows`` has one row per dot, in the dots' order.
    """

    title: str
    headline: str
    aria: str
    width: int
    height: int
    left: float
    right: float
    baseline: float
    yticks: list[Tick]
    xlabels: list[XLabel]
    dots: list[Dot]
    median: MedianLine | None
    legend: list[tuple[str, str, str]]
    table_header: list[str]
    table_rows: list[list[str]]
    lane_labels: list[LaneLabel] = field(default_factory=list)
    kind: str = "scatter"


def _column_path(x: float, y: float, w: float, h: float, round_top: bool) -> str:
    r = min(COLUMN_RADIUS, h, w / 2) if round_top else 0
    return (
        f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
        f"H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z"
    )


def stacked_chart(
    *,
    title: str,
    headline: str,
    aria: str,
    grain: str,
    bins: Sequence[Bin],
    series: Sequence[Series],
    lanes: Sequence[Lane] = (),
    width: int = 640,
    height: int = 200,
    tick_fmt: Callable[[float], str] = lambda v: f"{v:g}",
    value_fmt: Callable[[float], str] = lambda v: f"{v:g}",
    caps: bool = False,
    divider_after: int | None = None,
    divider_label: str = "",
) -> StackedChart:
    """Lay out stacked columns, one per bin, with the series stacked bottom first and the lanes under the axis.

    :param tick_fmt: prints an axis tick.
    :param value_fmt: prints a value in a tooltip, a cap or the Table.
    :param caps: print each column's total on top of it.
    :param divider_after: draw a dashed line between this bin and the next, labelled ``divider_label``.
    """
    count = len(bins)
    left = 84.0 if lanes else 46.0
    right, top = 10.0, 12.0
    lane_height = 18 * len(lanes)
    plot_w = width - left - right
    plot_h = height - top - 24 - lane_height
    totals = [sum(s.values[i] for s in series) for i in range(count)]
    ticks = nice_ticks(max(totals, default=0))
    ceiling = ticks[-1]
    slot = plot_w / max(count, 1)
    bar = min(COLUMN_MAX_WIDTH, slot * 0.62)
    baseline = top + plot_h

    columns: list[Column] = []
    for i, b in enumerate(bins):
        x = left + slot * i + (slot - bar) / 2
        present = [s for s in series if s.values[i] > 0]
        segments: list[Segment] = []
        y0 = baseline
        for j, s in enumerate(present):
            h = linear_position(s.values[i], ceiling) * plot_h
            last = j == len(present) - 1
            segments.append(Segment(_column_path(x, y0 - h, bar, h if last else max(1.0, h - SEGMENT_GAP), last), s.color))
            y0 -= h
        marks: list[Mark] = []
        for k, lane in enumerate(lanes):
            n = lane.counts[i]
            if n:
                label = str(n) if n > 1 and slot >= 30 else ""
                marks.append(Mark(x + bar / 2, baseline + 26 + 18 * k, lane.shape, lane.color, label))
        rows = [[value_fmt(s.values[i]), s.name, s.color] for s in series]
        rows += [[str(ln.counts[i]), ln.name, ln.color] for ln in lanes if ln.counts[i]]
        tip_title = f"{b.label} · {value_fmt(totals[i])} total" if len(series) > 1 else b.label
        tip = json.dumps({"t": tip_title, "r": rows})
        cap = value_fmt(totals[i]) if caps else ""
        columns.append(
            Column(left + slot * i, slot, segments, marks, tip, cap, x + bar / 2, baseline - linear_position(totals[i], ceiling) * plot_h - 4)
        )

    return StackedChart(
        title=title,
        headline=headline,
        aria=aria,
        width=width,
        height=height,
        left=left,
        right=width - right,
        baseline=baseline,
        yticks=[Tick(baseline - linear_position(t, ceiling) * plot_h, tick_fmt(t)) for t in ticks],
        xlabels=[
            XLabel(left + slot * i + slot / 2, text)
            for i, b in enumerate(bins)
            if (text := axis_label(i, count, b, grain))
        ],
        lane_labels=[LaneLabel(baseline + 30 + 18 * k, lane.name) for k, lane in enumerate(lanes)],
        columns=columns,
        legend=[(s.name, "swatch", s.color) for s in series] + [(ln.name, ln.shape, ln.color) for ln in lanes],
        table_header=["", *(s.name for s in series), *(ln.name for ln in lanes)],
        table_rows=[
            [b.label, *(value_fmt(s.values[i]) for s in series), *(str(ln.counts[i]) for ln in lanes)]
            for i, b in enumerate(bins)
        ],
        divider=Divider(left + slot * (divider_after + 1), divider_label) if divider_after is not None else None,
    )


def format_duration(seconds: float) -> str:
    """A lead time for people: "12 min", "1 h 56" (under a day) or "28.2 d"."""
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    if seconds < 86400:
        minutes = round(seconds / 60)
        return f"{minutes // 60} h {minutes % 60:02d}"
    return f"{seconds / 86400:.1f} d"


def percentile(values: Sequence[float], share: float) -> float:
    """The nearest-rank percentile: the smallest value that ``share`` (0 to 1) of ``values`` are at or below."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def median(values: Sequence[float]) -> float:
    """The middle of ``values``; the mean of the two middle ones when there is an even number."""
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


@dataclass(frozen=True)
class ScatterPoint:
    """One dot: when it happened (``at``), its lead time in ``seconds``, its ``name`` and what it ``ends_at``."""

    at: datetime
    seconds: float
    name: str
    ends_at: str


def lead_time_chart(
    *,
    title: str,
    headline: str,
    aria: str,
    first: date,
    last: date,
    grain: str,
    bins: Sequence[Bin],
    points: Sequence[ScatterPoint],
    color: str,
    width: int = 640,
    height: int = 220,
) -> ScatterChart:
    """Lay out one dot per point: x is ``at`` within ``first`` to ``last``, y is lead time on a log axis (5 min to 30 d).

    A dashed median line, labelled at its right end, crosses the dots when there are any.
    """
    left, right, top = 52.0, 10.0, 12.0
    plot_w, plot_h = width - left - right, height - top - 24
    baseline = top + plot_h
    days = (last - first).days + 1
    start = datetime.combine(first, time.min, tzinfo=UTC)
    span = days * 86400

    def y_of(seconds: float) -> float:
        return baseline - log_position(seconds, LEAD_LOW, LEAD_HIGH) * plot_h

    ordered = sorted(points, key=lambda p: p.at)
    dots = [
        Dot(
            left + plot_w * min(1.0, max(0.0, (p.at - start).total_seconds() / span)),
            y_of(p.seconds),
            color,
            json.dumps({"t": p.name, "r": [[format_duration(p.seconds), f"lead time, ends at {p.ends_at}", color]]}),
        )
        for p in ordered
    ]
    mid = median([p.seconds for p in points]) if points else None
    count = len(bins)
    return ScatterChart(
        title=title,
        headline=headline,
        aria=aria,
        width=width,
        height=height,
        left=left,
        right=width - right,
        baseline=baseline,
        yticks=[Tick(y_of(t), format_duration(t)) for t in LEAD_TICKS],
        xlabels=[
            XLabel(left + plot_w * min(1.0, max(0.0, ((b.start - first).days + (b.end - b.start).days / 2) / days)), text)
            for i, b in enumerate(bins)
            if (text := axis_label(i, count, b, grain))
        ],
        dots=dots,
        median=MedianLine(y_of(mid), f"median {format_duration(mid)}") if mid is not None else None,
        legend=[("Agent PR", "dot", color)],
        table_header=["Agent PR", "Ends at", "Lead time", "Deployed"],
        table_rows=[[p.name, p.ends_at, format_duration(p.seconds), f"{p.at:%-d %b %H:%M}"] for p in ordered],
    )
