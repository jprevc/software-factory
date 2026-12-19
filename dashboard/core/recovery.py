"""Preauthorized recovery: runs only the procedures a project declares, under their declared conditions, and verifies the result.

A project versions `.factory/recovery.json` beside its code, merged by the Owner. Each procedure names one approved diagnostic
(see diagnostics.py), the condition on its evidence that authorizes the action, one action from a fixed list, the targets
it may touch, and the check that proves service is back. Only trusted automation (the `recover` command) calls `run`. An agent
supplies at most a procedure name and a target, and both must be declared: the command line is built here from a template, never
taken from a caller, and no shell is involved.

Ambiguity is never retried. The action is written down before it runs, so an interruption leaves a trace. A run that cannot tell
whether the action happened, or whether service came back, ends `ambiguous`, escalates to the Owner and blocks further runs of that
procedure and target until the Owner acknowledges it. A code fix still goes through a PR the Owner merges; recovery only restores service.
A reason is always one fixed sentence from `REASONS`, never output, a path or an exception message.
"""

import hashlib
import json
import logging
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils import timezone

from . import diagnostics
from .models import RecoveryAction

logger = logging.getLogger(__name__)

DEFINITION = Path(".factory/recovery.json")
NAME_PATTERN = diagnostics.NAME_PATTERN
UNIT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9@_.-]{0,59}\.(service|timer)$")
COMPARATORS = ("above", "below")
ACTIONS: dict[str, Callable[[str], list[str]]] = {"restart_unit": lambda unit: ["systemctl", "--user", "restart", unit]}
MAX_SETTLE_SECONDS = 600
DEFAULT_COOLDOWN_MINUTES = 30
REASONS = {
    "disabled": "recovery is switched off; respond manually",
    "no definition": "no recovery definition",
    "definition invalid": "recovery definition invalid",
    "procedure not declared": "procedure not declared",
    "target not declared": "target not declared",
    "evidence unavailable": "no usable evidence",
    "condition not met": "condition not met",
    "cooling down": "a recent run is cooling down",
    "unresolved": "an earlier run is unresolved",
    "action failed": "the action failed",
    "action unconfirmed": "the action's completion is unknown",
    "not restored": "health was not restored",
    "verification unclear": "verification evidence is missing or older than the action",
    "restored": "health restored",
}


class DefinitionError(ValueError):
    """The recovery definition is missing or breaks the schema; its text is always fixed."""


@dataclass(frozen=True)
class Check:
    """One comparison on a labelled diagnostic value: `above` or `below` a number. Whether a missing label counts as 0 is the caller's choice."""

    label: str
    comparator: str
    value: float

    def holds(self, values: dict[str, float], *, absent_is_zero: bool) -> bool:
        """Returns True when the labelled value satisfies the comparison; a label missing from the evidence is 0 only where the caller says so."""
        if self.label not in values and not absent_is_zero:
            return False
        found = values.get(self.label, 0.0)
        return found > self.value if self.comparator == "above" else found < self.value


@dataclass(frozen=True)
class Procedure:
    """One approved recovery: when it may run, what it may do, to which targets, and how success is proven."""

    name: str
    diagnostic: str
    when: Check  # authorizes the action while it holds
    healthy: Check  # proves recovery after the action
    action: str
    targets: tuple[str, ...]
    settle_seconds: int = 5
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES
    manual: str = ""  # the Owner's own words for responding by hand, shown when recovery is off


@dataclass(frozen=True)
class Outcome:
    """What one request ended as: the stored row and whether the Owner is needed."""

    action: RecoveryAction

    @property
    def state(self) -> str:
        """The row's state."""
        return str(self.action.state)

    @property
    def escalated(self) -> bool:
        """True when the Owner has to look."""
        return bool(self.action.escalated)


# What the executor reports: it never returns output, only whether the action is known to have completed.
Executor = Callable[[list[str]], str]


def _check(raw: Any) -> Check:
    """Returns the Check for a declared comparison, raising DefinitionError on anything the schema does not allow."""
    if not isinstance(raw, dict):
        raise DefinitionError("check")
    label, comparator, value = raw.get("label"), raw.get("comparator"), raw.get("value")
    if not (isinstance(label, str) and diagnostics.LABEL_PATTERN.match(label)) or comparator not in COMPARATORS:
        raise DefinitionError("check")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise DefinitionError("check")
    return Check(label, comparator, float(value))


def _bounded(entry: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    """Returns the integer field within its range, raising DefinitionError otherwise."""
    value = entry.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise DefinitionError(key)
    return value


def _procedure(name: str, entry: Any) -> Procedure:
    """Returns the validated Procedure, raising DefinitionError on any field the schema does not allow."""
    if not isinstance(entry, dict) or not NAME_PATTERN.match(name):
        raise DefinitionError("procedure")
    diagnostic, action, targets = entry.get("diagnostic"), entry.get("action"), entry.get("targets")
    if not (isinstance(diagnostic, str) and NAME_PATTERN.match(diagnostic)) or action not in ACTIONS:
        raise DefinitionError("action")
    if not isinstance(targets, list) or not targets or not all(isinstance(t, str) and UNIT_PATTERN.match(t) for t in targets):
        raise DefinitionError("targets")
    manual = entry.get("manual", "")
    if not isinstance(manual, str) or len(manual) > 300:
        raise DefinitionError("manual")
    return Procedure(
        name=name,
        diagnostic=diagnostic,
        when=_check(entry.get("when")),
        healthy=_check(entry.get("healthy")),
        action=str(action),
        targets=tuple(targets),
        settle_seconds=_bounded(entry, "settle_seconds", 5, 0, MAX_SETTLE_SECONDS),
        cooldown_minutes=_bounded(entry, "cooldown_minutes", DEFAULT_COOLDOWN_MINUTES, 1, 24 * 60),
        manual=manual,
    )


def load_definition(project_dir: Path) -> tuple[dict[str, Procedure], str]:
    """Returns the declared procedures by name and the file's content hash; raises DefinitionError when missing or invalid."""
    try:
        raw = (project_dir / DEFINITION).read_bytes()
    except OSError:
        raise DefinitionError("missing") from None
    try:
        document = json.loads(raw)
    except ValueError:
        raise DefinitionError("json") from None
    procedures = document.get("procedures") if isinstance(document, dict) else None
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(procedures, dict):
        raise DefinitionError("version")
    return {name: _procedure(name, entry) for name, entry in procedures.items()}, hashlib.sha256(raw).hexdigest()[:12]


def subprocess_executor(argv: list[str]) -> str:
    """Runs the fixed command without a shell and reports `ok`, `failed` or `unknown` (it timed out), or `failed` (it could not start or exited non-zero); output is dropped."""
    try:
        done = subprocess.run(argv, shell=False, capture_output=True, timeout=60, check=False)  # noqa: S603
    except subprocess.TimeoutExpired:
        return "unknown"
    except OSError:
        return "failed"
    return "ok" if done.returncode == 0 else "failed"


def _record(project: str, procedure: str, target: str, state: str, reason_key: str, now: datetime, *, revision: str = "", escalated: bool = False, seen: dict[str, float] | None = None) -> RecoveryAction:
    """Stores one decision or result with its fixed reason."""
    return RecoveryAction.objects.create(
        project=project, procedure=procedure, target=target, state=state, reason=REASONS[reason_key], revision=revision,
        escalated=escalated, started_at=now, finished_at=None if state == RecoveryAction.State.STARTED else now, seen=seen or {},
    )


def _blocked(project: str, procedure: Procedure, target: str, now: datetime, *, own: int = 0) -> str | None:
    """Returns the REASONS key that stops a new run for this procedure and target, or None; `own` is a row to leave out of the judgement."""
    previous = RecoveryAction.objects.filter(project=project, procedure=procedure.name, target=target).exclude(pk=own)
    if previous.filter(state__in=[RecoveryAction.State.STARTED, RecoveryAction.State.AMBIGUOUS]).exists():
        return "unresolved"
    since = now - timedelta(minutes=procedure.cooldown_minutes)
    if previous.filter(state__in=[RecoveryAction.State.RESTORED, RecoveryAction.State.FAILED], started_at__gte=since).exists():
        return "cooling down"
    return None


def run(
    project_dir: Path,
    project: str,
    procedure_name: str,
    *,
    target: str = "",
    enabled: bool = True,
    executor: Executor | None = None,
    collect: Callable[..., diagnostics.Evidence] = diagnostics.collect_one,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = timezone.now,
) -> Outcome:
    """Runs one declared procedure if, and only if, it is authorized right now, then verifies; every path is recorded.

    The caller's procedure name and target are checked against the definition at this moment. Nothing else from the caller is used.
    """
    started = now()
    try:
        procedures, revision = load_definition(project_dir)
    except DefinitionError as error:
        key = "no definition" if str(error) == "missing" else "definition invalid"
        return Outcome(_record(project, "", "", RecoveryAction.State.REFUSED, key, started))
    procedure = procedures.get(procedure_name)
    if procedure is None:
        logger.warning("recovery: %s rejected an undeclared procedure", project)
        return Outcome(_record(project, "", "", RecoveryAction.State.REFUSED, "procedure not declared", started, revision=revision))
    chosen = target or (procedure.targets[0] if len(procedure.targets) == 1 else "")
    if chosen not in procedure.targets:
        return Outcome(_record(project, procedure.name, "", RecoveryAction.State.REFUSED, "target not declared", started, revision=revision))

    def refuse(key: str, *, seen: dict[str, float] | None = None) -> Outcome:
        """Records a refusal; nothing was run."""
        return Outcome(_record(project, procedure.name, chosen, RecoveryAction.State.REFUSED, key, started, revision=revision, seen=seen))

    if not enabled:
        return refuse("disabled")
    blocked = _blocked(project, procedure, chosen, started)
    if blocked:
        return refuse(blocked)
    before = collect(project_dir, project, procedure.diagnostic, now=started)
    if before.failure or not before.is_fresh(max_age_minutes=_max_age(project_dir, procedure)):
        return refuse("evidence unavailable")
    if not procedure.when.holds(before.values, absent_is_zero=True):
        return refuse("condition not met", seen=before.values)

    # The claim is the first write, so it takes the database's write lock: a rival run that claimed first is seen below, and this one stands down.
    # It is escalated from the start, so an interruption leaves a row the Owner sees and can acknowledge.
    with transaction.atomic():
        row = _record(project, procedure.name, chosen, RecoveryAction.State.STARTED, "action unconfirmed", started, revision=revision, escalated=True, seen=before.values)
        rival = _blocked(project, procedure, chosen, started, own=row.pk)
        if rival:
            return Outcome(_finish(row, RecoveryAction.State.REFUSED, rival, started))
    try:
        result = (executor or subprocess_executor)(ACTIONS[procedure.action](chosen))
    except Exception:
        logger.exception("recovery: %s %s executor raised", project, procedure.name)
        result = "unknown"
    done = now()
    if result == "unknown":
        return Outcome(_finish(row, RecoveryAction.State.AMBIGUOUS, "action unconfirmed", done, escalated=True))
    if result == "failed":
        return Outcome(_finish(row, RecoveryAction.State.FAILED, "action failed", done, escalated=True))
    try:
        sleep(procedure.settle_seconds)
        verify_at = now()
        after = collect(project_dir, project, procedure.diagnostic, now=verify_at)
    except Exception:
        logger.exception("recovery: %s %s verification raised", project, procedure.name)
        return Outcome(_finish(row, RecoveryAction.State.AMBIGUOUS, "verification unclear", done, escalated=True))
    if after.failure or after.source_time is None or after.source_time < done:
        return Outcome(_finish(row, RecoveryAction.State.AMBIGUOUS, "verification unclear", verify_at, escalated=True))
    if not procedure.healthy.holds(after.values, absent_is_zero=False):
        return Outcome(_finish(row, RecoveryAction.State.FAILED, "not restored", verify_at, escalated=True, verified=after.values))
    return Outcome(_finish(row, RecoveryAction.State.RESTORED, "restored", verify_at, verified=after.values))


def _max_age(project_dir: Path, procedure: Procedure) -> int:
    """Returns the diagnostic's own freshness limit, falling back to 60 minutes when it cannot be read."""
    try:
        return diagnostics.load_definition(project_dir)[0][procedure.diagnostic].max_age_minutes
    except (diagnostics.DefinitionError, KeyError):
        return 60


def _finish(row: RecoveryAction, state: str, reason_key: str, at: datetime, *, escalated: bool = False, verified: dict[str, float] | None = None) -> RecoveryAction:
    """Closes the started row with its result and returns it."""
    row.state, row.reason, row.escalated, row.finished_at, row.verified = state, REASONS[reason_key], escalated, at, verified or {}
    row.save()
    if escalated:
        logger.warning("recovery: %s %s needs the Owner (%s)", row.project, row.procedure, state)
    return row


def acknowledge(action_id: int) -> bool:
    """The Owner's word that an unresolved or failed run has been looked at; it lets the procedure run again. Returns False when the row is not open."""
    return bool(RecoveryAction.objects.filter(pk=action_id, escalated=True).exclude(state=RecoveryAction.State.ACKNOWLEDGED).update(state=RecoveryAction.State.ACKNOWLEDGED, escalated=False))


def history(*, limit: int = 100) -> list[RecoveryAction]:
    """Returns the newest recovery records, restored, refused and escalated alike."""
    return list(RecoveryAction.objects.order_by("-escalated", "-started_at", "-id")[:limit])
