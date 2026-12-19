from datetime import datetime, timedelta

import pytest
from django.test import Client
from django.utils import timezone

from core import evaluation
from core.evaluation import (
    THIN_SAMPLE,
    Proportion,
    compare,
    contrast,
    load_records,
    wilson,
)
from core.models import (
    DispatchDecision,
    Experiment,
    ExperimentAssignment,
    Task,
    TaskOutcome,
)

pytestmark = pytest.mark.django_db

HOST = "bosgame:8600"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.get_current_timezone())
DAY = timedelta(days=1)


def make_assignment(number: int, *, group: str = "a", drawn: datetime = NOW - 60 * DAY, experiment: Experiment | None = None, **assignment_fields: object) -> Task:
    """Creates a Task drawn into `group` and returns it."""
    experiment = experiment or Experiment.objects.get_or_create(name="e", defaults={"groups": []})[0]
    task = Task.objects.create(repo="jprevc/app", number=number, request_id="issue")
    profile = {"a": "claude-expert", "b": "codex-expert"}.get(group, "claude-expert")
    made = ExperimentAssignment.objects.create(task=task, experiment=experiment, role="implementation", repo=task.repo, difficulty="easy", group=group, profile=profile, **assignment_fields)
    ExperimentAssignment.objects.filter(pk=made.pk).update(drawn_at=drawn)
    return task


def record_outcome(task: Task, **fields: object) -> TaskOutcome:
    """Stores what was captured about `task`."""
    return TaskOutcome.objects.create(task=task, **fields)


def only_group(by: str = "group") -> evaluation.GroupSummary:
    """Returns the single group's summary from the stored records."""
    return compare(load_records(), by=by, now=NOW).groups[0]


def test_a_sparse_sample_gets_no_difference_and_says_why() -> None:
    small = wilson(3, THIN_SAMPLE - 1)
    big = wilson(50, 100)
    result = contrast("accepted", ("a", small), ("b", big))
    assert result.difference is None
    assert result.verdict == "too few tasks to compare"


def test_an_empty_group_has_an_unknown_rate_not_zero() -> None:
    nothing = wilson(0, 0)
    assert nothing.rate is None
    assert (nothing.low, nothing.high) == (0.0, 1.0)


def test_a_large_clear_difference_is_practical_and_a_tiny_one_is_not() -> None:
    assert contrast("accepted", ("a", wilson(90, 100)), ("b", wilson(50, 100))).verdict == "practical difference"
    assert contrast("accepted", ("a", wilson(5000, 10000)), ("b", wilson(5300, 10000))).verdict == "real but too small to matter"
    assert contrast("accepted", ("a", wilson(5000, 10000)), ("b", wilson(5010, 10000))).verdict == "equivalent within the practical range"
    assert contrast("accepted", ("a", wilson(6, 12)), ("b", wilson(8, 12))).verdict == "uncertain"


def test_support_retries_and_corrections_count_into_one_assignment() -> None:
    root = make_assignment(1)
    support = Task.objects.create(repo=root.repo, number=1, request_id="comment:1", parent=root)
    retry = Task.objects.create(repo=root.repo, number=1, request_id="comment:2", parent=support)
    record_outcome(root, efforts=[{"kind": "intended", "count": 1}], accepted_at=NOW - 40 * DAY)
    record_outcome(support, efforts=[{"kind": "operational", "count": 2, "minutes": 3}])
    record_outcome(retry, efforts=[{"kind": "corrective", "count": 1}], escalated=True)
    summary = only_group()
    assert summary.tasks == 1
    assert dict(summary.effort.counts) == {"intended": 1, "corrective": 1, "operational": 2}
    assert summary.review.escalated == 1


def test_effort_kinds_stay_apart_waits_are_excluded_and_minutes_are_optional() -> None:
    task = make_assignment(1)
    record_outcome(task, efforts=[{"kind": "intended", "count": 1, "minutes": 10}, {"kind": "corrective", "count": 1}, {"kind": "wait", "count": 4, "minutes": 600}])
    effort = only_group().effort
    assert dict(effort.counts) == {"intended": 1, "corrective": 1, "operational": 0}
    assert effort.minutes == {"intended": 10.0, "corrective": None, "operational": None}
    assert effort.without_estimate == 1


def test_quality_separates_before_acceptance_thirty_days_and_later() -> None:
    accepted = NOW - 50 * DAY
    task = make_assignment(1)
    record_outcome(
        task,
        accepted_at=accepted,
        events=[
            {"kind": "check_failed", "at": (accepted - 2 * DAY).isoformat()},
            {"kind": "defect", "at": (accepted - DAY).isoformat()},
            {"kind": "reversion", "at": (accepted + 5 * DAY).isoformat()},
            {"kind": "incident", "at": (accepted + 40 * DAY).isoformat()},
        ],
    )
    quality = only_group().quality
    assert (quality.checks_failed, quality.defects_before_acceptance) == (1, 1)
    assert (quality.adverse_within_30_days.successes, quality.adverse_within_30_days.total) == (1, 1)
    assert quality.adverse_later == 1
    assert quality.follow_up_incomplete == 0


def test_incomplete_follow_up_is_flagged_and_left_out_of_the_thirty_day_rate() -> None:
    task = make_assignment(1)
    record_outcome(task, accepted_at=NOW - 5 * DAY)
    quality = only_group().quality
    assert quality.follow_up_incomplete == 1
    assert quality.adverse_within_30_days.total == 0
    assert quality.adverse_within_30_days.rate is None
    assert quality.accepted.successes == 1


def test_ambiguous_attribution_is_flagged_not_charged_and_new_requirements_are_excluded() -> None:
    accepted = NOW - 50 * DAY
    task = make_assignment(1)
    record_outcome(
        task,
        accepted_at=accepted,
        events=[
            {"kind": "defect", "at": (accepted + DAY).isoformat(), "attribution": "ambiguous"},
            {"kind": "defect", "at": (accepted + 2 * DAY).isoformat(), "new_requirement": True},
        ],
    )
    quality = only_group().quality
    assert quality.adverse_within_30_days.successes == 0
    assert quality.ambiguous_only_within_30_days == 1
    assert (quality.ambiguous_events, quality.excluded_new_requirements) == (1, 1)


def test_review_evidence_keeps_disposition_validation_and_judgment_apart() -> None:
    first, second, third = make_assignment(1), make_assignment(2), make_assignment(3)
    record_outcome(first, review_state="clean")
    record_outcome(
        second,
        review_state="shared",
        findings=[
            {"review": "shared", "disposition": "accepted", "validation": "confirmed", "judgment": "agree"},
            {"review": "own", "disposition": "rejected", "validation": "unvalidated"},
        ],
    )
    review = only_group().review
    assert dict(review.states) == {"clean": 1, "findings": 0, "shared": 1, "missing": 1}  # the third has no outcome: a missing review
    assert review.dispositions == {"accepted": 1, "rejected": 1}
    assert review.validations == {"confirmed": 1, "unvalidated": 1}
    assert review.judgments == {"agree": 1, "none": 1}
    assert review.shared_findings == 1
    assert third.pk


def test_elapsed_time_counts_overlaps_once_and_never_invents_a_missing_record() -> None:
    start = NOW - 10 * DAY
    first, second = make_assignment(1), make_assignment(2)
    make_assignment(3)
    record_outcome(first, spans=[{"start": start.isoformat(), "end": (start + timedelta(hours=4)).isoformat()}])
    record_outcome(second, spans=[{"start": (start + timedelta(hours=2)).isoformat(), "end": (start + timedelta(hours=6)).isoformat()}])
    elapsed = only_group().elapsed
    assert elapsed.hours == 6
    assert (elapsed.typical, elapsed.shortest, elapsed.longest) == (4, 4, 4)
    assert elapsed.tasks_without_spans == 1


def test_consumption_keeps_reported_and_estimated_apart_and_unknown_is_not_zero() -> None:
    first, second = make_assignment(1), make_assignment(2)
    make_assignment(3)
    record_outcome(first, consumption=[{"tokens": 1000}, {"tokens": 500, "account_wide": True}])
    record_outcome(second, consumption=[{"quota": 2.5}])
    used = only_group().consumption
    assert used.reported_tokens == 1000
    assert used.estimated_quota == 2.5
    assert (used.tasks_reporting_tokens, used.tasks_without_tokens) == (1, 2)
    assert used.account_wide_entries == 1


def test_no_consumption_at_all_is_unknown() -> None:
    make_assignment(1)
    used = only_group().consumption
    assert used.reported_tokens is None and used.estimated_quota is None


def test_an_override_keeps_the_original_group_and_a_mixed_run_is_counted() -> None:
    task = make_assignment(1, group="b", actual_profile="claude-expert", override_profile="claude-expert", override_reason="capacity")
    DispatchDecision.objects.create(task=task, at=NOW, outcome="dispatch", mode="automatic")
    (record,) = load_records()
    assert record.group == "b"
    assert record.overridden and record.mixed
    assert record.mode == "automatic"
    assert compare([record], by="group", now=NOW).groups[0].review.overridden == 1


def test_only_the_original_groups_of_one_configuration_are_causal() -> None:
    for number in range(2):
        make_assignment(number + 1, group="a")
        make_assignment(number + 10, group="b", actual_profile="codex-expert")
    records = load_records()
    assert compare(records, by="group", now=NOW).causal
    descriptive = compare(records, by="actual_profile", now=NOW)
    assert not descriptive.causal
    assert any("not randomized" in caveat for caveat in descriptive.caveats)


def test_a_second_configuration_version_makes_it_descriptive() -> None:
    make_assignment(1, group="a")
    make_assignment(2, group="b", config_version=2)
    assert not compare(load_records(), by="group", now=NOW).causal


def test_only_the_period_every_group_shares_is_compared() -> None:
    make_assignment(1, group="a", drawn=NOW - 90 * DAY)
    make_assignment(2, group="a", drawn=NOW - 30 * DAY)
    make_assignment(3, group="b", drawn=NOW - 40 * DAY)
    make_assignment(4, group="b", drawn=NOW - 20 * DAY)
    comparison = compare(load_records(), by="group", now=NOW)
    assert comparison.period == (NOW - 40 * DAY, NOW - 30 * DAY)
    assert comparison.outside_period == 2
    assert [g.tasks for g in comparison.groups] == [1, 1]


def test_groups_that_never_overlap_in_time_have_no_comparable_tasks() -> None:
    make_assignment(1, group="a", drawn=NOW - 90 * DAY)
    make_assignment(2, group="b", drawn=NOW - 10 * DAY)
    comparison = compare(load_records(), by="group", now=NOW)
    assert comparison.period is None
    assert [g.tasks for g in comparison.groups] == [0, 0]
    assert not comparison.contrasts or all(c.difference is None for c in comparison.contrasts)


def test_a_comparison_of_two_groups_reports_sample_sizes_and_a_contrast() -> None:
    for number in range(THIN_SAMPLE):
        accepted = make_assignment(number + 1, group="a")
        record_outcome(accepted, accepted_at=NOW - 50 * DAY)
        make_assignment(number + 100, group="b")
    comparison = compare(load_records(), by="group", now=NOW)
    accepted_contrast = next(c for c in comparison.contrasts if c.metric == "accepted")
    assert accepted_contrast.verdict == "practical difference"
    assert [g.tasks for g in comparison.groups] == [THIN_SAMPLE, THIN_SAMPLE]
    assert not comparison.groups[0].thin


def test_proportion_rate_is_none_without_a_total() -> None:
    assert Proportion(0, 0, 0.0, 1.0).rate is None


def test_the_page_renders_with_data_and_with_none() -> None:
    assert Client().get("/evaluation", HTTP_HOST=HOST).status_code == 200
    make_assignment(1, group="a")
    make_assignment(2, group="b")
    page = Client().get("/evaluation?by=actual_profile", HTTP_HOST=HOST)
    assert page.status_code == 200
    assert b"Descriptive only" in page.content
    assert Client().get("/evaluation?by=nonsense", HTTP_HOST=HOST).status_code == 200
