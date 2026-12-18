"""Triage results and answers, the same whether they come from GitHub or from the dashboard.

Triage ends in one of five outcomes. A question (needs-info or human-decision) keeps the Task blocked until the Owner answers; an
answer resumes that Task once, however often it is delivered, and the history keeps every question and answer. Only the Owner (or a
trusted automation login) can change state: anyone else's words are ignored and audited, never acted on.
"""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.utils import timezone

from .models import AuditEntry, Task, Triage

OUTCOMES = ("ready", "needs-info", "human-decision", "parked", "blocked")
QUESTIONS = ("needs-info", "human-decision")
HOSTED_LABEL = "agent-working"  # the hosted workflow holds the issue while it triages or implements it
HOLD_REASON = "Waiting for the Owner's answer."
LIVE = [Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED]
MAX_EVIDENCE = 20
MAX_LINE = 500


@dataclass(frozen=True)
class Verdict:
    """A triage conclusion as an agent proposes it."""

    outcome: str
    brief: str = ""
    evidence: tuple[str, ...] = ()
    question: str = ""
    reason: str = ""


def verified(repo: str, author: str, *, trusted: Iterable[str] = ()) -> bool:
    """True when `author` is the repo's Owner or a trusted automation login."""
    return author == repo.split("/")[0] or author in set(trusted)


def _audit(action: str, actor: str, granted: bool, reason: str, task_id: int | None, detail: dict[str, Any]) -> None:
    AuditEntry.objects.create(actor=actor[:40], role="triage", action=action, granted=granted, reason=reason[:300], task_id=task_id, detail=detail)


def _entry(kind: str, entry_id: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "id": entry_id, "text": text, "at": timezone.now().isoformat(), **extra}


def _validate(verdict: Verdict) -> None:
    if verdict.outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
    if verdict.outcome == "ready" and not verdict.brief.strip():
        raise ValueError("a ready outcome needs an implementation brief")
    if verdict.outcome in QUESTIONS and not verdict.question.strip():
        raise ValueError(f"a {verdict.outcome} outcome needs the question to ask")


def _status_for(verdict: Verdict) -> tuple[Task.Status, str]:
    if verdict.outcome == "ready":
        return Task.Status.QUEUED, "Triaged ready."
    if verdict.outcome in QUESTIONS:
        return Task.Status.BLOCKED, HOLD_REASON
    if verdict.outcome == "parked":
        return Task.Status.PARKED, verdict.reason or "Parked by triage."
    return Task.Status.BLOCKED, verdict.reason or "Blocked, found by triage."


def record(task: Task, verdict: Verdict, *, actor: str, trusted: Iterable[str] = (), after_comment_id: int) -> Triage:
    """Keeps a triage result for the Task's issue and moves the Task to match. Raises ValueError for a malformed verdict or PermissionError for an actor that is not verified."""
    if not verified(task.repo, actor, trusted=trusted):
        _audit("triage.record", actor, False, "Not the Owner or a trusted login.", task.id, {"outcome": verdict.outcome})
        raise PermissionError("only the Owner or a trusted login can record triage")
    _validate(verdict)
    evidence = [line[:MAX_LINE] for line in verdict.evidence[:MAX_EVIDENCE]]
    with transaction.atomic():
        current = Task.objects.get(pk=task.pk)
        if current.status not in LIVE:
            raise ValueError(f"the Task is {current.status}: triage cannot change it")
        row, _ = Triage.objects.get_or_create(repo=task.repo, number=task.number, defaults={"outcome": verdict.outcome})
        key = hashlib.sha256(f"{verdict.outcome}\0{verdict.brief}\0{verdict.question}".encode()).hexdigest()[:16]
        row.task, row.outcome, row.brief, row.evidence = current, verdict.outcome, verdict.brief, evidence
        row.question = verdict.question if verdict.outcome in QUESTIONS else ""
        row.after_comment_id, row.revision = after_comment_id, current.revision
        row.history = [*row.history, _entry("outcome", f"outcome:{len(row.history)}:{key}", verdict.question or verdict.reason or verdict.outcome, outcome=verdict.outcome)]
        row.save()
        status, reason = _status_for(verdict)
        answers = current.agent_input.get("triage", {}).get("answers", [])
        current.agent_input = {**current.agent_input, "triage": {"outcome": verdict.outcome, "brief": verdict.brief, "evidence": evidence, "answers": answers}}
        if verdict.outcome != "ready":
            current.status, current.reason = status, reason[:300]  # a ready Task keeps what the next read of the issue judges: its blockers still apply
        elif current.reason == HOLD_REASON:
            current.status, current.reason = Task.Status.QUEUED, "Triaged ready: waiting for the next read of the issue."
        current.save()
        _audit("triage.record", actor, True, verdict.outcome, task.id, {"outcome": verdict.outcome})
    return row


def answer(repo: str, number: int, *, answer_id: str, text: str, author: str, trusted: Iterable[str] = ()) -> str:
    """Applies an answer to the issue's pending question and resumes its Task once.

    Returns "resumed", "recorded" (kept, but the Task was not waiting), "duplicate" (this answer id was already applied), "ignored" (the author is not verified, so nothing changes)
    or "nothing-pending". `answer_id` names the delivery, such as `github:comment:42` or `dashboard:<token>`.
    """
    if not verified(repo, author, trusted=trusted):
        _audit("triage.answer", author, False, "Not the Owner or a trusted login.", None, {"repo": repo, "number": number, "answer_id": answer_id})
        return "ignored"
    with transaction.atomic():
        row = Triage.objects.select_for_update().filter(repo=repo, number=number).first()
        if row is None:
            return "nothing-pending"
        if any(h["id"] == answer_id for h in row.history):
            return "duplicate"
        if not row.question or not text.strip():
            return "nothing-pending"
        row.history = [*row.history, _entry("answer", answer_id, text, author=author)]
        row.question = ""
        row.save()
        resumed = False
        if row.task_id:
            task = Task.objects.get(pk=row.task_id)
            triage_input = {**task.agent_input.get("triage", {}), "answers": [h["text"] for h in row.history if h["kind"] == "answer"]}
            task.agent_input = {**task.agent_input, "triage": triage_input}
            task.save(update_fields=["agent_input"])
            resumed = bool(Task.objects.filter(pk=task.pk, status__in=LIVE).update(status=Task.Status.QUEUED, reason="Answered: waiting for a free execution slot."))
        _audit("triage.answer", author, True, "resumed" if resumed else "kept", row.task_id, {"answer_id": answer_id})
    return "resumed" if resumed else "recorded"


def ingest_comments(repo: str, number: int, comments: Iterable[dict[str, Any]], *, request_prefix: str) -> int:
    """Treats newer verified GitHub comments as answers to the pending question; returns how many resumed a Task.

    Only the Owner answers (a trusted automation login's status note is not an answer), and a comment that starts a new request (`request_prefix`) is not one either. Redelivery of the same comment is a duplicate.
    """
    row = Triage.objects.filter(repo=repo, number=number).exclude(question="").first()
    if row is None:
        return 0
    resumed = 0
    for c in sorted(comments, key=lambda c: c["id"]):
        if c["id"] <= row.after_comment_id or c["body"].lstrip().lower().startswith(request_prefix):
            continue
        if answer(repo, number, answer_id=f"github:comment:{c['id']}", text=c["body"], author=c["author"]) == "resumed":
            resumed += 1
            break  # one question, one answer
    return resumed


def overlay(repo: str, number: int, request_id: str, revision: str, status: Task.Status, reason: str) -> tuple[Task.Status, str]:
    """Keeps a triage hold over what a re-read of the issue would otherwise say.

    An unanswered question holds every Task on the issue. A parked or blocked outcome holds only the Task it was recorded for and
    only while the Owner's words are unchanged: editing the request lifts it.
    """
    row = Triage.objects.filter(repo=repo, number=number).select_related("task").first()
    if row is None or status != Task.Status.QUEUED:
        return status, reason
    if row.question:
        return Task.Status.BLOCKED, HOLD_REASON
    same = row.task is not None and row.task.request_id == request_id and row.revision == revision
    if same and row.outcome == "parked":
        return Task.Status.PARKED, "Parked by triage: edit the request to lift it."
    if same and row.outcome == "blocked":
        return Task.Status.BLOCKED, "Blocked, found by triage: edit the request to lift it."
    return status, reason
