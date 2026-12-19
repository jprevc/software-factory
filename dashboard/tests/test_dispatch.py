from datetime import UTC, datetime, timedelta

from core import dispatch
from core.capacity import Freshness, Method, Provider, WindowStatus
from core.dispatch import BlockerKind, Outcome

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
ROOMY = dispatch.LocalLimits(0.2, 0.2, 0.15)


def window(name: str, remaining: float | None, *, freshness: Freshness = Freshness.FRESH, resets_at: datetime | None = None) -> WindowStatus:
    usable = freshness is Freshness.FRESH
    return WindowStatus(name, freshness, usable, remaining if usable else None, "probe", timedelta(minutes=2), Method.REPORTED, None, resets_at)


def both_windows(remaining: float, **fields: object) -> list[WindowStatus]:
    return [window("five_hour", remaining, **fields), window("seven_day", remaining, **fields)]  # type: ignore[arg-type]


def request(**fields: object) -> dispatch.Request:
    defaults: dict[str, object] = {"mode": "automatic", "profile": "default", "preferred_tier": "expert", "minimum_tier": "advanced", "public": False, "cost": 0.05}
    return dispatch.Request(**(defaults | fields))  # type: ignore[arg-type]


def machine(*, running: int = 0, slots: int = 1, cpu: float | None = 0.9, memory: float | None = 0.9, disk: float | None = 0.9) -> dispatch.LocalVerdict:
    return dispatch.judge_local(dispatch.LocalState(running, slots, cpu, memory, disk), ROOMY, now=NOW)


def decide(task_request: dispatch.Request, *, claude: list[WindowStatus] | None = None, codex: list[WindowStatus] | None = None, reserved: float = 0.0, local: dispatch.LocalVerdict | None = None) -> dispatch.Decision:
    statuses = {Provider.CLAUDE: claude if claude is not None else both_windows(0.9), Provider.CODEX: codex if codex is not None else []}
    reserve = dispatch.Reserve(0.15, {Provider.CLAUDE: reserved})
    return dispatch.decide(task_request, statuses, reserve, local or machine(), now=NOW)


def test_a_window_with_exactly_the_attempt_plus_the_reserve_left_passes() -> None:
    decision = decide(request(), claude=both_windows(0.5), reserved=0.30)  # 0.50 - 0.30 = 0.20 = 0.05 + 0.15
    assert decision.outcome is Outcome.DISPATCH and decision.profile is not None and decision.profile.name == "claude-expert"


def test_one_percent_short_of_the_fit_queues_with_the_shortfall_as_the_reason() -> None:
    decision = decide(request(), claude=both_windows(0.5), reserved=0.31)
    assert decision.outcome is Outcome.QUEUED and decision.primary is not None
    assert decision.primary.kind is BlockerKind.CAPACITY and "19 % free after reservations, needs 20 %" in decision.primary.text


def test_every_window_must_fit_not_just_the_best_one() -> None:
    decision = decide(request(), claude=[window("five_hour", 0.9), window("seven_day", 0.1)])
    assert decision.outcome is Outcome.QUEUED and "seven_day" in decision.blockers[0].text


def test_a_stale_failed_or_missing_window_queues_automatic_and_fixed_alike() -> None:
    for freshness in (Freshness.STALE, Freshness.FAILED, Freshness.MISSING):
        claude = [window("five_hour", 0.9), window("seven_day", None, freshness=freshness)]
        for task_request in (request(), request(mode="fixed", profile="claude-expert")):
            decision = decide(task_request, claude=claude)
            assert decision.outcome is Outcome.QUEUED and f"reading is {freshness.value}" in decision.blockers[0].text
            assert decision.profile is None


def test_automatic_prefers_the_intended_tier_and_the_provider_with_more_headroom() -> None:
    decision = decide(request(), claude=both_windows(0.5), codex=both_windows(0.8))
    assert decision.profile is not None and decision.profile.name == "codex-expert"


def test_automatic_switches_provider_when_the_first_is_short_and_waits_when_none_fits() -> None:
    switched = decide(request(), claude=both_windows(0.1), codex=both_windows(0.8))
    assert switched.profile is not None and switched.profile.name == "codex-expert"
    waiting = decide(request(minimum_tier="expert"), claude=both_windows(0.1), codex=both_windows(0.1))
    assert waiting.outcome is Outcome.QUEUED and len(waiting.blockers) == 4  # both providers, both windows


def test_automatic_never_goes_below_the_minimum_unless_the_minimum_was_lowered() -> None:
    held, _ = dispatch.candidates(request(preferred_tier="expert", minimum_tier="advanced"))
    assert {profile.tier for profile in held} == {"expert", "advanced"}
    planning, _ = dispatch.candidates(request(preferred_tier="expert", minimum_tier="expert"))
    assert {profile.tier for profile in planning} == {"expert"}
    lowered, _ = dispatch.candidates(request(preferred_tier="expert", minimum_tier="standard"))
    assert {profile.tier for profile in lowered} == {"expert", "advanced", "standard"}


def test_fixed_waits_for_its_own_profile_even_when_another_has_room() -> None:
    decision = decide(request(mode="fixed", profile="claude-expert"), claude=both_windows(0.1), codex=both_windows(0.9))
    assert decision.outcome is Outcome.QUEUED and decision.profile is None


def test_fixed_below_the_minimum_or_unknown_is_rejected_with_a_reason() -> None:
    below = decide(request(mode="fixed", profile="claude-standard"))
    assert below.outcome is Outcome.REJECTED and "below this Task's minimum tier" in below.blockers[0].text
    unknown = decide(request(mode="fixed", profile="gpt-9"))
    assert unknown.outcome is Outcome.REJECTED and "not one this factory knows" in unknown.blockers[0].text


def test_public_codex_work_is_dispatched_unattended() -> None:
    decision = decide(request(mode="fixed", profile="codex-expert", public=True), codex=both_windows(0.9))
    assert decision.outcome is not Outcome.REJECTED and decision.profile is not None and decision.profile.name == "codex-expert"
    automatic = decide(request(public=True), claude=both_windows(0.1), codex=both_windows(0.9))
    assert automatic.profile is not None and automatic.profile.provider.value == "codex"  # Claude is short, so Codex takes it


def test_each_local_constraint_blocks_and_the_slot_is_primary() -> None:
    assert machine().blockers == []
    for tight, kind in ((machine(cpu=0.05), BlockerKind.CPU), (machine(memory=0.05), BlockerKind.MEMORY), (machine(disk=0.05), BlockerKind.DISK)):
        decision = decide(request(), local=tight)
        assert decision.outcome is Outcome.QUEUED and [blocker.kind for blocker in decision.blockers] == [kind]
    busy = decide(request(), local=machine(running=1, cpu=0.05, memory=None))
    assert [b.kind for b in busy.blockers] == [BlockerKind.SLOT, BlockerKind.CPU, BlockerKind.MEMORY]
    assert busy.primary is not None and busy.primary.kind is BlockerKind.SLOT and len(busy.secondary) == 2
    assert any("no reading; never counted as headroom" in line for line in busy.evidence)


def test_a_second_slot_lets_a_second_task_start() -> None:
    assert decide(request(), local=machine(running=1, slots=2)).outcome is Outcome.DISPATCH


def test_the_next_check_is_the_window_reset_when_the_provider_gave_one() -> None:
    reset = NOW + timedelta(minutes=40)
    decision = decide(request(), claude=both_windows(0.1, resets_at=reset), codex=both_windows(0.1, resets_at=reset))
    assert decision.next_check_at == reset
    assert decide(request(), local=machine(cpu=0.0)).next_check_at == NOW + dispatch.CHECK_EVERY


def test_the_evidence_names_every_check_as_read() -> None:
    decision = decide(request(), claude=both_windows(0.5), reserved=0.1)
    assert "claude five_hour: 50 % left - 10 % reserved = 40 %; needs 5 % attempt + 15 % reserve = 20 %: fits" in decision.evidence
    assert "slots: 0 of 1 execution slot in use" in decision.evidence


def queue_key(lane: str, *, owner_override: bool = False, priority: int = 0, waited_hours: int = 0, task_id: int = 1) -> tuple[int, int, int, datetime, int]:
    return dispatch.queue_key(lane, owner_override=owner_override, priority=priority, created_at=NOW - timedelta(hours=waited_hours), task_id=task_id, now=NOW, aging=timedelta(hours=6))


def test_the_queue_orders_override_then_lane_then_priority_then_age() -> None:
    keys = {
        "override": queue_key("routine", owner_override=True),
        "urgent": queue_key("urgent"),
        "feedback": queue_key("feedback"),
        "work": queue_key("work", priority=5),
        "work-older": queue_key("work", waited_hours=1),
        "routine": queue_key("routine"),
    }
    assert sorted(keys, key=keys.__getitem__) == ["override", "urgent", "feedback", "work", "work-older", "routine"]


def test_a_long_wait_promotes_routine_work_to_work_and_no_further() -> None:
    assert dispatch.aged_lane("routine", timedelta(hours=5), timedelta(hours=6)) == dispatch.LANES.index("routine")
    assert dispatch.aged_lane("routine", timedelta(hours=6), timedelta(hours=6)) == dispatch.LANES.index("work")
    assert dispatch.aged_lane("routine", timedelta(days=30), timedelta(hours=6)) == dispatch.LANES.index("work")
    assert dispatch.aged_lane("urgent", timedelta(days=30), timedelta(hours=6)) == 0
    assert queue_key("routine", waited_hours=30, task_id=1) > queue_key("feedback", task_id=2)
