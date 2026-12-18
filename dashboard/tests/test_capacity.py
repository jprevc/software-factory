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


def both(**kw: object) -> list[CapacityReading]:
    return [reading("five_hour", **kw), reading("seven_day", **kw)]  # type: ignore[arg-type]


def test_public_codex_stays_interactive() -> None:
    r = [reading(w, provider=Provider.CODEX) for w in ("five_hour", "seven_day")]
    assert not provider_eligibility(
        Provider.CODEX, public=True, mode=Mode.UNATTENDED, readings=r, now=NOW
    ).eligible
    assert provider_eligibility(
        Provider.CODEX, public=True, mode=Mode.INTERACTIVE, readings=r, now=NOW
    ).eligible
    assert provider_eligibility(
        Provider.CODEX, public=False, mode=Mode.UNATTENDED, readings=r, now=NOW
    ).eligible


def test_claude_serves_public_unattended_on_fresh_readings() -> None:
    e = provider_eligibility(
        Provider.CLAUDE, public=True, mode=Mode.UNATTENDED, readings=both(), now=NOW
    )
    assert e.eligible and e.reasons == []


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
    for s, kind in (
        (stale, Freshness.STALE),
        (failed, Freshness.FAILED),
        (missing, Freshness.MISSING),
    ):
        assert s.freshness == kind and not s.usable and s.remaining is None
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
    r = [reading("five_hour"), reading("seven_day", age=60)]
    e = provider_eligibility(
        Provider.CLAUDE, public=False, mode=Mode.UNATTENDED, readings=r, now=NOW
    )
    assert not e.eligible and e.reasons == ["seven_day reading is stale"]


def test_newest_reading_wins_so_a_refresh_recovers() -> None:
    r = [reading("five_hour", age=60), reading("five_hour", age=2)]
    assert window_status_from_readings(Provider.CLAUDE, "five_hour", r, NOW).usable


def refreshes(*oks: bool) -> list[RefreshAttempt]:
    return [
        RefreshAttempt(Provider.CLAUDE, NOW + timedelta(minutes=i), ok)
        for i, ok in enumerate(oks)
    ]


def test_a_persistent_gap_warns_and_recovery_clears_it() -> None:
    (a,) = refresh_availability(refreshes(True, False, False, False))
    assert a.gap and a.consecutive_failures == 3 and a.rate == 0.25
    (a,) = refresh_availability(refreshes(True, False, False))
    assert not a.gap
    (a,) = refresh_availability(refreshes(False, False, False, False, True))
    assert not a.gap and a.consecutive_failures == 0 and a.successes == 1


def test_availability_is_per_provider() -> None:
    rows = refreshes(True) + [RefreshAttempt(Provider.CODEX, NOW, False)]
    assert {a.provider: a.rate for a in refresh_availability(rows)} == {
        Provider.CLAUDE: 1.0,
        Provider.CODEX: 0.0,
    }


def test_probe_usage_is_separate_from_task_usage_and_counted_once() -> None:
    (s,) = account_spend(
        [
            CapacityUse(Provider.CLAUDE, 5, "292"),
            CapacityUse(Provider.CLAUDE, 1, None),
            CapacityUse(Provider.CLAUDE, 1, None),
        ]
    )
    assert (s.tasks, s.probes, s.total) == (5, 2, 7)
