"""The Owner's inbox: everything that needs a decision in one prioritized list, and the one outside channel for what cannot wait.

`refresh` reads the Tasks, Work items and collections, opens an entry for each thing that needs the Owner and clears the ones that no
longer do. Routine progress, review requests and recovery that finished stay on the other tabs. `notify` sends an entry outside only
when it needs intervention and has materially changed since it was last sent, with no title, summary or evidence in the message.
"""

import hashlib
import os
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.utils import timezone

from . import scheduler
from .linestatus import stale_error
from .models import AuditEntry, InboxEntry, Task, WorkItem

KEEP_CLEARED = timedelta(hours=24)
INCIDENT_GRACE = timedelta(hours=1)  # an incident that stays open this long is "unresolved"
SERIOUS = frozenset({"critical", "severity:critical", "severity:high", "serious", "security:serious"})
KIND_LABEL = {
    "question": "Question", "pr": "PR", "failure": "Failure", "incident": "Incident", "security": "Security concern",
    "proposal": "Proposal", "experiment": "Experiment decision", "telemetry": "Telemetry",
}
# Lowest first: urgent security, then what is broken, then what waits for a decision.
_RANK = {"security": 0, "incident": 1, "failure": 2, "question": 3, "experiment": 4, "proposal": 5, "pr": 6, "telemetry": 7}
_SECRET = re.compile(r"(?i)(gh[pousr]_\w+|github_pat_\w+|sk-[\w-]+|bearer\s+\S+|https?://\S+|[\w.+-]+@[\w-]+\.[\w.-]+|\b[0-9a-f]{32,}\b)")


def redact(text: str) -> str:
    """Returns `text` with anything that looks like a credential, URL or address replaced."""
    return _SECRET.sub("[redacted]", text)


@dataclass(frozen=True)
class Seen:
    """What one look found for one entry, before it is stored."""

    key: str
    kind: str
    repo: str = ""
    number: int | None = None
    task_id: int | None = None
    urgent: bool = False
    warning: bool = False
    title: str = ""
    summary: str = ""
    material: str = ""  # what, when it changes, makes the entry new again


def _item_seen(item: WorkItem) -> Seen | None:
    labels = set(item.labels)
    ref = f"{item.repo}#{item.number}"

    def seen(kind: str, summary: str, material: str, *, urgent: bool = False) -> Seen:
        return Seen(f"item:{ref}", kind, repo=item.repo, number=item.number, urgent=urgent, title=item.title, summary=summary, material=material)

    if item.state != "open":
        return None
    if item.kind == WorkItem.Kind.SECURITY:
        serious = bool(labels & SERIOUS)
        return seen("security", "Serious security concern." if serious else "Security finding.", f"{sorted(labels)}", urgent=serious)
    if item.kind == WorkItem.Kind.INCIDENT:
        return seen("incident", "Incident is still open.", "open")
    if item.kind == WorkItem.Kind.AGENT_PR:
        if item.ci_state == "red" or item.conflict:
            return seen("failure", "Checks failed." if item.ci_state == "red" else "The PR conflicts with its base.", f"{item.ci_state}{item.conflict}")
        if item.ci_state == "green":
            return seen("pr", "Checks passed; waiting for your review.", "green")
        return None
    if item.kind == WorkItem.Kind.PITCH:
        return seen("proposal", "A proposed change waits for your decision.", f"{sorted(labels)}")
    if item.kind == WorkItem.Kind.ISSUE:
        if "experiment" in labels:
            return seen("experiment", "An experiment waits for your decision.", f"{sorted(labels)}")
        if "needs-info" in labels:
            return seen("question", "The factory asked a question and waits for your answer.", "needs-info")
    return None


def _task_seen(task: Task) -> Seen | None:
    if task.status == Task.Status.RUNNING and task.recovery == Task.Recovery.OWNER_ACTION:
        return Seen(f"task:{task.pk}", "failure", repo=task.repo, number=task.number, task_id=task.pk, title=task.title, summary=task.reason, material=f"{task.recovery}{task.reason}")
    return None


def look(now: datetime) -> list[Seen]:
    """Everything that needs the Owner right now."""
    seen = [s for t in Task.objects.filter(status=Task.Status.RUNNING) if (s := _task_seen(t))]
    seen += [s for i in WorkItem.objects.filter(state="open") if (s := _item_seen(i))]
    if (trouble := stale_error(now)) is not None:
        seen.append(Seen("telemetry", "telemetry", warning=True, title="Collection is behind", summary=trouble[:300], material="stale"))
    return seen


def _signature(s: Seen) -> str:
    return hashlib.sha256(f"{s.key}|{s.kind}|{s.urgent}|{s.material}".encode()).hexdigest()


def refresh(*, now: datetime | None = None) -> None:
    """Opens an entry for what needs the Owner, updates the ones still true and clears the ones that stopped being true."""
    now = now or timezone.now()
    found = {s.key: s for s in look(now)}
    for s in found.values():
        fields: dict[str, Any] = {"kind": s.kind, "repo": s.repo, "number": s.number, "task_id": s.task_id, "urgent": s.urgent, "warning": s.warning,
                  "title": s.title, "summary": s.summary, "signature": _signature(s)}
        entry, created = InboxEntry.objects.get_or_create(key=s.key, defaults={**fields, "first_seen_at": now})
        if created:
            continue
        if entry.resolved_at is not None:  # it came back: a new occurrence, so it may notify again
            fields |= {"resolved_at": None, "first_seen_at": now, "notified_signature": "", "notified_at": None}
        InboxEntry.objects.filter(pk=entry.pk).update(**fields)
    InboxEntry.objects.filter(resolved_at=None).exclude(key__in=found).update(resolved_at=now)
    InboxEntry.objects.filter(resolved_at__lt=now - KEEP_CLEARED).delete()


@dataclass(frozen=True)
class Control:
    """One recovery action offered on an entry, and what it will do, shown before the Owner confirms."""

    action: str
    label: str
    consequence: str


def controls(entry: InboxEntry) -> list[Control]:
    """The actions that are valid for this entry right now; none when its Task is no longer in the state they apply to."""
    task = Task.objects.filter(pk=entry.task_id).first() if entry.task_id else None
    if task is None or entry.resolved_at is not None:
        return []
    out: list[Control] = []
    if task.status == Task.Status.RUNNING and task.recovery == Task.Recovery.OWNER_ACTION:
        risk = " Its last write outside the workspace was never confirmed, so that write may happen twice." if task.unconfirmed_write else ""
        later = " The scheduler is paused, so it starts once you resume the scheduler." if scheduler.is_paused() else ""
        out.append(Control("resume", "Resume once", f"Restarts the worker one time from where it stopped.{risk}{later}"))
    if task.status in (*scheduler.LIVE, Task.Status.RUNNING):
        out.append(Control("cancel", "Cancel the Task", "Stops its worker and cancels the Task. Work already pushed stays where it is; nothing else is touched."))
    return out


def apply(entry: InboxEntry, action: str) -> tuple[bool, str]:
    """Runs a confirmed action if it is still valid, and audits it either way. Returns whether it ran and what to tell the Owner."""
    valid = {c.action for c in controls(entry)}
    ok = action in valid
    reason = ""
    if ok and action == "resume":
        ok = scheduler.owner_resume(entry.task_id or 0)
    elif ok and action == "cancel":
        ok = scheduler.cancel(entry.task_id or 0)
    if not ok:
        reason = "That action no longer applies: the Task has changed since you opened it."
    AuditEntry.objects.create(actor="owner", role="", action=f"inbox_{action}"[:40], scope="task" if entry.task_id else "", scope_key=str(entry.task_id or ""),
                              granted=ok, reason=reason or "Confirmed by the Owner.", task_id=entry.task_id, detail={"entry": entry.key})
    return ok, reason or "Done."


@dataclass(frozen=True)
class Listing:
    """The inbox as the page draws it."""

    groups: list[tuple[str, list[InboxEntry]]]  # one per issue, most urgent group first
    warnings: list[InboxEntry]
    cleared: list[InboxEntry]


def listing() -> Listing:
    """Open entries grouped by issue (urgent first), dashboard-only warnings, and what cleared lately."""
    open_ = InboxEntry.objects.filter(resolved_at=None, warning=False)
    groups: dict[tuple[str, int | None], list[InboxEntry]] = {}
    for e in sorted(open_, key=lambda e: (not e.urgent, _RANK[e.kind], e.first_seen_at)):
        groups.setdefault((e.repo, e.number) if e.number is not None else (e.key, None), []).append(e)
    named = [(f"{repo}#{n}" if n is not None else entries[0].title or repo, entries) for (repo, n), entries in groups.items()]
    return Listing(named, list(InboxEntry.objects.filter(resolved_at=None, warning=True)), list(InboxEntry.objects.filter(resolved_at__isnull=False).order_by("-resolved_at")))


def open_count() -> int:
    """How many entries wait on the Owner."""
    return InboxEntry.objects.filter(resolved_at=None, warning=False).count()


def wants_notice(entry: InboxEntry, now: datetime) -> bool:
    """Whether this entry needs intervention rather than a look: a failure, a serious security concern, or an incident open too long."""
    if entry.resolved_at is not None or entry.warning:
        return False
    if entry.kind == "failure":
        return True
    if entry.kind == "security":
        return entry.urgent
    if entry.kind == "incident":
        return now - entry.first_seen_at >= INCIDENT_GRACE
    return False


def message(entry: InboxEntry) -> tuple[str, str]:
    """The title and body that leave the machine: the kind and the issue it is on, with nothing from its title, summary or evidence."""
    ref = redact(f"{entry.repo}#{entry.number}" if entry.number is not None else entry.repo or "the factory")
    title = f"{'URGENT: ' if entry.urgent else ''}{KIND_LABEL[entry.kind]} needs you"
    return title, f"{KIND_LABEL[entry.kind]} on {ref}. Open the dashboard Inbox for details."


def channel_url() -> str:
    """The configured channel's address: FACTORY_NOTIFY_URL_FILE (a secret, so a file) or FACTORY_NOTIFY_URL; empty when none is set."""
    path = os.environ.get("FACTORY_NOTIFY_URL_FILE")
    return Path(path).read_text().strip() if path else os.environ.get("FACTORY_NOTIFY_URL", "")


def post(url: str, title: str, body: str, urgent: bool) -> None:
    """Sends one message to an ntfy-style channel: the body as the POST body, the title and priority as headers."""
    headers = {"Title": title, "Priority": "urgent" if urgent else "high"}
    urllib.request.urlopen(urllib.request.Request(url, data=body.encode(), headers=headers, method="POST"), timeout=10).close()  # noqa: S310


def notify(*, now: datetime | None = None, send: Callable[[str, str, str, bool], None] = post) -> int:
    """Sends each entry that needs intervention and has not been sent in its current state. Returns how many went out.

    An entry is marked sent only after the channel took it, so a failed send is tried again on the next look.
    """
    url = channel_url()
    now = now or timezone.now()
    if not url:
        return 0
    sent = 0
    for entry in InboxEntry.objects.filter(resolved_at=None, warning=False):
        if entry.notified_signature == entry.signature or not wants_notice(entry, now):
            continue
        title, body = message(entry)
        try:
            send(url, title, body, entry.urgent)
        except OSError:
            continue
        InboxEntry.objects.filter(pk=entry.pk).update(notified_signature=entry.signature, notified_at=now)
        sent += 1
    return sent
