from datetime import UTC, datetime, timedelta

from core.capacity import (
    CapacityReading,
    CapacityUse,
    Freshness,
    Method,
    Mode,
    Provider,
    RefreshAttempt,
    account_spend,
    provider_eligibility,
    refresh_availability,
    window_status_from_readings,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def reading(
    window: str,
    *,
    age: int = 1,
    remaining: float | None = 0.5,
    error: str | None = None,
    provider: Provider = Provider.CLAUDE,
) -> CapacityReading:
    return CapacityReading(
        provider,
        window,
        remaining,
        "usage-reading",
        NOW - timedelta(minutes=age),
        Method.REPORTED,
        error,
    )


def both_windows(**reading_options: object) -> list[CapacityReading]:
    return [reading("five_hour", **reading_options), reading("seven_day", **reading_options)]  # type: ignore[arg-type]


def test_codex_serves_public_and_private_repos_unattended_and_interactively() -> None:
    readings = [reading(window, provider=Provider.CODEX) for window in ("five_hour", "seven_day")]
    unattended = provider_eligibility(Provider.CODEX, public=True, mode=Mode.UNATTENDED, readings=readings, now=NOW)
    assert unattended.eligible and unattended.reasons == []
    assert provider_eligibility(
        Provider.CODEX, public=True, mode=Mode.INTERACTIVE, readings=readings, now=NOW
    ).eligible
    assert provider_eligibility(
        Provider.CODEX, public=False, mode=Mode.UNATTENDED, readings=readings, now=NOW
    ).eligible


def test_claude_serves_public_unattended_on_fresh_readings() -> None:
    eligibility = provider_eligibility(
        Provider.CLAUDE, public=True, mode=Mode.UNATTENDED, readings=both_windows(), now=NOW
    )
    assert eligibility.eligible and eligibility.reasons == []


def test_missing_stale_and_failed_never_become_capacity() -> None:
    stale = window_status_from_readings(
        Provider.CLAUDE, "five_hour", [reading("five_hour", age=16, remaining=0.9)], NOW
    )
    failed = window_status_from_readings(
        Provider.CLAUDE,
        "five_hour",
        [reading("five_hour", remaining=None, error="timeout")],
        NOW,
    )
    missing = window_status_from_readings(Provider.CLAUDE, "five_hour", [], NOW)
    for status, expected_freshness in (
        (stale, Freshness.STALE),
        (failed, Freshness.FAILED),
        (missing, Freshness.MISSING),
    ):
        assert status.freshness == expected_freshness and not status.usable and status.remaining is None
    assert (
        failed.error == "timeout"
        and stale.age == timedelta(minutes=16)
        and stale.source == "usage-reading"
    )


def test_the_threshold_itself_is_still_fresh() -> None:
    assert window_status_from_readings(
        Provider.CLAUDE, "five_hour", [reading("five_hour", age=15)], NOW
    ).usable


def test_one_stale_window_makes_the_provider_ineligible() -> None:
    readings = [reading("five_hour"), reading("seven_day", age=60)]
    eligibility = provider_eligibility(
        Provider.CLAUDE, public=False, mode=Mode.UNATTENDED, readings=readings, now=NOW
    )
    assert not eligibility.eligible and eligibility.reasons == ["seven_day reading is stale"]


def test_newest_reading_wins_so_a_refresh_recovers() -> None:
    readings = [reading("five_hour", age=60), reading("five_hour", age=2)]
    assert window_status_from_readings(Provider.CLAUDE, "five_hour", readings, NOW).usable


def refresh_attempts(*outcomes: bool) -> list[RefreshAttempt]:
    return [
        RefreshAttempt(Provider.CLAUDE, NOW + timedelta(minutes=minute), succeeded)
        for minute, succeeded in enumerate(outcomes)
    ]


def test_a_persistent_gap_warns_and_recovery_clears_it() -> None:
    (availability,) = refresh_availability(refresh_attempts(True, False, False, False))
    assert availability.gap and availability.consecutive_failures == 3 and availability.rate == 0.25
    (availability,) = refresh_availability(refresh_attempts(True, False, False))
    assert not availability.gap
    (availability,) = refresh_availability(refresh_attempts(False, False, False, False, True))
    assert not availability.gap and availability.consecutive_failures == 0 and availability.successes == 1


def test_availability_is_per_provider() -> None:
    attempts = refresh_attempts(True) + [RefreshAttempt(Provider.CODEX, NOW, False)]
    assert {availability.provider: availability.rate for availability in refresh_availability(attempts)} == {
        Provider.CLAUDE: 1.0,
        Provider.CODEX: 0.0,
    }


def test_probe_usage_is_separate_from_task_usage_and_counted_once() -> None:
    (spend,) = account_spend(
        [
            CapacityUse(Provider.CLAUDE, 5, "292"),
            CapacityUse(Provider.CLAUDE, 1, None),
            CapacityUse(Provider.CLAUDE, 1, None),
        ]
    )
    assert (spend.tasks, spend.probes, spend.total) == (5, 2, 7)
