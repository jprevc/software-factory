"""The security Sweep in the scheduler loop: queue one repo a day, in rotation, for the local executor to sweep.

This ports `.github/workflows/security-sweep.yml`'s list job. It has its own switch, `FACTORY_SECURITY_SWEEP`, and reads none of
`FACTORY_DISCOVERY`, `FACTORY_LOCAL_ROUTES` or the rollout, so no existing setting can start a second copy of it. It is JSON:
`{"board": "owner/board", "repos": ["owner/app", ...], "skip": ["owner/other"]}`. With the variable unset, or unreadable, nothing is queued.
The repos are the App repos to visit; `skip` here and in `config/sweep.json` leaves repos out, and the Board is never swept.

A security Sweep Task has its own role and Task number, so the pitch Sweep (`discovery`, `sweeps`) neither sees nor routes it. Its findings never
come back here: the executor files them on the private Board and reports only a count, so `Task.result` holds no finding.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from .models import SchedulerControl, Task

ENV = "FACTORY_SECURITY_SWEEP"
ROLE = "security"
NUMBER = 1 << 30  # the Task number the executor's worker maps to a security Sweep (host/factory-execute); no issue has it
LANE = "routine"
PRIORITY = -10
MAX_ATTEMPTS = 3  # tries per repo per day: a Sweep that keeps failing stops, and the next due repo goes instead
RETRY_AFTER = timedelta(minutes=30)
SWEEP_CONFIG = Path(__file__).resolve().parents[2] / "config" / "sweep.json"
LIVE = [Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED, Task.Status.RUNNING]


@dataclass(frozen=True)
class Settings:
    """The Owner's opt-in: the private Board and the repos to sweep. No Board or no repos means the local security Sweep is off."""

    board: str = ""
    repos: tuple[str, ...] = ()

    @property
    def on(self) -> bool:
        """True when there is a Board to file on and something to sweep."""
        return bool(self.board and self.repos)


def _skip(config: Path) -> set[str]:
    try:
        return {str(r).lower() for r in json.loads(config.read_text()).get("skip", ())}
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def load_settings(*, raw: str | None = None, config: Path | None = None) -> Settings:
    """Reads the settings from `raw` or $FACTORY_SECURITY_SWEEP; anything missing or unreadable leaves the local security Sweep off.
    The eligible repos are the listed ones minus every `skip` (the setting's and `config/sweep.json`'s) and the Board, sorted and unique."""
    text = os.environ.get(ENV, "") if raw is None else raw
    try:
        data = json.loads(text) if text.strip() else {}
        board = str(data.get("board", "")).strip()
        left_out = {board.lower(), *(str(r).lower() for r in data.get("skip", ())), *_skip(SWEEP_CONFIG if config is None else config)}
        repos = sorted({str(r).strip() for r in data.get("repos", ()) if "/" in str(r) and str(r).strip().lower() not in left_out})
        return Settings(board, tuple(repos)) if "/" in board else Settings()
    except (ValueError, TypeError, AttributeError):
        return Settings()


def day_number(now: datetime) -> int:
    """The UTC day number the hosted rotation indexes by: `date -u +%s` divided by 86400."""
    return int(now.timestamp()) // 86400


def todays_pick(repos: tuple[str, ...], now: datetime) -> str | None:
    """The repo the rotation sweeps today: the sorted repos indexed by the day number, so each comes round within `len(repos)` days."""
    return repos[day_number(now) % len(repos)] if repos else None


def _request(day: int, attempt: int) -> str:
    return f"security:{day}:{attempt}"


def _day(task: Task) -> int:
    try:
        return int(task.request_id.split(":")[1])
    except (IndexError, ValueError):
        return -1


MANUAL = 100  # a manual trigger's attempt number starts here, so it never counts against the day's schedule or its tries


def _scheduled(task: Task) -> bool:
    return int(task.request_id.rsplit(":", 1)[-1] or 0) < MANUAL


def _tasks(*, repo: str | None = None) -> list[Task]:
    rows = Task.objects.filter(role=ROLE, number=NUMBER)
    return list(rows.filter(repo=repo) if repo else rows)


def _last_done(repo: str) -> int:
    """The day number of the repo's last finished Sweep, or -1 when it never had one."""
    return max((_day(t) for t in _tasks(repo=repo) if t.status == Task.Status.DONE), default=-1)


def _create(repo: str, day: int, attempt: int, why: str) -> Task:
    return Task.objects.create(repo=repo, number=NUMBER, request_id=_request(day, attempt), title=f"Security sweep {repo}", role=ROLE,
                               lane=LANE, priority=PRIORITY, reason=why, agent_input={})


def queue_due(settings: Settings, *, now: datetime, retry_after: timedelta = RETRY_AFTER) -> Task | None:
    """Queues at most one security Sweep: the repo the rotation names today, else the longest-unswept one. None when off, paused or nothing is due.

    - One Sweep a day, as the hosted rotation: a day that has a finished or live Sweep queues no other.
    - A missed tick costs nothing the same day: the first tick after it queues that day's repo. A whole day missed is not made up, as in the
      hosted rotation; that repo comes round again on its next turn, or sooner when it is the longest unswept and the day's pick is out of tries.
    - A failed Sweep is tried again after `retry_after`, up to MAX_ATTEMPTS a day; then the next candidate goes, so one repo's failure holds none back."""
    if not settings.on:
        return None
    with transaction.atomic():
        if SchedulerControl.objects.filter(pk=1, discovery_paused=True).exists():
            return None
        day = day_number(now)
        everything = _tasks()
        if any(t.status in LIVE for t in everything):
            return None  # one at a time, as the executor runs them; a stuck one holds the rest rather than piling up
        if any(_day(t) == day and t.status == Task.Status.DONE and _scheduled(t) for t in everything):
            return None
        pick = todays_pick(settings.repos, now)
        rest = sorted((r for r in settings.repos if r != pick), key=lambda r: (_last_done(r), r))
        for repo in [pick, *rest] if pick else []:
            failed = [t for t in _tasks(repo=repo) if _day(t) == day and t.status == Task.Status.CANCELLED and _scheduled(t)]
            if len(failed) >= MAX_ATTEMPTS:
                continue
            if failed and timezone.now() - max(t.updated_at for t in failed) < retry_after:
                return None  # waiting to retry the repo whose turn it is; the others wait with it rather than skip a retry
            return _create(repo, day, len(failed) + 1, "Scheduled security Sweep: waits behind every other lane."
                           if not failed else f"Retrying the security Sweep (attempt {len(failed) + 1}).")
    return None


def queue_now(settings: Settings, repo: str | None, *, now: datetime) -> Task | None:
    """The manual trigger (`scheduler security-sweep [REPO]`, the hosted workflow_dispatch): queues `repo`, or today's pick when none is named.
    Returns None when the setting is off, the repo is not eligible or one of its Sweeps is already live. It ignores the day's schedule and retries."""
    if not settings.on:
        return None
    repo = repo or todays_pick(settings.repos, now)
    if repo is None or repo not in settings.repos:
        return None
    with transaction.atomic():
        if any(t.status in LIVE for t in _tasks(repo=repo)):
            return None
        day, tried = day_number(now), len(_tasks(repo=repo))
        return _create(repo, day, MANUAL + tried, "Security Sweep requested by the Owner.")


def step(*, now: datetime | None = None, settings: Settings | None = None) -> None:
    """One scheduler pass over the security Sweep. Does nothing while it is not opted in."""
    settings = settings or load_settings()
    if settings.on:
        queue_due(settings, now=now or timezone.now())
