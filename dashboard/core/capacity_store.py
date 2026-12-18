"""Capacity in the database: refresh both providers, keep sanitized samples, and read them back for the dashboard and the scheduler.

The pure judgements live in `capacity`. This module only turns rows into those inputs and back.
A sample holds a fraction left and a reset time, never a payload or a credential. A failed attempt
holds a fixed reason from `REASONS`, never what the provider printed.
"""

import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from django.utils import timezone

from . import capacity
from .capacity import CapacityReading, Freshness, Method, Mode, Provider, WindowStatus
from .config import current
from .models import CapacityAttempt, CapacitySample, DisplaySettings, WorkItem
from .usage import span
from .usage_reading import parse_reading

KEEP = timedelta(days=8)
TIMEOUT_S = 150
SOURCES = {Provider.CLAUDE: "claude-haiku-probe", Provider.CODEX: "codex-rate-limits"}
PROBES = {Provider.CLAUDE: True, Provider.CODEX: False}  # a Claude reading is a tool-less call that spends capacity; Codex's is a free read
LABELS = {"five_hour": "Five-hour", "seven_day": "Weekly"}
REASONS = ("script missing", "script timed out", "no usable reading", "window missing")


def script_path(provider: Provider) -> Path:
    """Returns the reading script for the provider: both print the same one-line JSON."""
    root = Path(__file__).resolve().parents[2]
    if provider is Provider.CLAUDE:
        return Path(os.environ.get("FACTORY_USAGE_READING") or root / ".github/actions/usage-gate/usage-reading")
    return Path(os.environ.get("FACTORY_CODEX_READING") or root / "host/codex-reading")


def run_script(provider: Provider) -> str | None:
    """Returns the script's output, or None when it could not run or timed out."""
    try:
        return subprocess.run([str(script_path(provider))], capture_output=True, text=True, timeout=TIMEOUT_S).stdout
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        return None


def _when(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _remaining(window: Any) -> tuple[float | None, datetime | None]:
    """A window's fraction left (used is 0 to 1) and reset time; (None, None) when it has no usable number."""
    if not isinstance(window, dict):
        return None, None
    used = window.get("utilization")
    if isinstance(used, bool) or not isinstance(used, int | float):
        return None, None
    return 1 - max(0.0, min(1.0, float(used))), _when(window.get("resets_at") or window.get("resetsAt"))


def refresh(provider: Provider, *, now: datetime | None = None, runner: Callable[[Provider], str | None] = run_script) -> CapacityAttempt:
    """Takes one reading of the provider, stores the attempt and one sample per applicable window, and returns the attempt.

    A window the provider left out is stored as a failed sample, so it blocks dispatch instead of passing as spare capacity.
    """
    now = now or timezone.now()
    output = runner(provider)
    parsed = parse_reading(output) if output is not None else None
    if parsed is None:
        reason = REASONS[0] if output is None else REASONS[2]
        attempt = CapacityAttempt.objects.create(provider=provider, at=now, ok=False, source=SOURCES[provider], probe=PROBES[provider], error=reason)
        CapacitySample.objects.bulk_create(
            CapacitySample(attempt=attempt, provider=provider, window=w, observed_at=now, source=SOURCES[provider], method=Method.REPORTED, error=reason) for w in capacity.WINDOWS
        )
        return attempt
    taken_at, windows = parsed
    values = {w: _remaining(windows.get(w)) for w in capacity.WINDOWS}
    ok = all(remaining is not None for remaining, _ in values.values())
    attempt = CapacityAttempt.objects.create(provider=provider, at=now, ok=ok, source=SOURCES[provider], probe=PROBES[provider], error="" if ok else REASONS[3])
    CapacitySample.objects.bulk_create(
        CapacitySample(
            attempt=attempt, provider=provider, window=w, observed_at=taken_at, remaining=remaining, resets_at=resets_at,
            source=SOURCES[provider], method=Method.REPORTED, error="" if remaining is not None else REASONS[3],
        )
        for w, (remaining, resets_at) in values.items()
    )
    return attempt


def prune(*, now: datetime | None = None) -> None:
    """Drops attempts (and their samples) older than KEEP."""
    CapacityAttempt.objects.filter(at__lt=(now or timezone.now()) - KEEP).delete()


def fresh_after(provider: Provider, *, cfg: DisplaySettings | None = None) -> timedelta:
    """Returns how old the provider's reading may be: set per source on the Config tab."""
    cfg = cfg or current()
    return timedelta(minutes=cfg.claude_fresh_minutes if provider is Provider.CLAUDE else cfg.codex_fresh_minutes)


def _reading(sample: CapacitySample) -> CapacityReading:
    return CapacityReading(
        Provider(sample.provider), sample.window, sample.remaining, sample.source, sample.observed_at, Method(sample.method), sample.error or None, sample.resets_at
    )


def readings(provider: Provider) -> list[CapacityReading]:
    """Returns the newest sample of each window of the provider, which is all the judgement looks at."""
    out = []
    for window in capacity.WINDOWS:
        sample = CapacitySample.objects.filter(provider=provider, window=window).order_by("-observed_at", "-id").first()
        if sample:
            out.append(_reading(sample))
    return out


def private_repos() -> set[str]:
    """Repos the Owner marked private in FACTORY_PRIVATE_REPOS; every other repo is treated as public, which is the safe side."""
    return {r.strip() for r in os.environ.get("FACTORY_PRIVATE_REPOS", "").split(",") if r.strip()}


def eligibility(provider: Provider, *, public: bool, mode: Mode, now: datetime) -> capacity.ProviderEligibility:
    """Returns whether the provider can serve a repository in the mode, judged on the stored readings."""
    return capacity.provider_eligibility(provider, public=public, mode=mode, readings=readings(provider), now=now, stale_after=fresh_after(provider))


def dispatch_blockers(now: datetime) -> list[str]:
    """Returns why unattended Claude work may not start now: empty when every applicable window has a fresh reading."""
    result = eligibility(Provider.CLAUDE, public=False, mode=Mode.UNATTENDED, now=now)
    return [f"capacity: Claude {reason}" for reason in result.reasons]


@dataclass(frozen=True)
class WindowRow:
    """One window as the Owner sees it."""

    label: str
    freshness: str
    usable: bool
    left_pct: int | None
    source: str
    method: str
    age: str
    resets_in: str
    error: str
    history: str  # the last reliable value, shown only when the current evidence is unusable


@dataclass(frozen=True)
class ProviderPanel:
    """One provider's block: its windows, how often refreshes succeed, and whether the gap warning is up."""

    name: str
    windows: list[WindowRow]
    availability: str
    misses: int
    gap: bool
    last_failure: str
    eligibility: list[tuple[str, str, bool, str]]  # repo, mode, eligible, reasons


def _history(provider: Provider, window: str, now: datetime) -> str:
    sample = CapacitySample.objects.filter(provider=provider, window=window, remaining__isnull=False).order_by("-observed_at", "-id").first()
    if sample is None:
        return ""
    return f"last reliable {round(sample.remaining * 100)} % left, {span(now - sample.observed_at)} ago (history, not usable)"  # type: ignore[operator]


def _row(provider: Provider, status: WindowStatus, now: datetime) -> WindowRow:
    resets_in = ""
    if status.resets_at is not None and status.resets_at > now:
        resets_in = span(status.resets_at - now)
    return WindowRow(
        LABELS[status.window], status.freshness.value, status.usable, round(status.remaining * 100) if status.remaining is not None else None,
        status.source or "–", status.method.value if status.method else "–", span(status.age) if status.age is not None else "–", resets_in,
        status.error or "", "" if status.usable else _history(provider, status.window, now),
    )


def panels(now: datetime, *, repos: list[str] | None = None) -> list[ProviderPanel]:
    """Returns each provider's block for the Now tab, built only from stored attempts and samples."""
    cfg = current()
    names = repos if repos is not None else sorted(WorkItem.objects.values_list("repo", flat=True).distinct())
    private = private_repos()
    since = now - KEEP
    out = []
    for provider in Provider:
        attempts = [capacity.RefreshAttempt(provider, a.at, a.ok) for a in CapacityAttempt.objects.filter(provider=provider, at__gte=since)]
        avail = next(iter(capacity.refresh_availability(attempts, gap_after=cfg.capacity_gap_after)), None)
        failed = CapacityAttempt.objects.filter(provider=provider, ok=False).first()
        rows = []
        statuses = eligibility(provider, public=False, mode=Mode.INTERACTIVE, now=now).windows
        for repo in names:
            for mode in Mode:
                result = eligibility(provider, public=repo not in private, mode=mode, now=now)
                rows.append((repo, mode.value, result.eligible, "; ".join(result.reasons)))
        out.append(
            ProviderPanel(
                provider.value.capitalize(), [_row(provider, s, now) for s in statuses],
                f"{round(avail.rate * 100)} % of {avail.attempts} refreshes" if avail and avail.rate is not None else "no refresh yet",
                avail.consecutive_failures if avail else 0, bool(avail and avail.gap),
                f"{failed.error} · {span(now - failed.at)} ago" if failed and (avail is None or avail.consecutive_failures) else "", rows,
            )
        )
    return out


__all__ = ["Freshness", "dispatch_blockers", "eligibility", "panels", "prune", "refresh"]
