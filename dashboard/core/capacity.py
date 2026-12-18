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
class Reading:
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


@dataclass(frozen=True)
class Eligibility:
    """Whether a provider can serve a repository in a mode, with the reasons when it cannot."""

    eligible: bool
    reasons: list[str]
    windows: list[WindowStatus]


def window_status(
    provider: Provider,
    window: str,
    readings: Iterable[Reading],
    now: datetime,
    *,
    stale_after: timedelta = STALE_AFTER,
) -> WindowStatus:
    """Returns the newest reading of the window, judged fresh, stale, failed or missing."""
    mine = [r for r in readings if r.provider == provider and r.window == window]
    if not mine:
        return WindowStatus(
            window, Freshness.MISSING, False, None, "", None, None, None
        )
    r = max(mine, key=lambda r: r.observed_at)
    age = max(timedelta(0), now - r.observed_at)
    if r.error is not None or r.remaining is None:
        return WindowStatus(
            window,
            Freshness.FAILED,
            False,
            None,
            r.source,
            age,
            r.method,
            r.error or "no value",
        )
    if age > stale_after:
        return WindowStatus(
            window, Freshness.STALE, False, None, r.source, age, r.method, None
        )
    return WindowStatus(
        window, Freshness.FRESH, True, r.remaining, r.source, age, r.method, None
    )


def eligibility(
    provider: Provider,
    *,
    public: bool,
    mode: Mode,
    readings: Iterable[Reading],
    now: datetime,
    stale_after: timedelta = STALE_AFTER,
) -> Eligibility:
    """Returns whether the provider can serve the repository in the mode.

    Public Codex work stays interactive. Every applicable window needs a fresh reading.
    Paid API usage is never a substitute, so there is no fallback to weigh.
    """
    taken = list(readings)
    statuses = [
        window_status(provider, w, taken, now, stale_after=stale_after) for w in WINDOWS
    ]
    reasons = []
    if provider is Provider.CODEX and public and mode is Mode.UNATTENDED:
        reasons.append("public Codex work stays interactive")
    reasons += [
        f"{s.window} reading is {s.freshness}" for s in statuses if not s.usable
    ]
    return Eligibility(not reasons, reasons, statuses)


@dataclass(frozen=True)
class Refresh:
    """One attempt to take a reading, made by the refresh timer whether or not a task waits."""

    provider: Provider
    at: datetime
    ok: bool


@dataclass(frozen=True)
class Availability:
    """How often a provider's refreshes succeed, and whether it has a persistent gap."""

    provider: Provider
    attempts: int
    successes: int
    rate: float | None  # None before the first attempt
    consecutive_failures: int
    gap: bool  # warn: the newest GAP_AFTER or more attempts all failed


def availability(
    refreshes: Iterable[Refresh], *, gap_after: int = GAP_AFTER
) -> list[Availability]:
    """Returns each provider's fresh-reading availability. A success ends a gap, so recovery clears the warning."""
    by: dict[Provider, list[Refresh]] = defaultdict(list)
    for r in refreshes:
        by[r.provider].append(r)
    out = []
    for provider, rows in by.items():
        rows.sort(key=lambda r: r.at)
        run = 0
        for r in reversed(rows):
            if r.ok:
                break
            run += 1
        ok = sum(r.ok for r in rows)
        out.append(
            Availability(provider, len(rows), ok, ok / len(rows), run, run >= gap_after)
        )
    return out


@dataclass(frozen=True)
class Use:
    """Capacity spent: by a task, or by the factory's own reading probe."""

    provider: Provider
    amount: float
    task: str | None  # None for a probe


@dataclass(frozen=True)
class Spend:
    """A provider's account usage, with the probe's share kept apart from the tasks'."""

    provider: Provider
    tasks: float
    probes: float

    @property
    def total(self) -> float:
        """The account's whole use: each amount counted once."""
        return self.tasks + self.probes


def spend(uses: Sequence[Use]) -> list[Spend]:
    """Returns per-provider account usage, split so a probe is never attributed to a task."""
    tasks: dict[Provider, float] = defaultdict(float)
    probes: dict[Provider, float] = defaultdict(float)
    for u in uses:
        (probes if u.task is None else tasks)[u.provider] += u.amount
    return [Spend(p, tasks[p], probes[p]) for p in sorted(set(tasks) | set(probes))]
