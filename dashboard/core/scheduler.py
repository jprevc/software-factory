"""The scheduler: claims queued Tasks one at a time, honours the Owner's pause and recovers work across restarts.

Every claim is one conditional UPDATE, so two schedulers racing for a Task get one winner. Nothing here
replays on a guess: after a restart a Task whose worker is gone resumes once when nothing about it is in
doubt, and waits for the Owner otherwise.
"""

from dataclasses import dataclass
from datetime import datetime

from django.db.models import Exists
from django.utils import timezone

from . import capacity_store, worker
from .models import SchedulerControl, Task

LIVE = [Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED]


def is_paused() -> bool:
    """True when the Owner has paused the scheduler."""
    return SchedulerControl.objects.filter(pk=1, paused=True).exists()


def pause(*, reason: str = "") -> None:
    """Stops new starts and resumes until `resume`. Work already running is left alone."""
    SchedulerControl.objects.update_or_create(pk=1, defaults={"paused": True, "reason": reason, "paused_at": timezone.now()})


def resume() -> None:
    """Lets Tasks start again."""
    SchedulerControl.objects.update_or_create(pk=1, defaults={"paused": False, "reason": "", "paused_at": None})


def claim_next(scheduler_id: str) -> Task | None:
    """Claims the best queued Task for `scheduler_id` and returns it, or None when paused, the one slot is taken or nothing is queued.

    The pause check, the slot check and the claim are a single UPDATE, so a pause or a rival
    scheduler arriving between a read and the write cannot be missed.
    """
    best = Task.objects.filter(status=Task.Status.QUEUED).order_by("-priority", "created_at", "id").first()
    if best is None:
        return None
    won = (
        Task.objects.filter(pk=best.pk, status=Task.Status.QUEUED)
        .exclude(Exists(Task.objects.filter(status=Task.Status.RUNNING)))
        .exclude(Exists(SchedulerControl.objects.filter(pk=1, paused=True)))
        .update(status=Task.Status.RUNNING, reason="Running.", claimed_by=scheduler_id, heartbeat_at=timezone.now())
    )
    return Task.objects.get(pk=best.pk) if won else None


def reprioritize(task_id: int, priority: int) -> bool:
    """Sets the priority of one queued Task and returns whether it was still queued. Nothing running is touched."""
    return bool(Task.objects.filter(pk=task_id, status__in=LIVE).update(priority=priority))


def cancel(task_id: int, *, reason: str = "Cancelled by the Owner.") -> bool:
    """Cancels one Task, stopping its own worker if it has one, and returns whether it was still open. Other Tasks keep running."""
    task = Task.objects.filter(pk=task_id).first()
    if task is None:
        return False
    open_states = [*LIVE, Task.Status.RUNNING]
    if not Task.objects.filter(pk=task_id, status__in=open_states).update(status=Task.Status.CANCELLED, reason=reason, recovery=Task.Recovery.NONE):
        return False
    if task.worker_ref:
        worker.stop(task.worker_ref)
    return True


def owner_resume(task_id: int) -> bool:
    """The Owner's decision to restart a Task held for them: it goes back to waiting to resume, once. Returns whether it was held."""
    return bool(Task.objects.filter(pk=task_id, status=Task.Status.RUNNING, recovery=Task.Recovery.OWNER_ACTION).update(
        recovery=Task.Recovery.WAITING_TO_RESUME, reason="The Owner chose to resume it once."
    ))


def heartbeat(task_id: int) -> None:
    """Records that the Task's worker is alive. It says nothing about progress."""
    Task.objects.filter(pk=task_id, status=Task.Status.RUNNING).update(heartbeat_at=timezone.now())


def record_progress(task_id: int, note: str) -> None:
    """Records something the worker confirmed it did, such as "pushed branch agent/7"; this also counts as a heartbeat."""
    now = timezone.now()
    Task.objects.filter(pk=task_id, status=Task.Status.RUNNING).update(progress_at=now, progress_note=note[:300], heartbeat_at=now)


def begin_remote_write(task_id: int) -> None:
    """Marks that the worker is about to write outside its workspace; a restart before `confirm_remote_write` will not replay it."""
    Task.objects.filter(pk=task_id, status=Task.Status.RUNNING).update(unconfirmed_write=True)


def confirm_remote_write(task_id: int, note: str) -> None:
    """Records that the remote write finished, so a restart may rely on it."""
    Task.objects.filter(pk=task_id, status=Task.Status.RUNNING).update(unconfirmed_write=False)
    record_progress(task_id, note)


def complete(task_id: int, *, note: str = "") -> None:
    """Marks a running Task done: the worker said it finished."""
    Task.objects.filter(pk=task_id, status=Task.Status.RUNNING).update(
        status=Task.Status.DONE, reason=note or "Done.", recovery=Task.Recovery.NONE
    )


def begin_recovery() -> int:
    """Marks every running Task Recovering, as a scheduler does first on start, and returns how many. Tasks already waiting for the Owner stay so."""
    return Task.objects.filter(status=Task.Status.RUNNING).exclude(recovery=Task.Recovery.OWNER_ACTION).update(recovery=Task.Recovery.RECOVERING)


def reconcile_workers() -> None:
    """Checks each running Task's worker and settles Tasks marked Recovering, or whose worker is gone, before anything starts.

    A surviving worker is kept as it is. A missing one is resumed once when it had no write in doubt;
    a second loss, an unconfirmed write or an unreadable ref leaves the Task for the Owner.
    """
    for task in Task.objects.filter(status=Task.Status.RUNNING).exclude(recovery=Task.Recovery.OWNER_ACTION):
        if task.recovery == Task.Recovery.WAITING_TO_RESUME:
            continue
        alive = worker.is_alive(task.worker_ref) if task.worker_ref else False
        if alive:
            Task.objects.filter(pk=task.pk, status=Task.Status.RUNNING).update(recovery=Task.Recovery.NONE, reason="Running.")
        elif alive is None:
            _hold_for_owner(task, "The worker's identity is unreadable, so whether it is still running is unknown.")
        elif task.unconfirmed_write:
            _hold_for_owner(task, "The worker was lost during a write that was never confirmed; replaying it could repeat it.")
        elif task.resumes >= 1:
            _hold_for_owner(task, "The worker was lost again after it had already been resumed once.")
        else:
            Task.objects.filter(pk=task.pk, status=Task.Status.RUNNING).update(
                recovery=Task.Recovery.WAITING_TO_RESUME, reason="The worker is gone and nothing is in doubt: resuming once."
            )


def _hold_for_owner(task: Task, why: str) -> None:
    """Leaves a running Task stopped and flagged for the Owner, still holding the slot so nothing else starts."""
    Task.objects.filter(pk=task.pk, status=Task.Status.RUNNING).update(recovery=Task.Recovery.OWNER_ACTION, reason=why)


def resume_waiting() -> int:
    """Restarts the worker of each Task waiting to resume, once, unless paused. Returns how many were restarted."""
    if is_paused():
        return 0
    started = 0
    for task in Task.objects.filter(status=Task.Status.RUNNING, recovery=Task.Recovery.WAITING_TO_RESUME):
        # The count moves before the worker starts: a crash in between costs the Owner a look, never a second replay.
        won = Task.objects.filter(pk=task.pk, recovery=Task.Recovery.WAITING_TO_RESUME).update(
            recovery=Task.Recovery.NONE, resumes=task.resumes + 1, reason="Resumed after a restart.", heartbeat_at=timezone.now()
        )
        if won and _launch(task):
            started += 1
    return started


def _launch(task: Task) -> bool:
    """Starts the Task's worker and stores its ref; if it will not start, the Task is left for the Owner."""
    try:
        ref = worker.start(task)
    except worker.WorkerError as e:
        _hold_for_owner(task, f"The worker would not start: {e}")
        return False
    Task.objects.filter(pk=task.pk).update(worker_ref=ref)
    return True


def tick(scheduler_id: str) -> Task | None:
    """One scheduler pass: settle workers, resume what is safe, then claim and start the next Task. Returns the Task it started, if any."""
    reconcile_workers()
    resume_waiting()
    blockers = capacity_store.dispatch_blockers(timezone.now())
    if blockers:
        # Stale, failed or missing capacity evidence never reads as spare capacity: nothing starts until a fresh reading arrives.
        Task.objects.filter(status=Task.Status.QUEUED).exclude(reason=blockers[0]).update(reason=blockers[0])
        return None
    task = claim_next(scheduler_id)
    if task is None:
        return None
    try:
        ref = worker.start(task)
    except worker.WorkerError as e:
        # Nothing ran: put the Task back rather than leave it holding the slot.
        Task.objects.filter(pk=task.pk).update(status=Task.Status.QUEUED, claimed_by="", reason=f"The worker would not start: {e}")
        return None
    Task.objects.filter(pk=task.pk).update(worker_ref=ref)
    return Task.objects.get(pk=task.pk)


@dataclass(frozen=True)
class TaskView:
    """What the Owner sees of a Task's run: a plain state, and the last evidence behind it."""

    state: str
    evidence: str


def describe(task: Task, *, now: datetime) -> TaskView:
    """Returns the Owner-facing state of a Task and the last confirmed evidence; the state is empty unless the Task is recovering or waiting on someone."""
    states = {
        Task.Recovery.RECOVERING: "Recovering",
        Task.Recovery.WAITING_TO_RESUME: "Waiting to resume",
        Task.Recovery.OWNER_ACTION: "Owner action required",
    }
    state = states.get(Task.Recovery(task.recovery), "")
    if task.status != Task.Status.RUNNING:
        return TaskView(state, "")
    progress = f"Last confirmed: {task.progress_note} ({_ago(task.progress_at, now)})" if task.progress_at else "No progress confirmed yet"
    beat = f"last heartbeat {_ago(task.heartbeat_at, now)}" if task.heartbeat_at else "no heartbeat"
    write = "; a remote write was begun and never confirmed" if task.unconfirmed_write else ""
    return TaskView(state, f"{progress}; {beat}{write}")


def _ago(when: datetime | None, now: datetime) -> str:
    """Returns how long before `now` the moment was, such as "3 min ago", or "never" for None."""
    if when is None:
        return "never"
    seconds = int((now - when).total_seconds())
    if seconds < 90:
        return f"{seconds} s ago"
    if seconds < 5400:
        return f"{round(seconds / 60)} min ago"
    return f"{round(seconds / 3600)} h ago"
