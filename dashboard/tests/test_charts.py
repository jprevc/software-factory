from datetime import date

import pytest

from core.charts import (
    Lane,
    Series,
    log_position,
    log_ticks,
    make_bins,
    nice_ticks,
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
    grain, bins = make_bins(date(2026, 11, 11), date(2026, 12, 11))  # 31 days
    assert grain == "day"
    assert len(bins) == 31
    assert bins[0].start == date(2026, 11, 11)
    assert all((b.end - b.start).days == 1 for b in bins)


def test_bins_switch_to_weeks_from_monday_at_32_days() -> None:
    grain, bins = make_bins(date(2026, 11, 10), date(2026, 12, 11))  # 32 days; 10 Nov is a Tuesday
    assert grain == "week"
    assert bins[0].start == date(2026, 11, 9)
    assert all(b.start.weekday() == 0 and (b.end - b.start).days == 7 for b in bins)
    assert bins[-1].start <= date(2026, 12, 11) < bins[-1].end


def test_a_chart_has_one_column_per_bin_and_tips_on_all() -> None:
    _, bins = make_bins(date(2026, 12, 1), date(2026, 12, 7))
    chart = stacked_chart(
        title="T", headline="H", aria="A", grain="day", bins=bins,
        series=[Series("a", "var(--x)", [1, 0, 2, 0, 0, 0, 3])],
        lanes=[Lane("Stuck", "dot", "var(--bad)", [0, 0, 1, 0, 0, 0, 0])],
    )
    assert len(chart.columns) == 7
    assert all('"t"' in c.tip for c in chart.columns)
    assert chart.yticks[-1].label == "3"
    assert [r[1:] for r in chart.table_rows][2] == ["2", "1"]
