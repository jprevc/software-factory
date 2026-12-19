"""Interactive sessions and the claims that keep conflicting work to one holder.

A claim is one INSERT guarded by a partial unique index, so a session and a scheduler asking at once get one winner. A claim that
expires moves to reconciling and keeps blocking others until `reconcile` records what the holder left behind. Sessions authenticate
with their own credential, which only lets them touch their own claims. Nothing here stores a transcript.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .github import Client, GitHubError
from .models import AgentSession, Task, WorkClaim

CLAIM_SECONDS = 900
# Work that conflicts: two holders on one subject would duplicate or contradict each other. Research, reviews of a pinned
# revision and different decisions are not claimed at all, so they run side by side.
EXCLUSIVE_KINDS = frozenset({"implementation", "decision"})
OPEN = [WorkClaim.Status.ACTIVE, WorkClaim.Status.RECONCILING]
PROVIDERS = frozenset({"claude", "codex"})


class Denied(Exception):
    """A request the session was not allowed to make."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def register(session_id: str, *, provider: str, repo: str, directory: str = "", model: str = "", reasoning: str = "",
             task_id: int | None = None, activity: str = "", continues: str = "") -> tuple[AgentSession, str]:
    """Registers (or re-registers) a session and returns it with a new credential, shown once.

    Re-registering rotates the credential, so a resumed session locks out the old one.
    """
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")
    task = Task.objects.filter(pk=task_id).first() if task_id else None
    if continues and not is_handoff(continues, session_id, repo=repo, task=task):
        raise Denied("a session may only continue a closed session on the same repository and Task")
    token = secrets.token_urlsafe(24)
    now = timezone.now()
    session, _ = AgentSession.objects.update_or_create(
        session_id=session_id,
        defaults={"provider": provider, "repo": repo, "directory": directory, "model": model, "reasoning": reasoning,
                  "task": task, "activity": activity[:300], **({"continues": continues} if continues else {}), "token_hash": _hash(token), "last_activity_at": now, "ended_at": None},
    )
    return session, token


def is_handoff(predecessor_id: str, successor_id: str, *, repo: str, task: Task | None) -> bool:
    """Whether a session on `repo` and `task` may continue the predecessor: it is another, closed session of the same repository and Task."""
    if task is None or predecessor_id == successor_id:
        return False
    return AgentSession.objects.filter(session_id=predecessor_id, repo=repo, task=task, ended_at__isnull=False).exists()


def authenticate(session_id: str, token: str) -> AgentSession:
    """The live session this credential belongs to; Denied otherwise."""
    session = AgentSession.objects.filter(session_id=session_id, ended_at__isnull=True).first()
    if session is None or not hmac.compare_digest(session.token_hash, _hash(token)):
        raise Denied("unknown session or wrong credential")
    return session


def record_activity(session: AgentSession, activity: str) -> None:
    """Notes what the session is doing now and renews every claim it holds."""
    now = timezone.now()
    AgentSession.objects.filter(pk=session.pk).update(activity=activity[:300], last_activity_at=now)
    WorkClaim.objects.filter(holder=session.session_id, status=WorkClaim.Status.ACTIVE).update(expires_at=now + timedelta(seconds=CLAIM_SECONDS))


def end(session: AgentSession) -> None:
    """Marks the session over and releases its claims."""
    AgentSession.objects.filter(pk=session.pk).update(ended_at=timezone.now())
    for claim in WorkClaim.objects.filter(holder=session.session_id, status__in=OPEN):
        release(claim.pk, claim.holder)


def claim(holder: str, repo: str, kind: str, subject: str, *, wayfinder: bool = False, seconds: int = CLAIM_SECONDS) -> WorkClaim | None:
    """Claims `kind` work on `subject` for `holder`, or returns None when another holder has it.

    The same holder asking again renews its claim. Kinds outside EXCLUSIVE_KINDS never conflict: each gets its own
    row, under a unique subject, so callers treat every kind alike.
    """
    now = timezone.now()
    key = f"{kind}:{subject}"
    if kind not in EXCLUSIVE_KINDS:
        return WorkClaim.objects.create(repo=repo, subject=f"{key}@{secrets.token_hex(4)}", kind=kind, holder=holder, claimed_at=now,
                                        expires_at=now + timedelta(seconds=seconds), wayfinder=False, mirrored=True)
    try:
        with transaction.atomic():
            return WorkClaim.objects.create(repo=repo, subject=key, kind=kind, holder=holder, claimed_at=now,
                                            expires_at=now + timedelta(seconds=seconds), wayfinder=wayfinder)
    except IntegrityError:
        pass
    renewed = WorkClaim.objects.filter(repo=repo, subject=key, holder=holder, status=WorkClaim.Status.ACTIVE).update(
        expires_at=now + timedelta(seconds=seconds))
    return WorkClaim.objects.get(repo=repo, subject=key, holder=holder, status=WorkClaim.Status.ACTIVE) if renewed else None


def holder_of(repo: str, kind: str, subject: str) -> str:
    """Who holds the open claim on the subject, for a refusal to name: the holder's id and the claim's status, or "" when none."""
    row = WorkClaim.objects.filter(repo=repo, subject=f"{kind}:{subject}", status__in=OPEN).first()
    return f"{row.holder} ({row.status})" if row else ""


def renew(claim_id: int, holder: str, *, seconds: int = CLAIM_SECONDS) -> bool:
    """Extends an active claim the holder still owns. A claim that already expired cannot be renewed: it must be reconciled."""
    now = timezone.now()
    return bool(WorkClaim.objects.filter(pk=claim_id, holder=holder, status=WorkClaim.Status.ACTIVE, expires_at__gt=now)
                .update(expires_at=now + timedelta(seconds=seconds)))


def release(claim_id: int, holder: str, *, outcome: str = "Released by its holder.") -> bool:
    """Gives up a claim the holder owns, which frees the subject."""
    return bool(WorkClaim.objects.filter(pk=claim_id, holder=holder, status__in=OPEN)
                .update(status=WorkClaim.Status.RELEASED, outcome=outcome, mirrored=False))


def expire_due() -> int:
    """Moves every lapsed claim to reconciling and returns how many. They keep blocking rivals until `reconcile`."""
    return WorkClaim.objects.filter(status=WorkClaim.Status.ACTIVE, expires_at__lte=timezone.now()).update(
        status=WorkClaim.Status.RECONCILING, outcome="Expired: check the holder's work before reassigning.", mirrored=False)


def reconcile(claim_id: int, outcome: str) -> bool:
    """Records what the lapsed holder left behind and frees the subject for reassignment."""
    return bool(WorkClaim.objects.filter(pk=claim_id, status=WorkClaim.Status.RECONCILING)
                .update(status=WorkClaim.Status.RELEASED, outcome=outcome[:300], mirrored=False))


def _variable(row: WorkClaim) -> str:
    return "FACTORY_CLAIM_" + hashlib.sha256(row.subject.encode()).hexdigest()[:12].upper()


def mirror(client: Client, row: WorkClaim) -> bool:
    """Writes a Wayfinder claim to its repository variable, or removes it once released, and returns whether GitHub now matches.

    A failed write leaves `mirrored` false, so the next pass tries again.
    """
    if not row.wayfinder:
        return True
    try:
        if row.status == WorkClaim.Status.RELEASED:
            client.delete_variable(row.repo, _variable(row))
        else:
            client.set_variable(row.repo, _variable(row), f"{row.subject} held by {row.holder} until {row.expires_at.isoformat()} ({row.status})")
    except GitHubError:
        return False
    WorkClaim.objects.filter(pk=row.pk).update(mirrored=True)
    return True


def mirror_pending(client: Client) -> int:
    """Mirrors every Wayfinder claim whose GitHub copy is stale; returns how many are now in step."""
    return sum(mirror(client, row) for row in WorkClaim.objects.filter(wayfinder=True, mirrored=False))
