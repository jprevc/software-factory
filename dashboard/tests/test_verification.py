from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from core import inbox, verification
from core.models import Deploy, InboxEntry, Task, Verification

pytestmark = pytest.mark.django_db
T0 = timezone.now() - timedelta(days=3)
SHA = "abcdef1234567"


def task() -> Task:
    return Task.objects.get_or_create(repo="jprevc/app", number=7, request_id="issue")[0]


def expect(**kw: object) -> Verification:
    args: dict[str, object] = {"app": "app", "merge_sha": SHA, "metric": "listings", "expected": "More listings per run", "direction": "up",
                               "window_hours": 24, "baseline": 100.0, "regression_signals": {"errors": 2.0}}
    return verification.expect(task(), **{**args, **kw})  # type: ignore[arg-type]


def deploy(sha: str, at: datetime, result: str = "deployed") -> None:
    Deploy.objects.create(at=at, app="app", sha=sha, result=result)


def measures(v: Verification, values: list[float]) -> None:
    verification.record(v, samples=[(T0 + timedelta(hours=i + 1), x) for i, x in enumerate(values)])


def test_the_window_starts_on_the_deploy_not_on_the_expectation() -> None:
    v = expect()
    deploy(SHA[:7], T0, result="failed")  # a failed deploy is not a deployment
    assert verification.sync(now=T0) == 0 and v.status == "awaiting_deploy"
    measures(v, [150.0] * 6)
    v.refresh_from_db()
    assert v.samples == []  # nothing counts before the revision is live
    deploy(SHA[:7], T0 + timedelta(minutes=5))
    assert verification.sync(now=T0) == 1
    v.refresh_from_db()
    assert (v.status, v.deployed_at) == ("observing", T0 + timedelta(minutes=5))
    assert verification.conclude(v, now=T0 + timedelta(hours=1)) == "observing"  # the window is still open


def test_an_improvement_is_recorded_with_its_aggregates_and_needs_no_follow_up() -> None:
    v = expect()
    deploy(SHA[:7], T0)
    verification.sync(now=T0)
    v.refresh_from_db()
    measures(v, [130.0, 140.0, 150.0, 130.0, 150.0])
    assert verification.conclude(v, now=T0 + timedelta(hours=25)) == "improvement"
    assert v.evidence["samples"] == 5 and v.evidence["attribution"] == "sole"
    assert verification.follow_up(v) == "none"


def test_sparse_data_is_inconclusive_and_hands_the_owner_one_follow_up() -> None:
    v = expect()
    deploy(SHA[:7], T0)
    verification.sync(now=T0)
    v.refresh_from_db()
    measures(v, [500.0, 500.0])
    assert verification.conclude(v, now=T0 + timedelta(hours=25)) == "inconclusive"
    assert v.evidence["reason"] == "Too few measurements in the window."
    assert verification.follow_up(v) == "owner"
    Verification.objects.filter(pk=v.pk).update(followup="owner")
    verification.run(now=T0 + timedelta(days=2))  # a repeat pass starts nothing again
    assert Verification.objects.get(pk=v.pk).followup == "owner"
    inbox.refresh(now=T0 + timedelta(hours=26))
    entries = list(InboxEntry.objects.filter(key=f"verification:{v.pk}"))
    assert len(entries) == 1 and "500" not in entries[0].summary


def test_an_overlapping_deploy_blocks_attribution_of_an_improvement() -> None:
    v = expect()
    deploy(SHA[:7], T0)
    deploy("1234567", T0 + timedelta(hours=3))
    verification.sync(now=T0 + timedelta(hours=4))
    v.refresh_from_db()
    assert v.overlaps == ["1234567"]
    measures(v, [150.0] * 6)
    assert verification.conclude(v, now=T0 + timedelta(hours=25)) == "inconclusive"
    assert v.evidence["attribution"] == "shared"


def test_a_regression_signal_wins_over_a_better_metric() -> None:
    v = expect()
    deploy(SHA[:7], T0)
    verification.sync(now=T0)
    v.refresh_from_db()
    measures(v, [150.0] * 6)
    verification.record(v, signals={"errors": 9.0, "unknown": 99.0})
    assert verification.conclude(v, now=T0 + timedelta(hours=25)) == "regression"
    assert v.evidence["signals_over"] == ["errors"] and "unknown" not in v.breaches
    assert verification.follow_up(v) == "owner"


def test_a_worse_outcome_is_a_regression_and_no_baseline_is_inconclusive() -> None:
    worse = expect(metric="a")
    deploy(SHA[:7], T0)
    verification.sync(now=T0)
    worse.refresh_from_db()
    measures(worse, [70.0] * 6)
    assert verification.conclude(worse, now=T0 + timedelta(hours=25)) == "regression"
    blind = expect(metric="b", baseline=None)
    verification.sync(now=T0)
    blind.refresh_from_db()
    measures(blind, [70.0] * 6)
    assert verification.conclude(blind, now=T0 + timedelta(hours=25)) == "inconclusive"
    assert blind.evidence["reason"] == "No baseline to compare with."


def test_an_expectation_is_complete_redacted_and_not_duplicated() -> None:
    with pytest.raises(verification.Invalid):
        expect(direction="sideways")
    with pytest.raises(verification.Invalid):
        expect(window_hours=0)
    t = task()
    kw: dict[str, object] = {"app": "app", "merge_sha": SHA, "metric": "m", "direction": "up", "window_hours": 2}
    first = verification.expect(t, expected="see https://internal.example/x", **kw)  # type: ignore[arg-type]
    again = verification.expect(t, expected="other", **kw)  # type: ignore[arg-type]
    assert first.pk == again.pk and "internal.example" not in first.expected
