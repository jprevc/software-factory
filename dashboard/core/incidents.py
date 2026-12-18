"""Private incidents: repeated observations of one trouble, grouped, routed by cheap checks and handed on only as a scrubbed brief.

`observe` groups each sighting under one Incident per repository and signal. `decide` routes it with counts and times alone:
observe longer, investigate, instrument, dismiss, implement or ask the Owner. The analyst works in the `research` role, which holds
no push or PR capability; it records its findings with `conclude`. Only a brief that passes `validate_brief` (fixed fields, bounded,
nothing that looks like a credential, address or private path) is kept as the Incident's brief, and `queue_implementation` hands that
brief and nothing else to a separate implementation Task. The diagnosis and evidence never leave this file's tables. The Owner's
inbox shows an Incident and `inbox.notify` alerts on it without any of its text.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from .inbox import redact
from .models import Incident, Task

SUSTAINED_COUNT = 3  # sightings before a trouble is more than noise
SUSTAINED_SPAN = timedelta(minutes=15)  # and they must span this long
QUIET = timedelta(hours=24)  # an unsustained incident unseen this long is dismissed
KINDS = ("anomaly", "failure", "security")
ROUTES = ("observation", "investigation", "instrumentation", "dismissal", "implementation", "owner")
OUTCOMES = {"diagnosed": "implementation", "instrument": "instrumentation", "dismiss": "dismissal", "decide": "owner"}
SIGNAL = re.compile(r"^[a-z][a-z0-9_.-]{0,59}$")
BRIEF_TEXT = {"title": 120, "summary": 600, "expected": 300, "reproduction": 600}
BRIEF_KEYS = frozenset({*BRIEF_TEXT, "files", "reproduced"})
_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,150}$")
_PRIVATE_PATH = re.compile(r"(?:^|\s)(?:/|~/|[A-Za-z]:\\)\S+")


class BriefError(ValueError):
    """The brief breaks the schema or holds something that must not leave; the message names the field, never its content."""


@dataclass(frozen=True)
class Decision:
    """Where an Incident goes next and why."""

    route: str
    reason: str


def observe(repo: str, signal: str, *, kind: str = "anomaly", serious: bool = False, now: datetime | None = None) -> Incident:
    """Records one sighting, grouping it with earlier ones of the same repository and signal, and returns the Incident routed again."""
    if kind not in KINDS or not SIGNAL.match(signal):
        raise ValueError("an incident needs a known kind and a lowercase signal name")
    now = now or timezone.now()
    with transaction.atomic():
        incident, created = Incident.objects.select_for_update().get_or_create(
            key=f"{repo}|{signal}", defaults={"repo": repo, "signal": signal, "kind": kind, "serious": serious, "first_seen_at": now, "last_seen_at": now})
        if not created:
            if incident.resolved_at is not None or incident.route == "dismissal":  # it came back: a new occurrence
                incident.first_seen_at, incident.observations, incident.resolved_at = now, 0, None
                incident.route, incident.diagnosis, incident.brief, incident.brief_hash, incident.reproduced = "observation", "", {}, "", False
            incident.last_seen_at = now
            incident.serious = incident.serious or serious
        incident.observations += 1
        decision = decide(incident, now)
        incident.route, incident.reason = decision.route, decision.reason
        incident.save()
    return incident


def decide(incident: Incident, now: datetime) -> Decision:
    """Routes the Incident by cheap checks: its kind, how often and how long it was seen, and what the analyst concluded."""
    if incident.resolved_at is not None:
        return Decision("dismissal", "Resolved.")
    if incident.kind == "security":
        return Decision("owner", "A security finding is the Owner's to judge.")
    if incident.route in ("implementation", "instrumentation", "owner", "dismissal") and incident.reason.startswith("Analyst:"):
        return Decision(incident.route, incident.reason)  # the analyst's conclusion stands until it is reopened
    sustained = incident.observations >= SUSTAINED_COUNT and incident.last_seen_at - incident.first_seen_at >= SUSTAINED_SPAN
    if sustained:
        return Decision("investigation", "Sustained: waiting for a diagnosis.")
    if now - incident.last_seen_at >= QUIET:
        return Decision("dismissal", "Never became sustained and has been quiet.")
    return Decision("observation", "Not yet sustained: keep observing.")


def sweep(*, now: datetime | None = None) -> int:
    """Routes every open Incident again, so one that went quiet is dismissed; returns how many changed."""
    now = now or timezone.now()
    changed = 0
    for incident in Incident.objects.filter(resolved_at=None).exclude(route="dismissal"):
        decision = decide(incident, now)
        if (decision.route, decision.reason) != (incident.route, incident.reason):
            Incident.objects.filter(pk=incident.pk).update(route=decision.route, reason=decision.reason)
            changed += 1
    return changed


def validate_brief(brief: Any) -> dict[str, Any]:
    """Returns the brief when it fits the schema and holds nothing private-looking; raises BriefError naming the field otherwise."""
    if not isinstance(brief, dict) or set(brief) - BRIEF_KEYS:
        raise BriefError("fields")
    clean: dict[str, Any] = {}
    for name, limit in BRIEF_TEXT.items():
        text = brief.get(name, "")
        required = name in ("title", "summary")
        if not isinstance(text, str) or len(text) > limit or (required and not text.strip()):
            raise BriefError(name)
        if redact(text) != text or _PRIVATE_PATH.search(text):
            raise BriefError(name)
        clean[name] = text
    files = brief.get("files", [])
    if not isinstance(files, list) or len(files) > 10 or not all(isinstance(f, str) and _PATH.match(f) and ".." not in f.split("/") for f in files):
        raise BriefError("files")
    reproduced = brief.get("reproduced", False)
    if not isinstance(reproduced, bool):
        raise BriefError("reproduced")
    if reproduced and not clean["reproduction"]:
        raise BriefError("reproduction")
    return {**clean, "files": files, "reproduced": reproduced}


def conclude(incident: Incident, outcome: str, *, diagnosis: str = "", brief: Any = None, reproduced: bool = False) -> Incident:
    """Records the analyst's conclusion and routes by it; a diagnosis for implementation needs a valid brief, else BriefError.

    Where it could not reproduce the defect, the brief must say so: the diagnosis is what travels, not a claim of reproduction.
    """
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
    if incident.kind == "security" and outcome == "diagnosed":
        raise ValueError("a security finding goes to the Owner, never straight to implementation")
    clean = validate_brief({**brief, "reproduced": reproduced}) if outcome == "diagnosed" else {}
    incident.route, incident.reason = OUTCOMES[outcome], f"Analyst: {outcome}."
    incident.diagnosis, incident.reproduced = redact(diagnosis), reproduced
    incident.brief = clean
    incident.brief_hash = hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest() if clean else ""
    incident.save()
    return incident


def queue_implementation(incident: Incident, *, now: datetime | None = None) -> Task:
    """Queues the separate implementation Task for a diagnosed Incident, carrying only its validated brief; raises BriefError without one.

    The brief is validated again here, so nothing edited in storage can pass. The Task has no public issue (number 0) and its
    request is the Incident's id, so the diagnosis, evidence and key stay behind.
    """
    if incident.route != "implementation" or not incident.brief:
        raise BriefError("brief")
    brief = validate_brief(incident.brief)
    task, _ = Task.objects.get_or_create(
        repo=incident.repo, number=0, request_id=f"incident:{incident.pk}",
        defaults={"title": brief["title"], "revision": incident.brief_hash, "agent_input": {"brief": brief}, "role": "implementation", "lane": "urgent" if incident.serious else "work"})
    Incident.objects.filter(pk=incident.pk).update(task=task)
    return task


def resolve_incident(incident: Incident, *, now: datetime | None = None) -> None:
    """Marks the Incident resolved; a later sighting opens it afresh."""
    Incident.objects.filter(pk=incident.pk).update(resolved_at=now or timezone.now(), route="dismissal", reason="Resolved.")
