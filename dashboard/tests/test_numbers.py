from datetime import UTC, date, datetime, timedelta

import pytest

from core.models import Deploy, Run, WorkItem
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
    assert nums.runs.by_kind["Audit, retro & sweep"][6] == 2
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
    only_a = factory_numbers(window, repos=["a"])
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


# -- lead time, cost, Rounds, Deploys

APPS = {"o/web": "web"}


def made(repo: str, number: int, *, merged_day: int | None = 10, created_day: int = 9, origin: tuple[str, int] | None = None) -> WorkItem:
    return WorkItem.objects.create(
        kind="agent_pr", repo=repo, number=number, state="merged" if merged_day else "open", created_at=at(created_day),
        closed_at=at(merged_day) if merged_day else None, origin_repo=origin[0] if origin else "", origin_number=origin[1] if origin else None,
    )


def test_lead_time_starts_at_the_origin_and_ends_at_the_deploy() -> None:
    WorkItem.objects.create(kind="issue", repo="o/web", number=5, created_at=at(8, 10))
    made("o/web", 6, origin=("o/web", 5))
    Deploy.objects.create(at=at(10, 14), app="web", sha="a", result="deployed")
    [lead] = factory_numbers(make_window("7d", TODAY, None), apps=APPS).lead_times
    assert (lead.start, lead.end, lead.ends_at, lead.name) == (at(8, 10), at(10, 14), "deployed", "web#6")
    assert lead.seconds == 52 * 3600


def test_a_pr_without_an_origin_starts_when_it_was_opened() -> None:
    made("o/web", 6)
    Deploy.objects.create(at=at(10, 14), app="web", sha="a", result="deployed")
    [lead] = factory_numbers(make_window("7d", TODAY, None), apps=APPS).lead_times
    assert lead.start == at(9)


def test_a_repo_without_autodeploy_ends_at_merged() -> None:
    made("o/plain", 1)
    [lead] = factory_numbers(make_window("7d", TODAY, None), apps=APPS).lead_times
    assert (lead.end, lead.ends_at) == (at(10), "merged")


def test_a_merged_pr_not_yet_deployed_has_no_lead_time() -> None:
    made("o/web", 6)
    assert factory_numbers(make_window("7d", TODAY, None), apps=APPS).lead_times == []


def test_cost_adds_up_by_kind_and_day() -> None:
    run("o/a", "implement", 11, n=1)
    Run.objects.filter(job="implement (1)").update(cost_usd=1.5)
    run("o/a", "implement", 11, n=2)
    Run.objects.filter(job="implement (2)").update(cost_usd=0.25)
    run("o/a", "triage", 11, n=3)  # no cost recorded
    cost = factory_numbers(make_window("7d", TODAY, None)).cost
    assert cost["Implement"][6] == 1.75 and cost["Triage"][6] == 0


def test_rounds_fall_in_buckets_and_the_last_is_five_or_more() -> None:
    for number, rounds in ((1, 0), (2, 2), (3, 3), (4, 5), (5, 9)):
        item = made("o/a", number, merged_day=None)
        for k in range(rounds):
            Run.objects.create(repo="o/a", run_id=number * 100 + k, job="s", kind="steward", work_item=item)
    out = factory_numbers(make_window("30d", TODAY, None)).rounds
    assert out.buckets == [1, 0, 1, 1, 0, 2]
    assert (out.prs, out.rounds, out.past_limit) == (5, 19, 3)
    assert out.per_pr == pytest.approx(3.8)


def test_deploys_are_split_into_deployed_and_the_rest_and_incidents_counted() -> None:
    Deploy.objects.create(at=at(11), app="web", sha="a", result="deployed")
    Deploy.objects.create(at=at(11), app="web", sha="b", result="failed")
    Deploy.objects.create(at=at(10), app="other", sha="c", result="skipped")
    WorkItem.objects.create(kind="incident", repo="o/board", number=1, created_at=at(11))
    window = make_window("7d", TODAY, None)
    out = factory_numbers(window, apps={"o/web": "web"}).deploys
    assert (out.deployed[6], out.failed[6], out.failed[5], out.incidents[6]) == (1, 1, 1, 1)
    only_web = factory_numbers(window, repos=["web"], apps={"o/web": "web"}).deploys
    assert (sum(only_web.deployed), sum(only_web.failed), sum(only_web.incidents)) == (1, 1, 1)


def test_latest_usage_is_the_newest_reading_whatever_the_runs_did() -> None:
    from core.models import UsageReading
    from core.numbers import latest_usage

    assert latest_usage() is None
    old = datetime(2026, 12, 5, 9, tzinfo=UTC)
    UsageReading.objects.create(taken_at=old, windows={"five_hour": {"utilization": 0.1}})
    UsageReading.objects.create(taken_at=old + timedelta(hours=1), windows={"five_hour": {"utilization": 0.9}})
    UsageReading.objects.create(taken_at=old - timedelta(hours=1), windows={"five_hour": {"utilization": 0.5}})
    run("o/a", "triage", 6, n=3)  # a newer Run changes nothing
    assert latest_usage() == {"windows": {"five_hour": {"utilization": 0.9}}, "taken_at": (old + timedelta(hours=1)).isoformat()}


def test_sweep_runs_count_in_runs_cost_and_the_reports_outcomes() -> None:
    from core.numbers import report_numbers

    Run.objects.filter(pk=run("o/listing-watch", "sweep", 10, result="pitched").pk).update(cost_usd=1.5)
    run("o/listing-watch", "security-sweep", 11, result="none")
    window = make_window("7d", TODAY, None)
    nums = factory_numbers(window)
    assert nums.runs.by_kind["Audit, retro & sweep"] == [0, 0, 0, 0, 0, 1, 1]
    assert sum(nums.cost["Audit, retro & sweep"]) == 1.5
    assert {o["kind"]: o["results"] for o in report_numbers(window)["outcomes"]} == {"sweep": {"pitched": 1}, "security-sweep": {"none": 1}}
