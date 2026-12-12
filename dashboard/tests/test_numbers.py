from datetime import UTC, date, datetime

import pytest

from core.models import Run, WorkItem
from core.numbers import factory_numbers, make_window

pytestmark = pytest.mark.django_db
TODAY = date(2026, 12, 11)


def at(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def run(repo: str, kind: str, day: int, result: str = "pr", conclusion: str = "success", n: int = 0) -> Run:
    return Run.objects.create(
        repo=repo, run_id=day * 100 + n, job=f"{kind} ({n})", kind=kind, status="completed",
        conclusion=conclusion, finished_at=at(day), result=result,
    )


def pr(repo: str, number: int, state: str, closed_day: int | None) -> WorkItem:
    return WorkItem.objects.create(
        kind=WorkItem.Kind.AGENT_PR, repo=repo, number=number, state=state,
        closed_at=at(closed_day) if closed_day else None,
    )


def test_window_keys_and_the_default() -> None:
    assert len(make_window("7d", TODAY, None).bins) == 7
    assert make_window("90d", TODAY, None).grain == "week"
    assert make_window("nonsense", TODAY, None).key == "30d"
    assert make_window("all", TODAY, date(2026, 12, 1)).first == date(2026, 12, 1)
    assert make_window("all", TODAY, None).first == TODAY


def test_runs_are_counted_by_kind_and_day() -> None:
    run("o/a", "triage", 10)
    run("o/a", "implement", 10, n=1)
    run("o/a", "audit", 11)
    run("o/a", "retro", 11, n=1)
    run("o/a", "steward", 1)  # before the 7-day window
    nums = factory_numbers(make_window("7d", TODAY, None))
    assert nums.runs.by_kind["Triage"] == [0, 0, 0, 0, 0, 1, 0]
    assert nums.runs.by_kind["Implement"][5] == 1
    assert nums.runs.by_kind["Audit & retro"][6] == 2
    assert nums.runs.by_kind["Steward"] == [0] * 7
    assert nums.runs.total == 4


def test_stuck_and_asked_you_are_counted_per_day() -> None:
    run("o/a", "implement", 11, result="stuck")
    run("o/a", "implement", 11, result="pr", conclusion="failure", n=1)
    run("o/a", "triage", 10, result="needs-info")
    run("o/a", "triage", 10, result="ready", n=1)
    nums = factory_numbers(make_window("7d", TODAY, None))
    assert nums.runs.stuck[6] == 2
    assert nums.runs.asked_you[5] == 1
    assert sum(nums.runs.stuck) == 2 and sum(nums.runs.asked_you) == 1


def test_the_repo_filter_uses_short_names() -> None:
    run("o/a", "triage", 11)
    run("o/b", "triage", 11, n=1)
    pr("o/a", 1, "merged", 11)
    pr("o/b", 2, "merged", 11)
    window = make_window("7d", TODAY, None)
    only_a = factory_numbers(window, ["a"])
    assert only_a.runs.total == 1
    assert sum(only_a.pr_outcomes.merged) == 1
    assert factory_numbers(window).runs.total == 2


def test_pr_outcomes_are_by_close_date_and_open_ones_are_counted_now() -> None:
    pr("o/a", 1, "merged", 11)
    pr("o/a", 2, "merged", 10)
    pr("o/a", 3, "closed", 10)
    pr("o/a", 4, "open", None)
    pr("o/a", 5, "merged", 1)  # outside the window
    out = factory_numbers(make_window("7d", TODAY, None)).pr_outcomes
    assert out.merged == [0, 0, 0, 0, 0, 1, 1]
    assert out.closed == [0, 0, 0, 0, 0, 1, 0]
    assert out.open == 1


def test_a_run_without_a_finish_counts_on_its_start_day() -> None:
    Run.objects.create(repo="o/a", run_id=1, job="j", kind="triage", status="in_progress", started_at=at(11))
    assert factory_numbers(make_window("7d", TODAY, None)).runs.by_kind["Triage"][6] == 1
