from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from core import dispatcher, policy, resources, scheduler, worker
from core.models import (
    CapacityAttempt,
    CapacityReservation,
    CapacitySample,
    DispatchDecision,
    DisplaySettings,
    Task,
)

pytestmark = pytest.mark.django_db


def make_task(number: int, **fields: object) -> Task:
    return Task.objects.create(repo="jprevc/app", number=number, request_id="issue", title=f"Issue {number}", **fields)


def give_capacity(provider: str, remaining: float, *, age: timedelta = timedelta(0), windows: tuple[str, ...] = ("five_hour", "seven_day")) -> None:
    taken = timezone.now() - age
    attempt = CapacityAttempt.objects.create(provider=provider, at=taken, ok=True, source="probe", probe=False)
    for window in windows:
        CapacitySample.objects.create(attempt=attempt, provider=provider, window=window, observed_at=taken, remaining=remaining, source="probe")


@pytest.fixture(autouse=True)
def started_workers(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    started: list[int] = []

    def start(task: Task) -> str:
        started.append(task.pk)
        return f"{task.pk}:1"

    monkeypatch.setattr(worker, "start", start)
    return started


def test_an_exact_fit_starts_and_reserves_the_attempt(started_workers: list[int]) -> None:
    give_capacity("claude", 0.20)  # 5 % attempt + 15 % reserve, nothing reserved yet
    task = make_task(1)
    assert scheduler.tick("s") is not None and started_workers == [task.pk]
    reservation = CapacityReservation.objects.get(task=task)
    assert reservation.profile == "claude-expert" and reservation.cost == pytest.approx(0.05)
    assert Task.objects.get(pk=task.pk).reason == "Running on claude-expert."


def test_capacity_is_not_double_booked_between_two_slots() -> None:
    DisplaySettings.objects.create(execution_slots=3)  # a free slot for the third, so only capacity can hold it back
    give_capacity("claude", 0.29)  # after two attempts reserved, 0.19 is left: short of 0.05 + 0.15
    first, second, third = make_task(1), make_task(2), make_task(3)
    assert scheduler.claim_next("s").pk == first.pk  # type: ignore[union-attr]
    assert scheduler.claim_next("s").pk == second.pk  # type: ignore[union-attr]
    assert scheduler.claim_next("s") is None
    waiting = Task.objects.get(pk=third.pk)
    assert waiting.status == Task.Status.QUEUED and "free after reservations" in waiting.reason
    assert CapacityReservation.objects.count() == 2


def test_two_schedulers_cannot_both_reserve_the_last_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    DisplaySettings.objects.create(execution_slots=2)
    give_capacity("claude", 0.24)
    make_task(1)
    second = make_task(2)
    original = dispatcher.evaluate

    def rival_reserves_after_the_first_look(task: Task, *args: object, **kwargs: object) -> object:
        decision = original(task, *args, **kwargs)  # type: ignore[arg-type]
        if task.pk == second.pk and not CapacityReservation.objects.filter(task=second).exists():
            CapacityReservation.objects.create(task=make_task(9, status=Task.Status.RUNNING), profile="claude-expert", provider="claude", cost=0.05)
        return decision

    scheduler.claim_next("a")
    monkeypatch.setattr(dispatcher, "evaluate", rival_reserves_after_the_first_look)
    assert scheduler.claim_next("b") is None  # the judgement under the write lock saw the rival's reservation
    assert Task.objects.get(pk=second.pk).status == Task.Status.QUEUED
    assert not CapacityReservation.objects.filter(task=second).exists()


def test_finishing_or_cancelling_gives_the_capacity_back() -> None:
    give_capacity("claude", 0.9)
    make_task(1)
    task = scheduler.tick("s")
    assert task is not None and CapacityReservation.objects.count() == 1
    scheduler.complete(task.pk)
    assert CapacityReservation.objects.count() == 0
    second = scheduler.tick("s")
    assert second is None  # nothing queued
    other = make_task(2)
    started = scheduler.tick("s")
    assert started is not None and started.pk == other.pk
    scheduler.cancel(other.pk)
    assert CapacityReservation.objects.count() == 0


def test_a_worker_that_will_not_start_gives_its_reservation_back(monkeypatch: pytest.MonkeyPatch) -> None:
    give_capacity("claude", 0.9)
    make_task(1)

    def refuse(task: Task) -> str:
        raise worker.WorkerError("no command")

    monkeypatch.setattr(worker, "start", refuse)
    assert scheduler.tick("s") is None
    assert CapacityReservation.objects.count() == 0


def test_stale_capacity_queues_with_evidence_and_an_unchanged_decision_is_refreshed_not_repeated() -> None:
    give_capacity("claude", 0.9, age=timedelta(hours=1))
    task = make_task(1)
    scheduler.tick("s")
    scheduler.tick("s")
    decision = DispatchDecision.objects.get(task=task)
    assert decision.outcome == "queued" and "reading is stale" in decision.primary
    assert any("never counted as spare capacity" in line or "stale" in line for line in decision.evidence)
    assert decision.next_check_at is not None and decision.mode == "automatic"


def test_primary_and_secondary_blockers_elapsed_wait_and_next_check_show_on_the_tasks_page(monkeypatch: pytest.MonkeyPatch) -> None:
    give_capacity("claude", 0.9)
    monkeypatch.setattr(resources, "read", lambda: resources.Headroom(0.05, 0.9, None))
    make_task(1, status=Task.Status.RUNNING)
    waiting = make_task(2)
    Task.objects.filter(pk=waiting.pk).update(created_at=timezone.now() - timedelta(minutes=45))
    assert scheduler.claim_next("s") is None
    decision = DispatchDecision.objects.get(task=waiting)
    assert decision.primary.startswith("every execution slot is taken")
    assert [text.split(" ")[0] for text in decision.secondary] == ["cpu", "disk"]
    assert decision.waited_seconds >= 45 * 60
    html = Client().get("/tasks", HTTP_HOST="bosgame:8600").content.decode()
    assert "Primary blocker: every execution slot is taken" in html and "Also: cpu is 5 % free" in html
    assert "Waiting 45 min" in html and "next check" in html and "Evidence at decision time" in html


def test_decision_time_evidence_is_kept_when_the_live_reading_changes() -> None:
    give_capacity("claude", 0.9, age=timedelta(hours=1))
    task = make_task(1)
    scheduler.tick("s")
    give_capacity("claude", 0.9)
    started = scheduler.tick("s")
    assert started is not None
    queued, dispatched = DispatchDecision.objects.filter(task=task).order_by("id")
    assert queued.outcome == "queued" and "stale" in " ".join(queued.evidence)
    assert dispatched.outcome == "dispatch" and dispatched.profile == "claude-expert"


def test_the_owner_override_beats_every_lane_and_aging_promotes_routine_work() -> None:
    give_capacity("claude", 0.9)
    urgent = make_task(1, lane="urgent")
    routine = make_task(2, lane="routine")
    overridden = make_task(3, lane="routine", owner_override=True)
    cfg = DisplaySettings()
    now = timezone.now()
    assert [t.pk for t in dispatcher.ordered_queue(now, cfg)] == [overridden.pk, urgent.pk, routine.pk]
    old_routine = make_task(4, lane="routine")
    Task.objects.filter(pk=old_routine.pk).update(created_at=now - timedelta(hours=7))
    feedback = make_task(5, lane="feedback")
    order = [t.pk for t in dispatcher.ordered_queue(now, cfg)]
    assert order.index(feedback.pk) < order.index(old_routine.pk) < order.index(routine.pk)
    later = [t.pk for t in dispatcher.ordered_queue(now + timedelta(hours=7), cfg)]
    assert later.index(old_routine.pk) < later.index(routine.pk)  # both aged, the older wait goes first


def test_a_task_held_back_by_its_own_capacity_does_not_hold_back_the_rest() -> None:
    give_capacity("claude", 0.9)
    held = make_task(1, lane="urgent")
    other = make_task(2)
    policy.change_overrides(policy.Actor(policy.OWNER), policy.TASK_SCOPE, str(held.pk), {"mode": "fixed", "profile": "codex-expert"})
    started = scheduler.claim_next("s")
    assert started is not None and started.pk == other.pk  # urgent was waiting for Codex readings that are missing
    assert "codex" in Task.objects.get(pk=held.pk).reason


def test_only_the_owner_can_lower_a_minimum_and_then_automatic_may_use_the_lower_tier() -> None:
    task = make_task(1)
    agent = policy.Actor("agent", task.pk)
    assert not policy.change_overrides(agent, policy.TASK_SCOPE, str(task.pk), {"minimum_tier": "standard"}).granted
    assert policy.resolve(task).minimum_tier == "advanced"
    assert policy.change_overrides(policy.Actor(policy.OWNER), policy.TASK_SCOPE, str(task.pk), {"minimum_tier": "standard"}).granted
    assert policy.resolve(task).minimum_tier == "standard"


def test_each_resource_blocks_a_start(monkeypatch: pytest.MonkeyPatch) -> None:
    give_capacity("claude", 0.9)
    task = make_task(1)
    for headroom, word in ((resources.Headroom(0.1, 0.9, 0.9), "cpu"), (resources.Headroom(0.9, 0.1, 0.9), "memory"), (resources.Headroom(0.9, 0.9, 0.05), "disk")):
        monkeypatch.setattr(resources, "read", lambda headroom=headroom: headroom)
        assert scheduler.tick("s") is None
        assert Task.objects.get(pk=task.pk).reason.startswith(word)
    monkeypatch.setattr(resources, "read", lambda: resources.Headroom(0.9, 0.9, 0.9))
    assert scheduler.tick("s") is not None


def test_the_real_host_reading_is_a_share_between_zero_and_one_or_none() -> None:
    for value in (resources.read_cpu_free(), resources.read_memory_free(), resources.read_disk_free()):
        assert value is None or 0.0 <= value <= 1.0


def test_set_lane_and_override_act_on_waiting_tasks_only() -> None:
    waiting, running = make_task(1), make_task(2, status=Task.Status.RUNNING)
    assert scheduler.set_lane(waiting.pk, "urgent") and Task.objects.get(pk=waiting.pk).lane == "urgent"
    assert not scheduler.set_lane(running.pk, "urgent")
    with pytest.raises(ValueError, match="lane must be one of"):
        scheduler.set_lane(waiting.pk, "soon")
    assert scheduler.set_override(waiting.pk) and Task.objects.get(pk=waiting.pk).owner_override
    assert scheduler.set_override(waiting.pk, on=False) and not Task.objects.get(pk=waiting.pk).owner_override
