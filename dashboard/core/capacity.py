"""Whether a provider can serve a repository in a mode, and how far its capacity readings can be trusted.

Pure functions over plain values: no database, no clock, no network. A reading that is missing,
stale or failed never becomes zero and never counts as usable capacity.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

STALE_AFTER = timedelta(minutes=15)
GAP_AFTER = 3  # consecutive failed refreshes before a gap is persistent
WINDOWS = ("five_hour", "seven_day")  # the windows that apply to both subscriptions


class Provider(StrEnum):
    """A subscription the factory can draw on."""

    CLAUDE = "claude"
    CODEX = "codex"


class Mode(StrEnum):
    """Who is at the keyboard: the Owner (interactive) or nobody (unattended)."""

    INTERACTIVE = "interactive"
    UNATTENDED = "unattended"


class Method(StrEnum):
    """Whether the provider reported the number or the factory estimated it."""

    REPORTED = "reported"
    ESTIMATED = "estimated"


class Freshness(StrEnum):
    """How far a window's reading can be trusted."""

    FRESH = "fresh"
    STALE = "stale"
    MISSING = "missing"
    FAILED = "failed"


@dataclass(frozen=True)
class CapacityReading:
    """One window's capacity reading: what was left, where it came from and when."""

    provider: Provider
    window: str
    remaining: (
        float | None
    )  # fraction of the window left, 0 to 1; None when the collection failed
    source: str
    observed_at: datetime
    method: Method
    error: str | None = None
    resets_at: datetime | None = None  # when the provider says the window empties; None when it did not say


@dataclass(frozen=True)
class WindowStatus:
    """What the display shows for one window: its reading's provenance and whether it is usable."""

    window: str
    freshness: Freshness
    usable: bool
    remaining: float | None  # only set when usable, so a bad reading can't read as zero
    source: str
    age: timedelta | None
    method: Method | None
    error: str | None
    resets_at: datetime | None = None


@dataclass(frozen=True)
class ProviderEligibility:
    """Whether a provider can serve a repository in a mode, with the reasons when it cannot."""

    eligible: bool
    reasons: list[str]
    windows: list[WindowStatus]


def window_status_from_readings(
    provider: Provider,
    window: str,
    readings: Iterable[CapacityReading],
    now: datetime,
    *,
    stale_after: timedelta = STALE_AFTER,
) -> WindowStatus:
    """Returns the newest reading of the window, judged fresh, stale, failed or missing."""
    provider_window_readings = [
        reading
        for reading in readings
        if reading.provider == provider and reading.window == window
    ]
    if not provider_window_readings:
        return WindowStatus(
            window, Freshness.MISSING, False, None, "", None, None, None
        )
    newest = max(provider_window_readings, key=lambda reading: reading.observed_at)
    age = max(timedelta(0), now - newest.observed_at)
    if newest.error is not None or newest.remaining is None:
        return WindowStatus(
            window,
            Freshness.FAILED,
            False,
            None,
            newest.source,
            age,
            newest.method,
            newest.error or "no value",
            newest.resets_at,
        )
    if age > stale_after or (newest.resets_at is not None and newest.resets_at <= now):
        # A reading taken before its window reset no longer describes the window.
        return WindowStatus(
            window,
            Freshness.STALE,
            False,
            None,
            newest.source,
            age,
            newest.method,
            None,
            newest.resets_at,
        )
    return WindowStatus(
        window,
        Freshness.FRESH,
        True,
        newest.remaining,
        newest.source,
        age,
        newest.method,
        None,
        newest.resets_at,
    )


def access_denial(provider: Provider, *, public: bool, mode: Mode) -> str | None:
    """Returns why the provider may not serve a repository in the mode whatever its capacity, or None when access is allowed.

    No provider is refused for a repository's visibility: unattended Codex serves public repos as it does private ones (ADR 0027).
    The seam stays so a future access rule has one place to live.
    """
    del provider, public, mode
    return None


def provider_eligibility(
    provider: Provider,
    *,
    public: bool,
    mode: Mode,
    readings: Iterable[CapacityReading],
    now: datetime,
    stale_after: timedelta = STALE_AFTER,
) -> ProviderEligibility:
    """Returns whether the provider can serve the repository in the mode.

    Every applicable window needs a fresh reading.
    Paid API usage is never a substitute, so there is no fallback to weigh.
    """
    reading_list = list(readings)
    statuses = [
        window_status_from_readings(
            provider, window, reading_list, now, stale_after=stale_after
        )
        for window in WINDOWS
    ]
    denial = access_denial(provider, public=public, mode=mode)
    reasons = [denial] if denial else []
    reasons += [
        f"{status.window} reading is {status.freshness}"
        for status in statuses
        if not status.usable
    ]
    return ProviderEligibility(not reasons, reasons, statuses)


@dataclass(frozen=True)
class RefreshAttempt:
    """One attempt to take a reading, made by the refresh timer whether or not a task waits."""

    provider: Provider
    at: datetime
    ok: bool


@dataclass(frozen=True)
class RefreshAvailability:
    """How often a provider's refreshes succeed, and whether it has a persistent gap."""

    provider: Provider
    attempts: int
    successes: int
    rate: float | None  # None before the first attempt
    consecutive_failures: int
    gap: bool  # warn: the newest GAP_AFTER or more attempts all failed


def refresh_availability(
    refreshes: Iterable[RefreshAttempt], *, gap_after: int = GAP_AFTER
) -> list[RefreshAvailability]:
    """Returns each provider's fresh-reading availability. A success ends a gap, so recovery clears the warning."""
    refreshes_by_provider: dict[Provider, list[RefreshAttempt]] = defaultdict(list)
    for attempt in refreshes:
        refreshes_by_provider[attempt.provider].append(attempt)
    availabilities = []
    for provider, provider_refreshes in refreshes_by_provider.items():
        provider_refreshes.sort(key=lambda attempt: attempt.at)
        failure_streak = 0
        for attempt in reversed(provider_refreshes):
            if attempt.ok:
                break
            failure_streak += 1
        successes = sum(attempt.ok for attempt in provider_refreshes)
        availabilities.append(
            RefreshAvailability(
                provider,
                len(provider_refreshes),
                successes,
                successes / len(provider_refreshes),
                failure_streak,
                failure_streak >= gap_after,
            )
        )
    return availabilities


@dataclass(frozen=True)
class CapacityUse:
    """Capacity spent: by a task, or by the factory's own reading probe."""

    provider: Provider
    amount: float
    task: str | None  # None for a probe


@dataclass(frozen=True)
class AccountSpend:
    """A provider's account usage, with the probe's share kept apart from the tasks'."""

    provider: Provider
    tasks: float
    probes: float

    @property
    def total(self) -> float:
        """The account's whole use: each amount counted once."""
        return self.tasks + self.probes


def account_spend(uses: Sequence[CapacityUse]) -> list[AccountSpend]:
    """Returns per-provider account usage, split so a probe is never attributed to a task."""
    tasks: dict[Provider, float] = defaultdict(float)
    probes: dict[Provider, float] = defaultdict(float)
    for use in uses:
        (probes if use.task is None else tasks)[use.provider] += use.amount
    return [
        AccountSpend(p, tasks[p], probes[p]) for p in sorted(set(tasks) | set(probes))
    ]
