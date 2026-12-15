import math
from datetime import date

import pytest

from core.charts import (
    Lane,
    Series,
    category_bins,
    format_duration,
    log_position,
    log_ticks,
    make_bins,
    median,
    nice_ticks,
    percentile,
    stacked_chart,
)


@pytest.mark.parametrize(
    ("top", "ticks"),
    [
        (0, [0, 1]),
        (3, [0, 1, 2, 3]),
        (7, [0, 2, 4, 6, 8]),
        (23, [0, 10, 20, 30]),
        (74, [0, 20, 40, 60, 80]),
        (100, [0, 50, 100]),
        (0.3, [0, 0.1, 0.2, 0.3]),
    ],
)
def test_nice_ticks_start_at_zero_and_cover_the_top(top: float, ticks: list[float]) -> None:
    assert nice_ticks(top) == ticks
    assert ticks[-1] >= top


def test_log_ticks_are_ones_twos_and_fives_inside_the_range() -> None:
    assert log_ticks(3, 400) == [5, 10, 20, 50, 100, 200]
    assert log_ticks(0.1, 1) == [0.1, 0.2, 0.5, 1]


def test_log_ticks_refuse_a_non_positive_axis() -> None:
    with pytest.raises(ValueError):
        log_ticks(0, 10)


def test_log_position_spans_the_axis_and_clamps() -> None:
    assert log_position(1, 1, 100) == 0
    assert log_position(10, 1, 100) == pytest.approx(0.5)
    assert log_position(100, 1, 100) == 1
    assert log_position(1000, 1, 100) == 1
    assert log_position(0.001, 1, 100) == 0


def test_bins_are_days_up_to_31_days() -> None:
    binned = make_bins(date(2026, 11, 11), date(2026, 12, 11))  # 31 days
    bins = binned.bins
    assert binned.grain == "day"
    assert len(bins) == 31
    assert bins[0].start == date(2026, 11, 11)
    assert all((b.end - b.start).days == 1 for b in bins)


def test_bins_switch_to_weeks_from_monday_at_32_days() -> None:
    binned = make_bins(date(2026, 11, 10), date(2026, 12, 11))  # 32 days; 10 Nov is a Tuesday
    bins = binned.bins
    assert binned.grain == "week"
    assert bins[0].start == date(2026, 11, 9)
    assert all(b.start.weekday() == 0 and (b.end - b.start).days == 7 for b in bins)
    assert bins[-1].start <= date(2026, 12, 11) < bins[-1].end


def test_a_chart_has_one_column_per_bin_and_tips_on_all() -> None:
    bins = make_bins(date(2026, 12, 1), date(2026, 12, 7)).bins
    chart = stacked_chart(
        title="T", headline="H", aria="A", grain="day", bins=bins,
        series=[Series("a", "var(--x)", [1, 0, 2, 0, 0, 0, 3])],
        lanes=[Lane("Stuck", "dot", "var(--bad)", [0, 0, 1, 0, 0, 0, 0])],
    )
    assert len(chart.columns) == 7
    assert all('"t"' in c.tip for c in chart.columns)
    assert chart.yticks[-1].label == "3"
    assert [r[1:] for r in chart.table_rows][2] == ["2", "1"]


def test_a_known_lead_time_sits_where_the_log_axis_puts_it() -> None:
    from datetime import UTC, datetime

    from core.charts import LEAD_HIGH, LEAD_LOW, ScatterPoint, lead_time_chart

    bins = make_bins(date(2026, 12, 1), date(2026, 12, 7)).bins
    at = datetime(2026, 12, 4, 12, tzinfo=UTC)
    chart = lead_time_chart(
        title="T", headline="H", aria="A", first=date(2026, 12, 1), last=date(2026, 12, 7), grain="day", bins=bins,
        points=[ScatterPoint(at, 3600, "a#1", "deployed")], color="var(--x)",
    )
    height = chart.baseline - 12.0  # the plot's height
    expected = chart.baseline - height * (math.log(3600 / LEAD_LOW) / math.log(LEAD_HIGH / LEAD_LOW))
    assert chart.dots[0].y == pytest.approx(expected)
    assert chart.median is not None and chart.median.y == pytest.approx(expected)
    assert chart.median.label == "median 1 h 00"
    # 4 Dec noon is 3.5 of 7 days across.
    assert chart.dots[0].x == pytest.approx(chart.left + (chart.right - chart.left) * 3.5 / 7)
    assert [t.label for t in chart.yticks][0] == "5 min" and [t.label for t in chart.yticks][-1] == "30.0 d"


def test_durations_read_in_minutes_hours_and_days() -> None:
    assert [format_duration(s) for s in (30, 600, 6960, 28.2 * 86400)] == ["1 min", "10 min", "1 h 56", "28.2 d"]


def test_percentile_and_median() -> None:
    assert median([3, 1, 2]) == 2 and median([1, 2, 3, 4]) == 2.5
    assert percentile(list(range(1, 11)), 0.9) == 9


def test_a_histogram_has_a_divider_between_two_bins_and_a_cap_on_each() -> None:
    bins = category_bins(["0", "1", "2", "3"], ["0", "1", "2", "3"])
    chart = stacked_chart(
        title="T", headline="H", aria="A", grain="category", bins=bins, series=[Series("a", "var(--x)", [4, 0, 2, 1])],
        caps=True, divider_after=2, divider_label="stop",
    )
    assert [c.cap for c in chart.columns] == ["4", "0", "2", "1"]
    assert chart.divider is not None
    assert chart.columns[2].slot_x < chart.divider.x == pytest.approx(chart.columns[3].slot_x)
    assert [x.text for x in chart.xlabels] == ["0", "1", "2", "3"]
