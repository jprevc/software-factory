"""Supporting work an interactive session delegates, and how its result finds its way back.

A session asks for bounded research or review as a child Task of the Task it works on. `policy.request_child_task` decides whether
that stays within the parent's permissions and run budget; the child always runs Automatic. While a running parent waits on a child
it yields its execution slot, so one slot is enough for both; it takes one back before it carries on. The child's result is stored on
the Task, never in a transcript, and is handed over exactly once: to the requesting session, or to the session that continues it
after it has closed. A child that failed, was cancelled or lost a dependency still delivers, with the reason.
"""

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from . import policy, sessions
from .config import current
from .models import AgentSession, Task

RESULT_LIMIT = 4000
OPEN = [Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED, Task.Status.RUNNING]


class Refused(Exception):
    """The delegation was denied; the message says why and the AuditEntry keeps the decision."""


@dataclass(frozen=True)
class Child:
    """Where one delegated Task stands, as its requester sees it."""

    id: int
    role: str
    status: str
    needs: tuple[int, ...]
    delivered: bool
    reason: str


def delegate(session: AgentSession, *, role: str, ask: str, needs: list[int] | None = None) -> Task:
    """Queues supporting work for `session` as a child of its Task and returns it; raises Refused when policy denies it.

    The child belongs to the session's Task, so it shares the repo and its disclosure rules, and holds no permission beyond the parent's.
    """
    parent = session.task
    if parent is None:
        raise Refused("the session works on no Task, so it has no authority to delegate")
    siblings = list(Task.objects.filter(parent=parent, pk__in=needs or []))
    if len(siblings) != len(set(needs or [])):
        raise Refused("a child may only wait on the parent's other children")
    decision, child = policy.request_child_task(
        policy.Actor(session.session_id, task_id=parent.pk), parent, role=role, requested_by=session.session_id, ask=ask.strip(), needs=siblings
    )
    if child is None:
        raise Refused(decision.reason)
    return child


def children(session: AgentSession) -> list[Child]:
    """Returns the Tasks the session delegated, oldest first, with their status and whether the result was delivered."""
    rows = Task.objects.filter(requested_by=session.session_id).prefetch_related("needs")
    return [Child(t.pk, t.role, t.status, tuple(sorted(n.pk for n in t.needs.all())), t.delivered_at is not None, t.reason) for t in rows]


def settled(task_id: int, outcome: str, text: str) -> None:
    """Records how a Task ended: its result, and what that means for work waiting on it. Does nothing to a Task nobody delegated.

    A dependent child whose dependency did not finish is cancelled with that reason, and reports it in turn.
    """
    task = Task.objects.filter(pk=task_id).first()
    if task is None or not task.requested_by:
        return
    shown = text.strip()[:RESULT_LIMIT]
    Task.objects.filter(pk=task_id, result="").update(result=f"{outcome}: {shown}" if outcome != "done" else shown or "done")
    if outcome == "done":
        return
    for waiting in Task.objects.filter(needs=task, status__in=OPEN):
        if Task.objects.filter(pk=waiting.pk, status__in=OPEN).update(status=Task.Status.CANCELLED, reason=f"Task {task_id} did not finish."):
            settled(waiting.pk, "cancelled", f"it waited on Task {task_id}, which did not finish")


def collect(session: AgentSession) -> list[Task]:
    """Hands the session the settled results it has not had yet: its own, and those of the sessions it continues. Each is delivered once.

    The delivery is one conditional UPDATE per Task, so two sessions asking together split nothing and repeat nothing.
    """
    holders = {session.session_id}
    link = session
    while link.continues and link.continues not in holders:  # a chain of continued sessions; the guard stops a loop
        before = AgentSession.objects.filter(session_id=link.continues).first()
        if before is None or not sessions.is_handoff(before.session_id, link.session_id, repo=link.repo, task=link.task):
            break  # only a closed session of the same repository and Task hands its results on
        holders.add(before.session_id)
        link = before
    delivered = []
    now = timezone.now()
    for task in Task.objects.filter(requested_by__in=holders, delivered_at__isnull=True).exclude(status__in=OPEN):
        if Task.objects.filter(pk=task.pk, delivered_at__isnull=True).update(delivered_at=now, delivered_to=session.session_id):
            task.refresh_from_db()
            delivered.append(task)
    return delivered


def yield_slot(parent_id: int) -> bool:
    """Gives a running Task's execution slot back while it waits for a child that is still open; returns whether it did."""
    waiting = Task.objects.filter(parent_id=parent_id, requested_by__gt="", status__in=OPEN).exists()
    return waiting and bool(Task.objects.filter(pk=parent_id, status=Task.Status.RUNNING).update(yielded=True))


def reclaim_slot(parent_id: int) -> bool:
    """Takes an execution slot back for a waiting Task when one is free; returns whether it holds one now.

    Like a dispatch, the write comes first and takes the lock; the count is made after it and undoes the write if it overbooks.
    """
    slots = current().execution_slots
    with transaction.atomic():
        if not Task.objects.filter(pk=parent_id, status=Task.Status.RUNNING, yielded=True).update(yielded=False):
            return Task.objects.filter(pk=parent_id, status=Task.Status.RUNNING, yielded=False).exists()
        if Task.objects.filter(status=Task.Status.RUNNING, yielded=False).count() > slots:
            transaction.set_rollback(True)
            return False
    return True
