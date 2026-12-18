"""Dispatch against the database: pick the next queued Task, reserve provider capacity and claim the execution slot as one decision.

The pure judgement is in `dispatch`. Here the readings, reservations and running Tasks are read, the decision is recorded as it
stood, and the claim happens inside one transaction that first takes the database's write lock and then judges again. A rival
scheduler or a reservation made in between therefore cannot double-book capacity or the slot.
"""

from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Exists, Sum
from django.utils import timezone

from . import capacity_store, dispatch, experiments, policy, resources
from .capacity import Provider
from .config import current
from .dispatch import Decision, Outcome
from .models import (
    CapacityReservation,
    DispatchDecision,
    DisplaySettings,
    SchedulerControl,
    Task,
)


class _Recheck(Exception):
    """The judgement made under the write lock disagreed with the earlier one, so the reservation is rolled back."""

    def __init__(self, decision: Decision | None) -> None:
        super().__init__()
        self.decision = decision


def _reserved_by_provider(*, excluding: Task) -> dict[Provider, float]:
    """Returns what outstanding reservations hold in each window, per provider, leaving out `excluding`'s own."""
    held = CapacityReservation.objects.exclude(task=excluding).values("provider").annotate(total=Sum("cost"))
    return {Provider(row["provider"]): row["total"] for row in held}


def evaluate(task: Task, headroom: resources.Headroom, cfg: DisplaySettings, now: datetime) -> Decision:
    """Returns the decision for the queued Task on the readings, reservations and running work as they are now."""
    settings = policy.resolve(task)
    mode, profile = settings.mode, settings.profile
    if mode == "experiment":
        # An experiment Task waits for exactly the profile it was drawn (or the Owner overrode it to): Fixed in effect, never redrawn.
        assignment, waiting = experiments.assignment_for(task)
        if assignment is None:
            blocker = dispatch.Blocker(dispatch.BlockerKind.POLICY, waiting)
            return Decision(Outcome.QUEUED, None, [blocker], [waiting], now + dispatch.CHECK_EVERY)
        mode, profile = "fixed", experiments.profile_to_run(assignment)
    request = dispatch.Request(
        mode=mode,
        profile=profile,
        preferred_tier=settings.tier,
        minimum_tier=settings.minimum_tier,
        public=task.repo not in capacity_store.private_repos(),
        cost=cfg.attempt_cost_pct / 100,
    )
    statuses = {provider: capacity_store.window_statuses(provider, now) for provider in Provider}
    reserve = dispatch.Reserve(cfg.dispatch_reserve_pct / 100, _reserved_by_provider(excluding=task))
    state = dispatch.LocalState(
        Task.objects.filter(status=Task.Status.RUNNING, yielded=False).count(), cfg.execution_slots, headroom.cpu_free, headroom.memory_free, headroom.disk_free
    )
    limits = dispatch.LocalLimits(cfg.min_cpu_free_pct / 100, cfg.min_memory_free_pct / 100, cfg.min_disk_free_pct / 100)
    return dispatch.decide(request, statuses, reserve, dispatch.judge_local(state, limits, now=now), now=now)


def ordered_queue(now: datetime, cfg: DisplaySettings) -> list[Task]:
    """Returns the queued Tasks in the order they are considered: Owner override, aged lane, priority, then oldest."""
    aging = timedelta(hours=cfg.aging_hours)
    return sorted(
        Task.objects.filter(status=Task.Status.QUEUED).exclude(needs__in=Task.objects.exclude(status=Task.Status.DONE)),
        key=lambda task: dispatch.queue_key(task.lane, owner_override=task.owner_override, priority=task.priority, created_at=task.created_at, task_id=task.pk, now=now, aging=aging),
    )


def record(task: Task, decision: Decision, now: datetime) -> None:
    """Keeps the decision with its evidence: a repeat of the same blockers refreshes the row, anything new adds one."""
    primary = decision.primary.text if decision.primary else ""
    secondary = [blocker.text for blocker in decision.secondary]
    profile = decision.profile.name if decision.profile else ""
    waited = max(0, int((now - task.created_at).total_seconds()))
    settings = policy.resolve(task)
    latest = task.decisions.first()
    fields = {"at": now, "evidence": decision.evidence, "next_check_at": decision.next_check_at, "waited_seconds": waited}
    if latest and (latest.outcome, latest.primary, latest.secondary, latest.profile) == (decision.outcome.value, primary, secondary, profile) and decision.outcome is not Outcome.DISPATCH:
        DispatchDecision.objects.filter(pk=latest.pk).update(**fields)
        return
    DispatchDecision.objects.create(task=task, outcome=decision.outcome.value, mode=settings.mode, profile=profile, primary=primary, secondary=secondary, **fields)


def _claim(task: Task, decision: Decision, headroom: resources.Headroom, cfg: DisplaySettings, scheduler_id: str, now: datetime) -> Decision | None:
    """Reserves the capacity, judges again under the write lock and claims the slot; returns the decision made under the lock, or None when the claim was lost."""
    assert decision.profile is not None
    try:
        with transaction.atomic():
            # The reservation is the first write, so it takes the database's write lock: the judgement below sees every other scheduler's reservations and claims.
            CapacityReservation.objects.update_or_create(
                task=task, defaults={"profile": decision.profile.name, "provider": decision.profile.provider.value, "cost": decision.window_cost}
            )
            locked = evaluate(task, headroom, cfg, now)
            if locked.outcome is not Outcome.DISPATCH:
                raise _Recheck(locked)
            won = (
                Task.objects.filter(pk=task.pk, status=Task.Status.QUEUED)
                .exclude(Exists(SchedulerControl.objects.filter(pk=1, paused=True)))
                .update(status=Task.Status.RUNNING, reason=f"Running on {decision.profile.name}.", claimed_by=scheduler_id, heartbeat_at=now)
            )
            if not won:
                raise _Recheck(None)
    except _Recheck as lost:
        return lost.decision
    return locked


def dispatch_next(scheduler_id: str) -> Task | None:
    """Starts the best queued Task that can start now and returns it, or None when paused or nothing can.

    Every queued Task is judged in order and its decision recorded. A Task held back by its own profile or capacity does not hold the
    rest back; the slot and the machine's headroom are shared, so they block everyone.
    """
    if SchedulerControl.objects.filter(pk=1, paused=True).exists():
        return None
    now = timezone.now()
    cfg = current()
    headroom = resources.read()
    for task in ordered_queue(now, cfg):
        decision = evaluate(task, headroom, cfg, now)
        if decision.outcome is Outcome.DISPATCH:
            locked = _claim(task, decision, headroom, cfg, scheduler_id, now)
            if locked is None:
                return None  # a rival took the Task or the pause arrived first
            decision = locked
            if decision.outcome is Outcome.DISPATCH:
                if decision.profile:
                    experiments.note_started(task, decision.profile.name)
                record(task, decision, now)
                return Task.objects.get(pk=task.pk)
        record(task, decision, now)
        reason = decision.primary.text if decision.primary else ""
        Task.objects.filter(pk=task.pk, status=Task.Status.QUEUED).exclude(reason=reason).update(reason=reason[:300])
    return None


def release(task_id: int) -> None:
    """Gives back the capacity a Task reserved, when it ends or never started."""
    CapacityReservation.objects.filter(task_id=task_id).delete()
