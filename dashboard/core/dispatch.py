"""Whether one queued Task may start now, and on which profile: the scheduling decision as pure functions.

A decision weighs three things together: the profile (role tiers, Automatic or Fixed), the provider's capacity (every window must
cover the attempt plus the interactive reserve after what is already reserved) and the local machine (a free slot, CPU, memory and
disk headroom). No database, clock or network here: the caller passes readings in and stores the outcome. A missing, stale or
failed reading is a blocker and never counts as spare capacity.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from . import capacity
from .capacity import Mode, Provider, WindowStatus
from .policy import TIERS

DEFAULT_PROVIDER = Provider.CLAUDE  # a Fixed request that names no profile means the intended tier on this provider
CHECK_EVERY = timedelta(seconds=60)  # when nothing says sooner, a blocked Task is looked at again after this long
TOLERANCE = 1e-9  # an exact fit must pass despite float rounding
LANES = ("urgent", "feedback", "work", "routine")  # urgent incidents and security, active PR work, implementation and triage, the rest
PROMOTION_FLOOR = LANES.index("work")  # waiting promotes routine work this far and no further: it never overtakes urgent or PR work


@dataclass(frozen=True)
class Profile:
    """A provider, model tier and reasoning configuration fixed together; its name is `<provider>-<tier>`."""

    provider: Provider
    tier: str

    @property
    def name(self) -> str:
        """Returns the profile's name, such as "claude-expert"."""
        return f"{self.provider.value}-{self.tier}"


PROFILES = tuple(Profile(provider, tier) for tier in reversed(TIERS) for provider in Provider)


class Outcome(StrEnum):
    """What a decision says to do with the Task."""

    DISPATCH = "dispatch"
    QUEUED = "queued"
    REJECTED = "rejected"


class BlockerKind(StrEnum):
    """What holds a Task back, in the order the Owner is shown them: the first is primary."""

    POLICY = "policy"
    SLOT = "slot"
    CAPACITY = "capacity"
    CPU = "cpu"
    MEMORY = "memory"
    DISK = "disk"


@dataclass(frozen=True)
class Blocker:
    """One reason the Task cannot start, and when that could change."""

    kind: BlockerKind
    text: str
    next_check_at: datetime | None = None


@dataclass(frozen=True)
class Request:
    """What the Task asks for, from its effective settings."""

    mode: str  # "automatic" or "fixed"
    profile: str  # a profile name, or "default"
    preferred_tier: str  # already raised to the minimum
    minimum_tier: str
    public: bool
    cost: float  # the estimated attempt, as a fraction of each window


@dataclass(frozen=True)
class Reserve:
    """The interactive reserve and what is already promised to other Tasks."""

    fraction: float
    reserved: dict[Provider, float]  # per provider: what outstanding reservations hold in each window


@dataclass(frozen=True)
class LocalState:
    """The machine as the decision saw it: slots and free headroom, None for a reading that could not be taken."""

    running: int
    slots: int
    cpu_free: float | None
    memory_free: float | None
    disk_free: float | None


@dataclass(frozen=True)
class LocalLimits:
    """How much of each resource must stay free for a Task to start."""

    cpu_free: float
    memory_free: float
    disk_free: float


@dataclass(frozen=True)
class LocalVerdict:
    """What the machine blocks, and the readings behind that."""

    blockers: list[Blocker]
    evidence: list[str]


@dataclass(frozen=True)
class Decision:
    """The outcome for one Task with every check behind it, kept as it stood at decision time."""

    outcome: Outcome
    profile: Profile | None
    blockers: list[Blocker]
    evidence: list[str]
    next_check_at: datetime | None
    window_cost: float = 0.0  # what to reserve in each window of the chosen provider

    @property
    def primary(self) -> Blocker | None:
        """Returns the first blocker, the one the Owner sees as the reason, or None when the Task may start."""
        return self.blockers[0] if self.blockers else None

    @property
    def secondary(self) -> list[Blocker]:
        """Returns the blockers after the first: also in the way, but not the reason shown first."""
        return self.blockers[1:]


@dataclass(frozen=True)
class _Fit:
    """How one provider's windows stand against the Task's cost: whether all fit, why not, and the least headroom left."""

    provider: Provider
    fits: bool
    headroom: float
    blockers: list[Blocker]
    evidence: list[str]


def percent(fraction: float) -> str:
    """Returns the fraction as a whole-number percentage, such as "15 %"."""
    return f"{round(fraction * 100)} %"


def fit_provider(provider: Provider, statuses: Sequence[WindowStatus], *, reserved: float, cost: float, reserve: float, now: datetime) -> _Fit:
    """Returns whether every window has fresh capacity left, after reservations, for the attempt and the reserve; an exact fit passes."""
    needed = cost + reserve
    blockers, evidence, headrooms = [], [], []
    if not statuses:  # a provider with no windows at all has nothing to cover the attempt
        text = f"{provider.value} has no capacity reading"
        return _Fit(provider, False, 0.0, [Blocker(BlockerKind.CAPACITY, text, now + CHECK_EVERY)], [f"{text}; never counted as spare capacity"])
    for status in statuses:
        label = f"{provider.value} {status.window}"
        if not status.usable or status.remaining is None:
            age = f", last read {int(status.age.total_seconds() // 60)} min ago" if status.age is not None else ""
            blockers.append(Blocker(BlockerKind.CAPACITY, f"{label} reading is {status.freshness.value}", now + CHECK_EVERY))
            evidence.append(f"{label}: {status.freshness.value}{age}; never counted as spare capacity")
            continue
        left = status.remaining - reserved
        headrooms.append(left - needed)
        verdict = "fits" if left - needed >= -TOLERANCE else "short"
        evidence.append(
            f"{label}: {percent(status.remaining)} left - {percent(reserved)} reserved = {percent(left)}; "
            f"needs {percent(cost)} attempt + {percent(reserve)} reserve = {percent(needed)}: {verdict}"
        )
        if verdict == "short":
            resets = status.resets_at if status.resets_at is not None and status.resets_at > now else None
            blockers.append(Blocker(BlockerKind.CAPACITY, f"{label} has {percent(left)} free after reservations, needs {percent(needed)}", resets or now + CHECK_EVERY))
    return _Fit(provider, not blockers, min(headrooms, default=0.0), blockers, evidence)


def judge_local(state: LocalState, limits: LocalLimits, *, now: datetime) -> LocalVerdict:
    """Returns what the machine blocks (slot, then CPU, memory and disk) and the readings it judged, for the decision's evidence."""
    blockers, evidence = [], []
    taken = f"{state.running} of {state.slots} execution slot{'s' if state.slots != 1 else ''} in use"
    evidence.append(f"slots: {taken}")
    if state.running >= state.slots:
        blockers.append(Blocker(BlockerKind.SLOT, f"every execution slot is taken ({taken})", now + CHECK_EVERY))
    for kind, label, free, least in (
        (BlockerKind.CPU, "cpu", state.cpu_free, limits.cpu_free),
        (BlockerKind.MEMORY, "memory", state.memory_free, limits.memory_free),
        (BlockerKind.DISK, "disk", state.disk_free, limits.disk_free),
    ):
        if free is None:
            blockers.append(Blocker(kind, f"{label} headroom could not be read", now + CHECK_EVERY))
            evidence.append(f"{label}: no reading; never counted as headroom")
        elif free < least - TOLERANCE:
            blockers.append(Blocker(kind, f"{label} is {percent(free)} free, needs {percent(least)}", now + CHECK_EVERY))
            evidence.append(f"{label}: {percent(free)} free, needs {percent(least)}: short")
        else:
            evidence.append(f"{label}: {percent(free)} free, needs {percent(least)}: ok")
    return LocalVerdict(blockers, evidence)


def candidates(request: Request) -> tuple[list[Profile], str | None]:
    """Returns the profiles the request may run on, best first, or why it is rejected.

    Automatic starts at the intended tier and steps down only as far as the minimum. Fixed has exactly the profile it names.
    """
    floor = TIERS.index(request.minimum_tier)
    if request.mode == "fixed":
        name = request.profile if request.profile != "default" else f"{DEFAULT_PROVIDER.value}-{request.preferred_tier}"
        profile = next((p for p in PROFILES if p.name == name), None)
        if profile is None:
            return [], f"profile {name!r} is not one this factory knows"
        if TIERS.index(profile.tier) < floor:
            return [], f"{profile.name} is below this Task's minimum tier ({request.minimum_tier})"
        return [profile], None
    top = TIERS.index(request.preferred_tier)
    return [p for p in PROFILES if floor <= TIERS.index(p.tier) <= top], None


def decide(
    request: Request,
    statuses: dict[Provider, list[WindowStatus]],
    reserve: Reserve,
    local: LocalVerdict,
    *,
    now: datetime,
) -> Decision:
    """Returns the decision for one Task: the profile to start on, or what keeps it queued, or why it is rejected.

    Capacity and the local machine are judged together, so a Task that fits one but not the other shows both blockers.
    """
    options, rejection = candidates(request)
    if rejection:
        return Decision(Outcome.REJECTED, None, [Blocker(BlockerKind.POLICY, rejection)], [rejection], None)
    allowed, policy_blockers = [], []
    for profile in options:
        denial = capacity.access_denial(profile.provider, public=request.public, mode=Mode.UNATTENDED)
        if denial:
            policy_blockers.append(Blocker(BlockerKind.POLICY, f"{profile.name}: {denial}"))
        else:
            allowed.append(profile)
    if not allowed:
        reasons = [b.text for b in policy_blockers]
        return Decision(Outcome.REJECTED, None, policy_blockers, reasons, None)
    fits = {
        provider: fit_provider(provider, statuses.get(provider, []), reserved=reserve.reserved.get(provider, 0.0), cost=request.cost, reserve=reserve.fraction, now=now)
        for provider in dict.fromkeys(p.provider for p in allowed)
    }
    evidence = [line for fit in fits.values() for line in fit.evidence] + local.evidence
    chosen = None
    for tier in dict.fromkeys(p.tier for p in allowed):  # best tier first: a step down happens only when nothing at the tier fits
        usable = [p for p in allowed if p.tier == tier and fits[p.provider].fits]
        if usable:
            chosen = max(usable, key=lambda p: fits[p.provider].headroom)  # the first of equals keeps the catalogue order
            break
    blockers = list(local.blockers)
    if chosen is None:
        blockers += [b for fit in fits.values() for b in fit.blockers]
    blockers.sort(key=lambda blocker: list(BlockerKind).index(blocker.kind))
    if blockers:
        waits = [b.next_check_at for b in blockers if b.next_check_at is not None]
        return Decision(Outcome.QUEUED, None, blockers, evidence, min(waits) if waits else now + CHECK_EVERY)
    assert chosen is not None
    note = f"chose {chosen.name}" + ("" if chosen.tier == allowed[0].tier else f" after stepping down from {allowed[0].tier}")
    return Decision(Outcome.DISPATCH, chosen, [], [*evidence, note], None, window_cost=request.cost)


def aged_lane(lane: str, waited: timedelta, aging: timedelta) -> int:
    """Returns the lane index after waiting promotes it one lane per `aging`, never past the promotion floor."""
    index = LANES.index(lane)
    if index <= PROMOTION_FLOOR:
        return index
    return max(PROMOTION_FLOOR, index - int(waited / aging))


def queue_key(lane: str, *, owner_override: bool, priority: int, created_at: datetime, task_id: int, now: datetime, aging: timedelta) -> tuple[int, int, int, datetime, int]:
    """Returns the sort key of a queued Task: Owner override, then its (aged) lane, then higher priority, then oldest first."""
    return (0 if owner_override else 1, aged_lane(lane, now - created_at, aging), -priority, created_at, task_id)
