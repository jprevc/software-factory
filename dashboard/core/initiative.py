"""The initiative policy: what a Sweep does with what it found, without asking the Owner for routine approval.

Each opportunity is routed on evidence and reversibility to one of four outcomes: implement it (a reviewed PR), investigate it further,
ask the Owner, or dismiss it, and the reason is kept with the Investigation. How hard the work is never decides: only a choice that is
the Owner's (product direction, a conflicting commitment, a one-way door) goes to the inbox. Clear work goes to a PR even while earlier
PRs still wait for review, because there is no review backlog cap.

Related work in another repo is a separate Task there, with that repo's own permissions, checks and PR. Discovered work is bounded by one
budget shared across repos, never discovers more work itself, links onward only to a fixed depth, and starts nothing while the Owner has
paused discovery. Tasks that already exist, and their PRs, carry on.
"""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction

from . import discovery, learn
from .discovery import Config, Opportunity
from .models import Investigation, SchedulerControl, Task

ORIGIN = "discovery"
MAX_DEPTH = 2  # sweep -> a discovered Task -> one Task it linked in another repo; nothing goes further
ONE_WAY = 0.3  # below this reversibility, and risky, only the Owner decides
CLEAR = 0.6  # evidence at or above this is enough to act on
THIN = 0.3  # below this the evidence barely exists


@dataclass(frozen=True)
class Verdict:
    """What to do with one opportunity, and the reason in plain words."""

    action: str  # "implement", "investigate", "ask" or "dismiss"
    reason: str
    question: str = ""  # for "ask": what the Owner is being asked


@dataclass(frozen=True)
class Routed:
    """The outcome of routing: the verdict, and what it created. `held` says why nothing was started."""

    verdict: Verdict
    task: Task | None = None
    investigation: Investigation | None = None
    held: str = ""


def decide(op: Opportunity) -> Verdict:
    """Picks implement, investigate, ask or dismiss from evidence and reversibility. Effort never asks."""
    if op.conflicts:
        return Verdict("ask", "conflicts with an existing commitment", f"This would conflict with: {'; '.join(op.conflicts)}. Which holds?")
    if op.open_choice:
        return Verdict("ask", "an open product choice belongs to the Owner", op.open_choice)
    if op.reversibility < ONE_WAY and op.risk >= 0.5:
        return Verdict("ask", f"hard to undo (reversibility {op.reversibility:.1f}) and risky ({op.risk:.1f}): a one-way door", f"Is it right to go ahead with {op.area}? It cannot easily be undone.")
    if op.evidence_strength < THIN:
        if op.impact >= 0.5:
            return Verdict("investigate", f"high impact {op.impact:.1f} on thin evidence {op.evidence_strength:.1f}: gather more first")
        return Verdict("dismiss", f"thin evidence {op.evidence_strength:.1f} and low impact {op.impact:.1f}")
    if op.evidence_strength < CLEAR:
        return Verdict("investigate", f"evidence {op.evidence_strength:.1f} is not yet enough to act on")
    return Verdict("implement", f"evidence {op.evidence_strength:.1f} is clear and the change can be reverted ({op.reversibility:.1f})")


def discovery_paused() -> bool:
    """True while the Owner has paused discovery."""
    return SchedulerControl.objects.filter(pk=1, discovery_paused=True).exists()


def pause_discovery() -> None:
    """Stops new discovered work from being created; Tasks and PRs that exist carry on."""
    SchedulerControl.objects.update_or_create(pk=1, defaults={"discovery_paused": True})


def resume_discovery() -> None:
    """Lets discovered work start again."""
    SchedulerControl.objects.update_or_create(pk=1, defaults={"discovery_paused": False, "discovery_reason": ""})


def _hold(cfg: Config, source: Task | None, now: datetime, *, linking: bool = False) -> str:
    """Returns why no new discovered Task may be created now, or an empty string."""
    if discovery_paused():
        return "discovery is paused"
    if source is not None:
        if source.origin == ORIGIN and not linking:
            return "discovered work does not start more discovery"
        if source.depth >= MAX_DEPTH:
            return f"discovered work is already {source.depth} links deep"
    if Task.objects.filter(origin=ORIGIN, created_at__gte=now - cfg.budget_window).count() >= cfg.budget:
        return f"the shared discovery budget of {cfg.budget} Tasks is spent"
    return ""


def _spawn(repo: str, number: int, request_id: str, *, role: str, title: str, source: Task | None, reason: str, goals: str = "") -> Task:
    task, _ = Task.objects.get_or_create(
        repo=repo, number=number, request_id=request_id,
        defaults={"title": title, "role": role, "lane": discovery.SWEEP_LANE, "priority": discovery.SWEEP_PRIORITY, "origin": ORIGIN,
                  "depth": (source.depth + 1) if source is not None else 1, "reason": reason, "agent_input": {"goals": goals}},
    )
    return task


def route(repo: str, op: Opportunity, cfg: Config, *, revision: str, now: datetime, owner: str, number: int | None = None, source: Task | None = None,
          trusted: Iterable[str] = ()) -> Routed:
    """Routes one opportunity, keeps the Investigation with its reason and queues or asks as the verdict says.

    `number` is the issue the work lives on and is needed to implement. Anything held back (paused, budget spent, too deep) is not recorded as
    an Investigation, so the same finding is looked at again once it may start.
    """
    verdict = decide(op)
    evidence = discovery.sanitize(op.evidence, owner=owner, trusted=trusted)
    digest = discovery.evidence_hash(evidence)[:12]
    key = hashlib.sha256(f"{op.area}|{digest}".encode()).hexdigest()[:12]
    with transaction.atomic():
        task: Task | None = None
        if verdict.action in ("implement", "investigate"):
            fine, why = learn.gate(repo, op)
            if not fine:  # the Owner already rejected this work: kept as a dismissed Investigation with the reason, nothing queued
                verdict = Verdict("dismiss", f"suppressed by factory-learn: {why}")
        if verdict.action in ("implement", "investigate"):
            if verdict.action == "implement" and number is None:
                raise ValueError("implementing needs the issue number")
            held = _hold(cfg, source, now)
            if held:
                return Routed(verdict, held=held)
            role = "implementation" if verdict.action == "implement" else "research"
            task = _spawn(repo, number or 0, f"discovery:{verdict.action}:{key}", role=role, title=f"{op.area}: {verdict.reason}"[:300], source=source,
                          reason=f"Found by discovery: {verdict.reason}.")
        outcome = {"implement": "proposed", "investigate": "probe", "ask": "asked", "dismiss": "dismissed"}[verdict.action]
        inv = discovery.record(repo, op.area, revision=revision, evidence=evidence, outcome=outcome, reason=verdict.reason, now=now, task=task)
        if verdict.action == "ask":
            Investigation.objects.filter(pk=inv.pk).update(question=verdict.question[:300])
            inv.refresh_from_db()
    return Routed(verdict, task=task, investigation=inv)


def link(source: Task, repo: str, number: int, *, cfg: Config, now: datetime, title: str = "") -> tuple[Task | None, str]:
    """Links related work in another repo as its own Task. Returns the Task and, when none was made, why.

    The new Task has no parent, so it takes that repo's permissions and settings, not the source's, and it runs its own checks and opens
    its own PR. Linking twice to the same issue returns the first Task.
    """
    with transaction.atomic():
        known = source.related.filter(repo=repo, number=number).first()
        if known is not None:
            return known, ""
        if repo == source.repo:
            return None, "linking is for another repo"
        held = _hold(cfg, source, now, linking=True)
        if held:
            return None, held
        task = _spawn(repo, number, f"link:{source.pk}", role="implementation", title=title or source.title, source=source,
                      reason=f"Linked from {source.repo}#{source.number}.")
        source.related.add(task)
        return task, ""
