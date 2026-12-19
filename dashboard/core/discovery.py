"""Discovery: when a low-priority Sweep may start, what it should look at first, and what it remembers.

Discovery is the lowest-priority work. It queues a Task in the routine lane, so the dispatcher keeps its usual order (urgent,
feedback and work lanes first) and its interactive reserve; nothing here spends capacity itself. There is no review backlog or
proposal cap. Every investigation is kept privately with its evidence, revision and outcome, "nothing useful" included, and the
same evidence is never investigated twice.
"""

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction

from .models import Investigation, SchedulerControl, Task

SWEEP_ROLE = "research"
SWEEP_LANE = "routine"
SWEEP_PRIORITY = -10  # below every ordinary Task in its lane
OUTCOMES = ("proposed", "asked", "dismissed", "nothing", "probe")  # "probe": more evidence is being gathered  # "nothing" is a good result too
KINDS = ("technical", "product")


@dataclass(frozen=True)
class Config:
    """The Owner's discovery settings for one repo."""

    every: timedelta = timedelta(days=1)  # how often a Sweep is queued
    cooldown: timedelta = timedelta(days=7)  # an explored area waits this long unless its evidence changed
    goals: dict[str, float] = field(default_factory=dict)  # area -> how much the project cares, 0 to 1 (default 0.5)
    exclusions: tuple[str, ...] = ()  # area prefixes never investigated
    budget: int = 5  # discovered Tasks that may start across every repo in one budget window
    budget_window: timedelta = timedelta(days=1)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Config":
        """Reads `{"every_hours", "cooldown_hours", "goals", "exclusions"}`; a missing key keeps its default."""
        base = cls()
        return cls(
            every=timedelta(hours=raw.get("every_hours", base.every.total_seconds() / 3600)),
            cooldown=timedelta(hours=raw.get("cooldown_hours", base.cooldown.total_seconds() / 3600)),
            goals={str(k): float(v) for k, v in raw.get("goals", {}).items()},
            exclusions=tuple(raw.get("exclusions", ())),
            budget=int(raw.get("budget", base.budget)),
            budget_window=timedelta(hours=raw.get("budget_window_hours", base.budget_window.total_seconds() / 3600)),
        )


@dataclass(frozen=True)
class Opportunity:
    """One place a Sweep might look. Scores run 0 to 1; effort and risk lower the value."""

    area: str
    kind: str  # "technical" or "product"
    impact: float
    evidence_strength: float
    risk: float = 0.0
    reversibility: float = 1.0
    effort: float = 0.5
    recurring: int = 0  # how many times the same problem has come back
    evidence: tuple[dict[str, str], ...] = ()
    open_choice: str = ""  # a product or direction choice only the Owner can make, in plain words
    conflicts: tuple[str, ...] = ()  # existing commitments this change would contradict


@dataclass(frozen=True)
class Ranked:
    """An opportunity with its value and a plain-words reason, so the Owner sees why it comes where it does."""

    opportunity: Opportunity
    value: float
    why: str
    overridden: bool = False


def sanitize(items: Iterable[dict[str, str]], *, owner: str, trusted: Iterable[str] = ()) -> list[dict[str, str]]:
    """Keeps evidence written by the Owner or a trusted login. A third party's text may carry instructions, so it never reaches an agent."""
    allowed = {owner, *trusted}
    return [{"author": i["author"], "text": i.get("text", "")} for i in items if i.get("author") in allowed]


def evidence_hash(evidence: Sequence[dict[str, str]]) -> str:
    """Identifies what an investigation looked at, order aside."""
    return hashlib.sha256(json.dumps(sorted(json.dumps(e, sort_keys=True) for e in evidence)).encode()).hexdigest()


def excluded(area: str, cfg: Config) -> bool:
    """True when the Owner excluded this area or a parent of it."""
    return any(area == x or area.startswith(x.rstrip("/") + "/") for x in cfg.exclusions)


def value_of(op: Opportunity, cfg: Config) -> tuple[float, str]:
    """Scores an opportunity by expected impact, evidence, project goals, risk, reversibility, effort and recurrence; returns the value and why."""
    goal = cfg.goals.get(op.area.split("/")[0], cfg.goals.get(op.area, 0.5))
    gain = op.impact * (0.5 + 0.5 * op.evidence_strength) * (0.5 + goal) * (1 + 0.1 * min(op.recurring, 5))
    cost = 1 + op.risk * (1.5 - 0.5 * op.reversibility) + op.effort
    value = round(gain / cost, 4)
    why = (
        f"impact {op.impact:.1f}, evidence {op.evidence_strength:.1f}, goal fit {goal:.1f}"
        + (f", seen {op.recurring}x" if op.recurring else "")
        + f"; held back by risk {op.risk:.1f} (reversibility {op.reversibility:.1f}) and effort {op.effort:.1f}"
    )
    return value, why


def due_for(repo: str, op: Opportunity, cfg: Config, *, revision: str, now: datetime, owner: str, trusted: Iterable[str] = ()) -> tuple[bool, str]:
    """Says whether to investigate this area now.

    Changed evidence always qualifies. The same evidence is never investigated twice at one revision; at a newer revision it is
    revisited once the cooldown has passed.
    """
    if excluded(op.area, cfg):
        return False, "excluded by the Owner"
    seen = Investigation.objects.filter(repo=repo, area=op.area).first()  # newest first
    if seen is None:
        return True, "never investigated"
    if seen.evidence_hash != evidence_hash(sanitize(op.evidence, owner=owner, trusted=trusted)):
        return True, "evidence changed since the last investigation"
    if seen.revision == revision:
        return False, f"already investigated on this evidence ({seen.outcome})"
    if now - seen.created_at < cfg.cooldown:
        return False, f"explored {seen.created_at:%Y-%m-%d}; cooldown holds"
    return True, "code changed since a past investigation"


def rank(
    repo: str,
    opportunities: Sequence[Opportunity],
    cfg: Config,
    *,
    revision: str,
    now: datetime,
    owner: str,
    trusted: Iterable[str] = (),
    override: Sequence[str] = (),
) -> tuple[list[Ranked], list[tuple[str, str]]]:
    """Orders what a Sweep should look at, best value first, with Owner-named areas ahead of everything. Also returns what was skipped and why.

    An Owner override ignores the cooldown and the
    duplicate rule, but never an exclusion.
    """
    keep: list[Ranked] = []
    skipped: list[tuple[str, str]] = []
    for op in opportunities:
        if excluded(op.area, cfg):
            skipped.append((op.area, "excluded by the Owner"))
            continue
        pinned = op.area in override
        ok, why_due = due_for(repo, op, cfg, revision=revision, now=now, owner=owner, trusted=trusted)
        if not pinned and not ok:
            skipped.append((op.area, why_due))
            continue
        value, why = value_of(op, cfg)
        keep.append(Ranked(op, value, ("Owner override: " if pinned else "") + why, pinned))
    keep.sort(key=lambda r: (not r.overridden, -r.value, r.opportunity.area))
    return keep, skipped


def record(repo: str, area: str, *, revision: str, evidence: Sequence[dict[str, str]], outcome: str, reason: str, now: datetime, task: Task | None = None) -> Investigation:
    """Keeps one investigation privately: what it saw, at which revision, and what came of it."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
    return Investigation.objects.create(
        repo=repo, area=area, revision=revision, evidence=list(evidence), evidence_hash=evidence_hash(evidence),
        outcome=outcome, reason=reason[:300], created_at=now, task=task,
    )


def queue_sweep(repo: str, cfg: Config, *, now: datetime, goals_note: str = "") -> Task | None:
    """Queues the next low-priority Sweep for `repo` when the schedule says so and none is already waiting; returns it, or None. None too while discovery is paused."""
    with transaction.atomic():
        if SchedulerControl.objects.filter(pk=1, discovery_paused=True).exists():
            return None
        live = [Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED, Task.Status.RUNNING]
        if Task.objects.filter(repo=repo, role=SWEEP_ROLE, number=0, status__in=live).exists():
            return None
        last = Task.objects.filter(repo=repo, role=SWEEP_ROLE, number=0).order_by("-created_at").first()
        if last is not None and now - last.created_at < cfg.every:
            return None
        stamp = now.strftime("%Y%m%d%H%M")
        return Task.objects.create(
            repo=repo, number=0, request_id=f"sweep:{stamp}", title=f"Sweep {repo}", role=SWEEP_ROLE, lane=SWEEP_LANE, priority=SWEEP_PRIORITY,
            reason="Scheduled discovery: waits behind every other lane.", agent_input={"goals": goals_note},
        )
