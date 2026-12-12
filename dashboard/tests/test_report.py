
from core.models import Report
from core.report import (
    MET,
    MOVED,
    NOT_MOVED,
    PENDING,
    WORSE,
    Verdict,
    fmt,
    metric,
    value_of,
    verdict,
)


def report(week: str = "2026-12-03", **factory: float) -> Report:
    return Report(week=week, factory=factory, sessions={})


def judge(item: dict, now: Report, nxt: Report | None) -> Verdict:
    return verdict({"metric": "cost", "from": 2, "to": 1, **item}, now, nxt)


def test_met_when_a_lower_is_better_target_is_reached() -> None:
    v = judge({}, report(cost=2), report(cost=0.8))
    assert (v.kind, v.start, v.actual, v.target) == (MET, 2, 0.8, 1)


def test_moved_toward_the_target_without_reaching_it() -> None:
    assert judge({}, report(cost=2), report(cost=1.5)).kind == MOVED


def test_not_moved_when_the_number_stayed() -> None:
    assert judge({}, report(cost=2), report(cost=2)).kind == NOT_MOVED


def test_worse_when_a_lower_is_better_number_went_up() -> None:
    assert judge({}, report(cost=2), report(cost=3)).kind == WORSE


def test_a_higher_is_better_metric_reads_the_other_way() -> None:
    item = {"metric": "merged", "from": 2, "to": 5}
    assert verdict(item, report(merged=2), report(merged=5)).kind == MET
    assert verdict(item, report(merged=2), report(merged=4)).kind == MOVED
    assert verdict(item, report(merged=2), report(merged=1)).kind == WORSE


def test_a_missing_from_is_that_weeks_value() -> None:
    v = verdict({"metric": "cost", "to": 1}, report(cost=2), report(cost=1.5))
    assert (v.kind, v.start) == (MOVED, 2)


def test_pending_without_a_next_report_or_a_number_in_it() -> None:
    assert judge({}, report(cost=2), None).kind == PENDING
    assert judge({}, report(cost=2), report("2026-12-10", runs=4)).kind == PENDING
    assert judge({}, report(cost=2), None).word == "Judged in the next Report"


def test_a_metric_with_no_direction_follows_from_to_target() -> None:
    up = {"metric": "runs", "from": 4, "to": 8}
    assert verdict(up, report(runs=4), report(runs=6)).kind == MOVED
    assert verdict({"metric": "runs", "from": 8, "to": 4}, report(runs=8), report(runs=6)).kind == MOVED
    assert verdict(up, report(runs=4), report(runs=3)).kind == WORSE


def test_values_come_from_factory_sessions_or_detail() -> None:
    r = Report(week="2026-12-03", factory={"cost": 1}, sessions={"sessions": 3}, detail={"extra_reads": 7})
    assert [value_of(r, k) for k in ("cost", "sessions", "extra_reads", "nope")] == [1, 3, 7, None]


def test_labels_and_formats_come_from_the_config() -> None:
    assert metric("cost").label == "Cost"
    assert fmt("cost", 1.5) == "$1.50" and fmt("cache_share", 0.42) == "42%" and fmt("input_tokens", 2_500_000) == "2.5M"
