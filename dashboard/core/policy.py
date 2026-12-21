"""Settings and permissions for a Task: defaults, then global, repo and task overrides, with hard role limits no override can pass.

Every change and every request for a child Task is decided here, outside any prompt, and leaves an AuditEntry whether it was granted or
denied. Each saved override set is a SettingsVersion, so the settings behind an old decision can be rebuilt from its `policy_version`.
Repository knowledge (rules, skills, glossary) is versioned in the repository's git history and is not a setting here.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from django.db import transaction
from django.db.models import Max

from .models import AuditEntry, SettingsVersion, Task

TIERS = ("standard", "advanced", "expert")
MODES = ("automatic", "fixed", "experiment")
ADVICE = ("automatic", "ask", "disabled")
OWNER = "owner"
GLOBAL_SCOPE = SettingsVersion.Scope.GLOBAL
REPO_SCOPE = SettingsVersion.Scope.REPO
TASK_SCOPE = SettingsVersion.Scope.TASK

READ_CAPABILITIES = frozenset({"read", "run_checks"})
ROLE_CAPABILITIES: dict[str, frozenset[str]] = {
    "research": READ_CAPABILITIES | {"experiment"},
    "planning": READ_CAPABILITIES | {"experiment", "update_decision_tickets"},
    "implementation": READ_CAPABILITIES | {"edit_local", "push_branch", "create_pr"},
    "review": READ_CAPABILITIES | {"experiment", "inspect_revision"},
    "security": READ_CAPABILITIES,  # the local security Sweep: it reads the repo, and the executor files its findings on the Board
}
# What no role, override or Owner setting can hand to an agent: the Owner merges, and workflows, policy and deployments stay off its tokens.
NEVER_GRANTED = frozenset({"workflow_write", "merge", "change_policy", "deploy", "change_scheduler"})
# role -> (preferred tier, minimum tier)
# What an interactive session may delegate: bounded research, validation and investigation, never work that edits or publishes.
SUPPORTING_ROLES = frozenset({"research", "review"})
ROLE_TIERS = {"research": ("advanced", "advanced"), "planning": ("expert", "expert"), "implementation": ("expert", "advanced"), "review": ("expert", "advanced"), "security": ("advanced", "advanced")}
BASE_DEFAULTS: dict[str, Any] = {"profile": "default", "mode": "automatic", "priority": 5, "advice": "automatic", "budget_runs": 3}
SETTING_KEYS = frozenset({*BASE_DEFAULTS, "tier", "minimum_tier", "permissions"})
_PROFILE = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
_AGENT_KEYS = frozenset({"minimum_tier", "permissions"})  # the only settings an agent may change, and only for its own Task


@dataclass(frozen=True)
class Actor:
    """Who asks: the Owner, or an agent acting for one Task (whose role then bounds it)."""

    name: str
    task_id: int | None = None

    @property
    def is_owner(self) -> bool:
        """True for the Owner, the only actor with authority over scopes and lower minimums."""
        return self.name == OWNER


@dataclass(frozen=True)
class Decision:
    """The outcome of one request: whether it was granted, why, and the audit entry that records it."""

    granted: bool
    reason: str
    entry: AuditEntry


@dataclass(frozen=True)
class EffectiveSettings:
    """What one Task runs with, and which layer each setting came from."""

    role: str
    profile: str
    tier: str
    minimum_tier: str
    permissions: tuple[str, ...]
    mode: str
    priority: int
    advice: str
    budget_runs: int
    policy_version: int
    sources: dict[str, str] = field(default_factory=dict)  # setting name -> "default", "global", the repo or "task"


def current_version() -> int:
    """The id of the newest saved SettingsVersion, or 0 before any exists."""
    return SettingsVersion.objects.aggregate(top=Max("id"))["top"] or 0


def parse_value(key: str, text: str) -> Any:
    """Turns form text into the value for setting `key`; raises ValueError saying what is wrong with it."""
    text = text.strip()
    if key not in SETTING_KEYS:
        raise ValueError(f"unknown setting {key!r}")
    if key in ("priority", "budget_runs"):
        if not text.isdigit() or not 0 < int(text) <= (9 if key == "priority" else 20):
            raise ValueError(f"{key} must be a whole number from 1 to {9 if key == 'priority' else 20}")
        return int(text)
    if key == "permissions":
        names = sorted({n.strip() for n in text.split(",") if n.strip()})
        every = frozenset().union(*ROLE_CAPABILITIES.values())
        if bad := [n for n in names if n not in every]:
            raise ValueError("not a grantable capability: " + ", ".join(bad))
        return names
    choices = {"tier": TIERS, "minimum_tier": TIERS, "mode": MODES, "advice": ADVICE}.get(key)
    if choices is not None:
        if text not in choices:
            raise ValueError(f"{key} must be one of {', '.join(choices)}")
        return text
    if not _PROFILE.fullmatch(text):
        raise ValueError("profile is a short lowercase name")
    return text


def _latest_values(scope: str, scope_key: str, as_of: int) -> dict[str, Any]:
    """The override set at a scope as it stood at version `as_of`; empty when none was saved."""
    row = SettingsVersion.objects.filter(scope=scope, scope_key=scope_key, id__lte=as_of).last()
    return row.values if row else {}


def resolve(task: Task, *, as_of: int | None = None) -> EffectiveSettings:
    """Returns the settings `task` runs with at settings version `as_of` (now when omitted).

    Layers apply default, global, repo, task. The tier is raised to the minimum, and permissions are cut to the role's capabilities,
    the allowlist any layer set and the parent Task's own permissions, so no override or child can hold more than its limits.
    """
    version = current_version() if as_of is None else as_of
    preferred, minimum = ROLE_TIERS[task.role]
    merged: dict[str, Any] = {**BASE_DEFAULTS, "tier": preferred, "minimum_tier": minimum}
    sources = dict.fromkeys(merged, "default")
    for layer, values in (("global", _latest_values(GLOBAL_SCOPE, "", version)), (task.repo, _latest_values(REPO_SCOPE, task.repo, version)),
                          ("task", _latest_values(TASK_SCOPE, str(task.id), version))):
        merged.update(values)
        sources.update(dict.fromkeys(values, layer))
    if task.requested_by:  # supporting work always runs Automatic, whatever any layer says
        merged["mode"], sources["mode"] = "automatic", "supporting"
    allowed = ROLE_CAPABILITIES[task.role] - NEVER_GRANTED
    if "permissions" in merged:
        allowed &= set(merged["permissions"])
    if task.parent is not None:
        allowed &= set(resolve(task.parent, as_of=version).permissions)
    sources.setdefault("permissions", "default")
    tier = max(merged["tier"], merged["minimum_tier"], key=TIERS.index)
    return EffectiveSettings(
        role=task.role, profile=merged["profile"], tier=tier, minimum_tier=merged["minimum_tier"], permissions=tuple(sorted(allowed)),
        mode=merged["mode"], priority=merged["priority"], advice=merged["advice"], budget_runs=merged["budget_runs"],
        policy_version=version, sources=sources,
    )


def reconstruct(entry: AuditEntry) -> EffectiveSettings | None:
    """Returns the settings in force when `entry` was decided, or None when it names no Task."""
    task = Task.objects.filter(id=entry.task_id).first() if entry.task_id else None
    return resolve(task, as_of=entry.policy_version) if task else None


def _record(actor: Actor, action: str, *, granted: bool, reason: str, scope: str = "", scope_key: str = "", task: Task | None = None,
            detail: dict[str, Any] | None = None) -> Decision:
    """Saves the audit entry for a decision and returns it. Only whitelisted settings keep their values in `detail`; anything else is redacted."""
    safe = {k: (v if k in SETTING_KEYS else "[redacted]") for k, v in (detail or {}).items()}
    role = task.role if task else ("" if actor.is_owner else "unknown")
    entry = AuditEntry.objects.create(actor=actor.name, role=role, action=action, scope=scope, scope_key=scope_key, granted=granted, reason=reason,
                                      policy_version=current_version(), task_id=task.id if task else None, detail=safe)
    return Decision(granted, reason, entry)


def _violation(actor: Actor, scope: str, scope_key: str, changes: dict[str, Any], target: Task | None) -> str | None:
    """Returns why `actor` may not apply `changes` at this scope, or None when the change is allowed."""
    if unknown := sorted(set(changes) - SETTING_KEYS):
        return "unknown settings: " + ", ".join(unknown)
    if not actor.is_owner:
        if scope != TASK_SCOPE or actor.task_id is None or scope_key != str(actor.task_id) or target is None:
            return "an agent may change only its own Task's settings"
        if barred := sorted(set(changes) - _AGENT_KEYS):
            return "an agent may not change: " + ", ".join(barred)
        now = resolve(target)
        if "minimum_tier" in changes and TIERS.index(changes["minimum_tier"]) < TIERS.index(now.minimum_tier):
            return "only the Owner may lower a minimum tier"
        if "permissions" in changes and not set(changes["permissions"]) <= set(now.permissions):
            return "privilege escalation: permissions beyond the Task's own"
    if "permissions" in changes and (barred := sorted(set(changes["permissions"]) & NEVER_GRANTED)):
        return "hard restriction: " + ", ".join(barred) + " is never granted"
    return None


def _invalid_value(changes: dict[str, Any]) -> str | None:
    """Returns what is wrong with the first malformed value in `changes`, or None when every value is well formed."""
    for key, value in changes.items():
        if key not in SETTING_KEYS:
            continue  # reported as unknown by the authority check
        try:
            parse_value(key, ",".join(value) if isinstance(value, list) else str(value))
        except ValueError as problem:
            return str(problem)
    return None


def change_overrides(actor: Actor, scope: str, scope_key: str, changes: dict[str, Any]) -> Decision:
    """Merges `changes` into the overrides at a scope as a new SettingsVersion when `actor` has the authority; audits grant or denial."""
    target = Task.objects.filter(id=int(scope_key)).first() if scope == TASK_SCOPE and scope_key.isdigit() else None
    with transaction.atomic():
        reason = _invalid_value(changes) or _violation(actor, scope, scope_key, changes, target)
        if reason is None and scope == TASK_SCOPE and target is None:
            reason = "no such Task"
        if reason:
            return _record(actor, "change_settings", granted=False, reason=reason, scope=scope, scope_key=scope_key, task=target, detail=changes)
        values = {**_latest_values(scope, scope_key, current_version()), **changes}
        SettingsVersion.objects.create(scope=scope, scope_key=scope_key, values=values, actor=actor.name)
        return _record(actor, "change_settings", granted=True, reason="granted", scope=scope, scope_key=scope_key, task=target, detail=changes)


def request_child_task(actor: Actor, parent: Task, *, role: str, permissions: list[str] | None = None, requested_by: str = "", ask: str = "",
                       needs: list[Task] | None = None) -> tuple[Decision, Task | None]:
    """Creates a child Task of `parent` (a split, a handoff or work a session delegated) when it stays within the parent's authority; audits the outcome.

    Asking for a capability the parent lacks, or one the child's role never has, is privilege escalation and is denied. Delegated work
    (`requested_by`) is also limited to supporting roles, to the parent's open run budget, and to needs among the parent's own children.
    """
    def deny(reason: str, **detail: Any) -> tuple[Decision, None]:
        return _record(actor, "request_child_task", granted=False, reason=reason, task=parent, detail=detail or None), None

    with transaction.atomic():
        if not actor.is_owner and actor.task_id != parent.id:
            return deny("only the parent Task's agent may split or hand off")
        if role not in ROLE_CAPABILITIES:
            return deny(f"unknown role {role!r}")
        if requested_by and role not in SUPPORTING_ROLES:
            return deny(f"only supporting roles may be delegated ({', '.join(sorted(SUPPORTING_ROLES))})")
        if requested_by and parent.status not in (Task.Status.QUEUED, Task.Status.RUNNING):
            return deny("the parent Task is no longer open")
        ceiling = set(resolve(parent).permissions) & ROLE_CAPABILITIES[role]
        if permissions is not None and not set(permissions) <= ceiling:
            beyond = ", ".join(sorted(set(permissions) - ceiling))
            return deny(f"privilege escalation: {beyond}", permissions=permissions)
        count = Task.objects.filter(parent=parent).count()
        if requested_by and count >= resolve(parent).budget_runs:
            return deny(f"the parent Task's budget of {resolve(parent).budget_runs} runs is spent")
        if any(need.parent_id != parent.id for need in needs or []):
            return deny("a child may only wait on the parent's other children")
        child = Task.objects.create(repo=parent.repo, number=parent.number, request_id=f"child:{parent.id}:{count + 1}", title=parent.title, status=Task.Status.QUEUED,
                                    reason="Eligible: waiting for a free execution slot.", revision=parent.revision, agent_input=parent.agent_input, role=role, parent=parent,
                                    requested_by=requested_by, ask=ask, lane=parent.lane, priority=parent.priority)
        child.needs.set(needs or [])
        if permissions is not None:
            SettingsVersion.objects.create(scope=TASK_SCOPE, scope_key=str(child.id), values={"permissions": sorted(permissions)}, actor=actor.name)
        return _record(actor, "request_child_task", granted=True, reason="granted", scope=TASK_SCOPE, scope_key=str(child.id), task=child), child
