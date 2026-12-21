"""Sweeps in the scheduler loop: queue each repo's Sweep when due, and route what a finished Sweep found.

Discovery is off until the Owner sets `FACTORY_DISCOVERY` and the rollout (`gate`) turns it on for a repo, so nothing here changes a running factory by being merged. It is JSON:
`{"owner": "login", "trusted": ["login"], "repos": {"owner/app": {"every_hours": 24, "budget": 5, ...}}}`, each repo's object read by
`discovery.Config.from_json`. A Sweep's worker hands back its findings as `Task.result`, JSON like
`{"revision": "<sha>", "opportunities": [{"area": "...", "kind": "technical", "impact": 0.7, "evidence_strength": 0.8, "number": 12,
"evidence": [{"author": "login", "text": "..."}], "link": {"repo": "owner/other", "number": 3}}]}`.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.utils import timezone

from . import discovery, gate, initiative
from .discovery import Config, Opportunity
from .models import Task

ENV = "FACTORY_DISCOVERY"
ROUTED = "discovery-routed"  # stored in `delivered_to` once a Sweep's findings have been routed, so they are routed once


@dataclass(frozen=True)
class Settings:
    """The Owner's discovery switch: who is trusted and each repo's schedule. Empty `repos` means discovery is off."""

    owner: str = ""
    trusted: tuple[str, ...] = ()
    repos: dict[str, Config] = field(default_factory=dict)


def load_settings(*, raw: str | None = None) -> Settings:
    """Reads the settings from `raw` or $FACTORY_DISCOVERY; anything missing or unreadable leaves discovery off."""
    text = os.environ.get(ENV, "") if raw is None else raw
    try:
        data = json.loads(text) if text.strip() else {}
        owner = str(data.get("owner", ""))
        repos = {str(r): Config.from_json(c) for r, c in data.get("repos", {}).items()} if owner else {}
        return Settings(owner, tuple(map(str, data.get("trusted", ()))), repos)
    except (ValueError, TypeError, AttributeError):
        return Settings()


def queue_due(settings: Settings, *, now: datetime) -> list[Task]:
    """Queues a Sweep for each configured repo whose schedule is due and that the rollout turned discovery on for (`gate`); none while discovery is paused."""
    return [t for repo, cfg in settings.repos.items() if gate.is_on(repo) and (t := discovery.queue_sweep(repo, cfg, now=now)) is not None]


def _opportunity(raw: dict[str, Any]) -> Opportunity:
    known = {k: raw[k] for k in ("area", "kind", "impact", "evidence_strength", "risk", "reversibility", "effort", "recurring", "open_choice") if k in raw}
    evidence = tuple({"author": str(e.get("author", "")), "text": str(e.get("text", ""))} for e in raw.get("evidence", ()))
    return Opportunity(**known, evidence=evidence, conflicts=tuple(map(str, raw.get("conflicts", ()))))


def route_finished(settings: Settings, *, now: datetime) -> int:
    """Ranks and routes the findings of each finished Sweep once; returns how many opportunities were routed or recorded."""
    routed = 0
    for sweep in Task.objects.filter(role=discovery.SWEEP_ROLE, number=0, status=Task.Status.DONE, delivered_to="", repo__in=list(settings.repos)):
        cfg = settings.repos[sweep.repo]
        try:
            data = json.loads(sweep.result or "{}")
            found = [(_opportunity(r), r) for r in data.get("opportunities", ())]
            revision = str(data.get("revision", ""))
        except (ValueError, TypeError, AttributeError):
            found, revision = [], ""  # an unreadable result routes nothing; the Sweep is still marked so it is not retried forever
        raw_by_area = {op.area: raw for op, raw in found}
        ranked, _ = discovery.rank(sweep.repo, [op for op, _ in found], cfg, revision=revision, now=now, owner=settings.owner, trusted=settings.trusted)
        for r in ranked:
            raw = raw_by_area[r.opportunity.area]
            number = raw.get("number")
            try:
                result = initiative.route(sweep.repo, r.opportunity, cfg, revision=revision, now=now, owner=settings.owner, number=number, source=sweep, trusted=settings.trusted)
            except ValueError:  # it would implement, but names no issue to implement on
                result = None
                discovery.record(sweep.repo, r.opportunity.area, revision=revision, evidence=discovery.sanitize(r.opportunity.evidence, owner=settings.owner, trusted=settings.trusted),
                                 outcome="dismissed", reason="clear work, but the finding names no issue to implement on", now=now)
            routed += 1
            target = raw.get("link")
            if result is not None and result.task is not None and isinstance(target, dict):
                initiative.link(result.task, str(target.get("repo", "")), int(target.get("number", 0)), cfg=cfg, now=now, title=str(target.get("title", "")))
        Task.objects.filter(pk=sweep.pk).update(delivered_to=ROUTED, delivered_at=now)
    return routed


def step(*, now: datetime | None = None, settings: Settings | None = None) -> None:
    """One scheduler pass over discovery: route what finished, then queue what is due. Does nothing while discovery is not configured."""
    settings = settings or load_settings()
    if not settings.repos:
        return
    now = now or timezone.now()
    if gate.watching(settings):
        gate.watch(now=now)  # a failure pauses before this pass can start new discovery, with the rollout on or off
    route_finished(settings, now=now)
    queue_due(settings, now=now)
