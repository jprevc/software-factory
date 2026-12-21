"""What needs the Owner beyond the Cards on Now, and the one outside channel for what cannot wait.

`refresh` reads the Tasks and Work items, opens an entry for each thing that needs the Owner and clears the ones that no longer do.
`needs_groups` merges those entries with the Cards that wait on the Owner into the one Needs you list on Now, one group per issue.
Routine progress, review requests, recovery that finished and trouble with collection stay off it. `notify` sends an entry outside only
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

from . import gate, retirement, roles, scheduler, sessions
from .collect import bump_stamp
from .models import (
    AuditEntry,
    InboxEntry,
    Incident,
    Investigation,
    RolloutControl,
    RolloutRoute,
    Task,
    Verification,
    WorkClaim,
    WorkItem,
)
from .pipeline import Row

KEEP_CLEARED = timedelta(hours=24)
OUTCOME_SHOWN = timedelta(days=14)  # a verified outcome stays on the list this long
INCIDENT_GRACE = timedelta(hours=1)  # an incident that stays open this long is "unresolved"
SERIOUS = frozenset({"critical", "severity:critical", "severity:high", "serious", "security:serious"})
KIND_LABEL = {
    "question": "Question", "pr": "PR", "failure": "Failure", "incident": "Incident", "security": "Security concern",
    "proposal": "Proposal", "experiment": "Experiment decision", "outcome": "Outcome check", "claim": "Lapsed claim",
}
# Lowest first: urgent security, then what is broken, then what waits for a decision.
_RANK = {"security": 0, "incident": 1, "failure": 2, "question": 3, "experiment": 4, "outcome": 4, "claim": 4, "proposal": 5, "pr": 6}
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


def _incident_seen(incident: Incident) -> Seen | None:
    """A private Incident needs the Owner once it is more than an observation: a security finding at once, others while unresolved."""
    if incident.resolved_at is not None or incident.route in ("observation", "dismissal"):
        return None
    key = f"incident:{incident.pk}"
    if incident.kind == "security":
        return Seen(key, "security", repo=incident.repo, urgent=incident.serious, title="Private security finding", summary="Security finding.", material=f"{incident.serious}{incident.route}")
    return Seen(key, "incident", repo=incident.repo, title="Private incident", summary="Incident is still open.", material="open")


def _investigation_seen(inv: Investigation) -> Seen:
    """A discovery finding the Sweep left to the Owner: an unresolved choice, a conflict or a one-way door."""
    return Seen(f"investigation:{inv.pk}", "proposal", repo=inv.repo, title="Discovery needs your decision", summary=f"{inv.question} ({inv.reason})"[:300], material=inv.question)


def _verification_seen(v: Verification) -> Seen:
    """A deployed change that regressed or could not be judged: the Owner decides, and the entry carries no measurement."""
    word = "regressed" if v.status == "regression" else "could not be judged"
    return Seen(f"verification:{v.pk}", "outcome", repo=v.task.repo, number=v.task.number or None, task_id=v.task_id, urgent=v.status == "regression",
                title="Deployed change needs a look", summary=f"A deployed change {word} against its expected outcome.", material=v.status)


def left_behind(row: WorkClaim) -> str:
    """What the lapsed holder left that GitHub can see, from the last collection: its open PR, and a comment or edit on the issue since the claim."""
    match = re.fullmatch(r"\w+:#(\d+)", row.subject.split("@")[0])
    if not match:
        return "nothing GitHub can show for this subject"
    number = int(match[1])
    found = [f"open PR #{pr.number} on {pr.branch or 'its branch'}" for pr in
             WorkItem.objects.filter(repo=row.repo, state="open", kind=WorkItem.Kind.AGENT_PR, origin_repo=row.repo, origin_number=number)]
    if WorkItem.objects.filter(repo=row.repo, number=number, updated_at__gt=row.claimed_at).exists():
        found.append("activity on the issue since the claim")
    return "; ".join(found) or "no PR or issue activity since the claim"


def _claim_seen(row: WorkClaim) -> Seen:
    """A claim whose holder lapsed: the Owner checks what the holder left and records the outcome."""
    match = re.fullmatch(r"\w+:#(\d+)", row.subject.split("@")[0])
    return Seen(f"claim:{row.pk}", "claim", repo=row.repo, number=int(match[1]) if match else None, title=f"{row.subject.split('@')[0]} held by {row.holder}",
                summary=f"The holder stopped; it left {left_behind(row)}.", material="reconciling")


def _rollout_seen() -> list[Seen]:
    """A route the rollout rolled back (held on every repo until the Owner resumes it) and a repo whose reconcile list it could not settle.

    The text is fixed: nothing from the executor's output or from GitHub reaches the entry.
    """
    held = RolloutControl.objects.filter(pk=1).first()
    out = [Seen(f"rollout:hold:{route}", "failure", title=f"The rollout rolled back {route}",
                summary="It is held on every repo until you resume it. The hosted router has the route back.", material=why)
           for route, why in (held.held if held else {}).items()]
    if held and held.outside:  # one entry however many checks failed; the names are this repo's own check names, never a value
        out.append(Seen("rollout:outside", "security", urgent=True, title="An outside check failed: the rollout and the retirement are paused",
                        summary="Only the signed Ping may answer from outside, and the merge and token boundaries must hold. Fix it, then turn the rollout on.",
                        material=",".join(held.outside)))
    out += [Seen(f"rollout:pause:{r.repo}", "failure", repo=r.repo, title=f"The rollout is paused on {r.repo}",
                 summary="Its reconcile list holds something only you can settle.", material=r.route)
            for r in RolloutRoute.objects.filter(paused=True)]
    return out


def _retirement_seen() -> list[Seen]:
    """One entry for the whole retirement: the single approval of the workflow change, then the secrets only the Owner can delete.

    The text is fixed except names from this repo's own inventory; it never carries a value.
    """
    try:
        p = retirement.plan()
    except OSError:
        return []
    if p.pending_publication:
        return [Seen("retirement:approve", "proposal", title="Retirement: approve one workflow publication",
                     summary="One approval publishes the router change, the removal of update.yml and sweep.yml, and the project-history callers. "
                             "The unused variables are deleted after it merges.", material="pending")]
    if p.secrets:
        cmds = "; ".join(retirement.secret_commands(p.secrets, retirement.HostPorts().repos()))
        return [Seen("retirement:secrets", "proposal", title="Retirement: delete the unused secrets",
                     summary=f"{', '.join(p.secrets)}. No agent token can delete them. Run in your own session: {cmds}", material=",".join(p.secrets))]
    return []


def _roles_seen(*, ports: roles.Ports | None = None) -> list[Seen]:
    """The private roles mid-migration, or proven with their workflow still in the tree: fixed words, role names and counts only (#517).

    A role that is `hosted` (not started) or `local` with its workflow already gone says nothing. A half-moved role (both could run, neither runs, a bad
    run or a hosted twin) is urgent, since work can be lost or done twice.
    """
    if not any((retirement.ROOT / ".github" / "workflows" / wf).exists() for wf in ("board.yml", "security-sweep.yml")):
        return []
    found = roles.verdicts(ports or roles.HostPorts())
    moving = [found[r] for r in roles.PRIVATE if found[r].state != "hosted"]
    stuck = [v for v in moving if v.state in ("overlap", "orphaned", "blocked", "unverified")]
    if stuck:
        return [Seen("retirement:roles", "failure", urgent=True, title="A private role is half-moved to the local worker",
                     summary="; ".join(f"{v.role}: {v.state}. {v.reason}" for v in stuck), material=",".join(f"{v.role}:{v.state}" for v in stuck))]
    held = roles.holding(found)
    if moving and held:
        return [Seen("retirement:roles", "proposal", title="Retirement: private roles are on the canary",
                     summary="; ".join(f"{v.role}: {v.clean}/{v.needed} clean local runs" for v in moving if not v.local) or "Waiting on the other roles of the workflow.",
                     material=",".join(f"{v.role}:{v.state}" for v in moving))]
    if moving:
        return [Seen("retirement:roles-ready", "proposal", title="Retirement: board.yml and security-sweep.yml can go",
                     summary="Every private role is proven local. Apply the second retirement patch in docs/agents/retired-workflows.md.", material="ready")]
    return []


def _gate_seen() -> list[Seen]:
    """Discovery paused by the Stage 5 gate itself: one entry, in fixed words naming the failed item."""
    why = gate.reason()
    if not why:
        return []
    return [Seen("gate:pause", "failure", title="Discovery was paused: a Stage 5 gate item failed",
                 summary="Existing Tasks and PRs carry on. Resume discovery on the Tasks tab once you have settled it.", material=why)]


def look(now: datetime) -> list[Seen]:
    """Everything that needs the Owner right now."""
    seen = [s for t in Task.objects.filter(status=Task.Status.RUNNING) if (s := _task_seen(t))]
    seen += [s for i in Incident.objects.filter(resolved_at=None) if (s := _incident_seen(i))]
    seen += [_investigation_seen(i) for i in Investigation.objects.filter(outcome="asked", answered_at=None)]
    seen += [s for i in WorkItem.objects.filter(state="open") if (s := _item_seen(i))]
    seen += [_claim_seen(c) for c in WorkClaim.objects.filter(status=WorkClaim.Status.RECONCILING)]
    seen += [_verification_seen(v) for v in Verification.objects.filter(followup="owner", concluded_at__gt=now - OUTCOME_SHOWN).select_related("task")]
    return seen + _rollout_seen() + _retirement_seen() + _roles_seen() + _gate_seen()


def _signature(s: Seen) -> str:
    return hashlib.sha256(f"{s.key}|{s.kind}|{s.urgent}|{s.material}".encode()).hexdigest()


def refresh(*, now: datetime | None = None) -> None:
    """Opens an entry for what needs the Owner, updates the ones still true and clears the ones that stopped being true.

    When the open entries changed it moves the change stamp, so a Now tab that is already open fetches a fresh body.
    """
    now = now or timezone.now()
    found = {s.key: s for s in look(now)}
    changed = False
    for s in found.values():
        fields: dict[str, Any] = {"kind": s.kind, "repo": s.repo, "number": s.number, "task_id": s.task_id, "urgent": s.urgent,
                                  "title": s.title, "summary": s.summary, "signature": _signature(s)}
        entry, created = InboxEntry.objects.get_or_create(key=s.key, defaults={**fields, "first_seen_at": now})
        if created:
            changed = True
            continue
        if entry.resolved_at is not None:  # it came back: a new occurrence, so it may notify again
            fields |= {"resolved_at": None, "first_seen_at": now, "notified_signature": "", "notified_at": None}
        changed = changed or entry.resolved_at is not None or entry.signature != fields["signature"]
        InboxEntry.objects.filter(pk=entry.pk).update(**fields)
    if InboxEntry.objects.filter(resolved_at=None).exclude(key__in=found).update(resolved_at=now):
        changed = True
    InboxEntry.objects.filter(resolved_at__lt=now - KEEP_CLEARED).delete()
    if changed:
        bump_stamp()


@dataclass(frozen=True)
class Control:
    """One recovery action offered on an entry, and what it will do, shown before the Owner confirms."""

    action: str
    label: str
    consequence: str
    takes_outcome: bool = False  # the Owner writes one line with it


def controls(entry: InboxEntry) -> list[Control]:
    """The actions that are valid for this entry right now; none when its Task is no longer in the state they apply to."""
    if entry.kind == "claim" and entry.resolved_at is None:
        return [Control("reconcile", "Reconcile", "Records your outcome and frees the subject for reassignment.", takes_outcome=True)]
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


def apply(entry: InboxEntry, action: str, *, outcome: str = "") -> tuple[bool, str]:
    """Runs a confirmed action if it is still valid, and audits it either way. Returns whether it ran and what to tell the Owner."""
    valid = {c.action for c in controls(entry)}
    ok = action in valid
    reason = ""
    if ok and action == "reconcile":
        ok = bool(outcome.strip()) and sessions.reconcile(int(entry.key.removeprefix("claim:")), " ".join(outcome.split()))
        reason = "" if ok else "Write one line saying what the holder left, and check the claim is still waiting."
    elif ok and action == "resume":
        ok = scheduler.owner_resume(entry.task_id or 0)
    elif ok and action == "cancel":
        ok = scheduler.cancel(entry.task_id or 0)
    if not ok and not reason:
        reason = "That action no longer applies: the Task has changed since you opened it."
    AuditEntry.objects.create(actor="owner", role="", action=f"inbox_{action}"[:40], scope="task" if entry.task_id else "", scope_key=str(entry.task_id or ""),
                              granted=ok, reason=reason or "Confirmed by the Owner.", task_id=entry.task_id, detail={"entry": entry.key})
    return ok, reason or "Done."


@dataclass
class Need:
    """One issue or PR that waits on the Owner: its Card when it has one, and the entries Now would not show otherwise."""

    ref: str
    rows: list[Row]
    entries: list[tuple[InboxEntry, list[Control], str]]
    urgent: bool = False
    since: datetime | None = None
    rank: int = 9


def _ref(repo: str, number: int | None) -> tuple[str, int | None]:
    return repo, number


def needs_groups(rows: list[Row], now: datetime) -> list[Need]:
    """The Needs you list: every waiting Card plus every open entry, one group per issue or PR, most urgent first.

    An issue and its PR are one group, and an entry on a ref a waiting Card already shows is not listed a second time (it still makes
    the group urgent). Each group counts once, so the count is the number of groups.
    """
    groups: dict[tuple[str, int | None], Need] = {}
    where: dict[tuple[str, int | None], tuple[str, int | None]] = {}  # a PR's ref -> the group of the Card it is on

    def group(ref: tuple[str, int | None], label: str) -> Need:
        return groups.setdefault(where.get(ref, ref), Need(label, [], []))

    for r in rows:  # a Card that does not wait still ties its PR to its issue
        for item in (r.origin, r.pr):
            if item is not None:
                where[_ref(item.repo, item.number)] = _ref(r.origin.repo, r.origin.number)
    for r in sorted((r for r in rows if r.waiting), key=lambda r: r.waiting_since or now):
        key = _ref(r.origin.repo, r.origin.number)
        need = group(key, f"{r.origin.repo}#{r.origin.number}")
        need.rows.append(r)
        need.since = min(filter(None, [need.since, r.waiting_since or now]))
    for e in InboxEntry.objects.filter(resolved_at=None).order_by("first_seen_at"):
        ref = _ref(e.repo, e.number) if e.number is not None else (e.key, None)
        need = group(ref, f"{e.repo}#{e.number}" if e.number is not None else e.title or e.repo)
        covered = bool(need.rows) and e.task_id is None and e.kind != "claim"
        need.urgent = need.urgent or e.urgent
        need.rank = min(need.rank, _RANK[e.kind])
        need.since = min(filter(None, [need.since, e.first_seen_at]))
        if not covered:
            need.entries.append((e, controls(e), KIND_LABEL[e.kind]))
    out = list(groups.values())
    out.sort(key=lambda n: (not n.urgent, n.rank > 2, n.since or now))
    return out


def wants_notice(entry: InboxEntry, now: datetime) -> bool:
    """Whether this entry needs intervention rather than a look: a failure, a serious security concern, or an incident open too long."""
    if entry.resolved_at is not None:
        return False
    if entry.kind in ("failure", "claim"):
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
    return title, f"{KIND_LABEL[entry.kind]} on {ref}. Open Now, Needs you, for details."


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
    for entry in InboxEntry.objects.filter(resolved_at=None):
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
