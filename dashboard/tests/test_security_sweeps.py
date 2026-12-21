"""The local security Sweep's schedule: its own opt-in, one repo a day in rotation, retries, and no effect on the pitch Sweep.

Every repo, Board and finding here is synthetic."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.core.management import call_command

from core import initiative, scheduler, security_sweeps, sweeps
from core.models import DiscoveryRepo, Task

pytestmark = pytest.mark.django_db
REPOS = ("acme/alpha", "acme/beta", "acme/gamma")
BOARD = "acme/board"
DAY0 = datetime(2026, 1, 1, 6, 0, tzinfo=UTC)


def on(**kw: object) -> security_sweeps.Settings:
    return security_sweeps.load_settings(raw=json.dumps({"board": BOARD, "repos": list(REPOS), **kw}), config=Path("/nonexistent"))


def day(n: int, hour: int = 6) -> datetime:
    return DAY0 + timedelta(days=n, hours=hour - 6)


def tasks() -> list[Task]:
    return list(Task.objects.filter(role="security"))


def settle(task: Task, status: Task.Status) -> None:
    Task.objects.filter(pk=task.pk).update(status=status)


def picked(n: int) -> str:
    pick = security_sweeps.todays_pick(REPOS, day(n))
    assert pick
    return pick


def test_it_is_off_until_the_owner_opts_in() -> None:
    assert not security_sweeps.load_settings(raw="").on
    assert not security_sweeps.load_settings(raw="not json").on
    assert not security_sweeps.load_settings(raw=json.dumps({"repos": list(REPOS)})).on  # no Board to file on
    assert not security_sweeps.load_settings(raw=json.dumps({"board": BOARD})).on  # nothing to sweep
    security_sweeps.step(now=day(0))
    assert tasks() == []


def test_eligible_repos_leave_out_the_board_and_every_skip(tmp_path: Path) -> None:
    config = tmp_path / "sweep.json"
    config.write_text(json.dumps({"skip": ["acme/beta"]}))
    raw = json.dumps({"board": BOARD, "repos": [*REPOS, BOARD, "acme/Delta", "not-a-repo"], "skip": ["ACME/delta"]})
    assert security_sweeps.load_settings(raw=raw, config=config).repos == ("acme/alpha", "acme/gamma")


def test_the_rotation_picks_one_repo_a_day_and_each_comes_round() -> None:
    seen = {picked(n) for n in range(3)}
    assert seen == set(REPOS)
    assert picked(0) == picked(3)
    assert security_sweeps.todays_pick((), day(0)) is None


def test_a_due_sweep_is_queued_once_a_day_in_the_routine_lane() -> None:
    first = security_sweeps.queue_due(on(), now=day(0))
    assert first is not None and first.repo == picked(0)
    assert (first.role, first.number, first.lane, first.status) == ("security", security_sweeps.NUMBER, "routine", Task.Status.QUEUED)
    assert first.priority < 0
    assert security_sweeps.queue_due(on(), now=day(0, 7)) is None  # one is already waiting
    settle(first, Task.Status.DONE)
    assert security_sweeps.queue_due(on(), now=day(0, 20)) is None  # today's is done
    nxt = security_sweeps.queue_due(on(), now=day(1))
    assert nxt is not None and nxt.repo == picked(1) and nxt.repo != first.repo


def test_a_missed_tick_is_picked_up_late_the_same_day_and_a_missed_day_is_not_made_up_at_once() -> None:
    late = security_sweeps.queue_due(on(), now=day(0, 23))
    assert late is not None and late.repo == picked(0)
    settle(late, Task.Status.DONE)
    # the scheduler was down all of day 1 and day 2; on day 3 the rotation is back at the first repo, queued once
    back = security_sweeps.queue_due(on(), now=day(3))
    assert back is not None and back.repo == picked(3)
    assert len(tasks()) == 2


def test_a_failed_sweep_is_retried_after_a_delay_then_stops_and_the_next_repo_goes() -> None:
    settings = on()
    pick = picked(0)
    t = security_sweeps.queue_due(settings, now=day(0))
    assert t is not None
    settle(t, Task.Status.CANCELLED)
    assert security_sweeps.queue_due(settings, now=day(0, 7)) is None  # too soon to retry; the others wait with it
    for attempt in (2, 3):
        t = security_sweeps.queue_due(settings, now=day(0, 8), retry_after=timedelta(0))
        assert t is not None and t.repo == pick and t.request_id.endswith(f":{attempt}")
        settle(t, Task.Status.CANCELLED)
    other = security_sweeps.queue_due(settings, now=day(0, 9), retry_after=timedelta(0))
    assert other is not None and other.repo != pick  # failure isolation: the repo that keeps failing holds no other back
    settle(other, Task.Status.DONE)
    assert security_sweeps.queue_due(settings, now=day(0, 10), retry_after=timedelta(0)) is None
    again = security_sweeps.queue_due(settings, now=day(1), retry_after=timedelta(0))
    assert again is not None and again.repo == picked(1)  # the next day starts fresh


def test_nothing_is_queued_while_another_security_sweep_runs_or_discovery_is_paused() -> None:
    running = security_sweeps.queue_due(on(), now=day(0))
    assert running is not None
    settle(running, Task.Status.RUNNING)
    assert security_sweeps.queue_due(on(), now=day(1)) is None
    settle(running, Task.Status.DONE)
    initiative.pause_discovery()
    assert security_sweeps.queue_due(on(), now=day(1)) is None
    initiative.resume_discovery()
    assert security_sweeps.queue_due(on(), now=day(1)) is not None


def test_the_manual_trigger_queues_a_named_or_todays_repo_once_and_ignores_the_schedule() -> None:
    first = security_sweeps.queue_now(on(), "acme/gamma", now=day(0))
    assert first is not None and first.repo == "acme/gamma"
    assert security_sweeps.queue_now(on(), "acme/gamma", now=day(0)) is None  # already waiting
    assert security_sweeps.queue_now(on(), "acme/elsewhere", now=day(0)) is None  # not eligible
    assert security_sweeps.queue_now(on(), BOARD, now=day(0)) is None  # the Board is never swept
    settle(first, Task.Status.DONE)
    todays = security_sweeps.queue_now(on(), None, now=day(0))
    assert todays is not None and todays.repo == picked(0)
    assert not security_sweeps.queue_now(security_sweeps.Settings(), None, now=day(0))
    # a manual run neither fills the day's scheduled slot nor counts as one of its tries
    settle(todays, Task.Status.CANCELLED)
    scheduled = security_sweeps.queue_due(on(), now=day(0, 8))
    assert scheduled is not None and scheduled.request_id.endswith(":1")


def test_the_command_queues_a_manual_sweep_only_when_opted_in(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv(security_sweeps.ENV, raising=False)
    call_command("scheduler", "security-sweep")
    assert "nothing queued" in capsys.readouterr().out and tasks() == []
    monkeypatch.setenv(security_sweeps.ENV, json.dumps({"board": BOARD, "repos": list(REPOS)}))
    call_command("scheduler", "security-sweep", "acme/beta")
    assert "queued acme/beta" in capsys.readouterr().out and [t.repo for t in tasks()] == ["acme/beta"]


def test_no_other_setting_starts_a_security_sweep_and_it_does_not_disturb_the_pitch_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    pitch = json.dumps({"owner": "acme", "repos": {r: {"every_hours": 1} for r in REPOS}})
    for repo in REPOS:
        DiscoveryRepo.objects.get_or_create(repo=repo, defaults={"enabled_at": day(0)})
    monkeypatch.delenv(security_sweeps.ENV, raising=False)
    monkeypatch.setenv(sweeps.ENV, pitch)
    monkeypatch.setenv("FACTORY_LOCAL_ROUTES", "sweep board")
    sweeps.step(now=day(0))
    security_sweeps.step(now=day(0))
    assert tasks() == [] and Task.objects.filter(role="research").count() == len(REPOS)  # the pitch Sweep runs on its own
    # opting in to the security Sweep adds one Task of its own and leaves the pitch Tasks and their findings alone
    monkeypatch.setenv(security_sweeps.ENV, json.dumps({"board": BOARD, "repos": list(REPOS)}))
    security_sweeps.step(now=day(0))
    assert len(tasks()) == 1 and Task.objects.filter(role="research").count() == len(REPOS)
    sweep = Task.objects.get(role="security")
    settle(sweep, Task.Status.RUNNING)
    scheduler.complete(sweep.pk, result=json.dumps({"filed": 2}))
    sweep.refresh_from_db()
    assert sweep.result == "" and sweep.status == Task.Status.DONE  # a security Sweep stores no findings, only the executor's Board holds them
    assert sweeps.route_finished(sweeps.load_settings(), now=day(0)) == 0 and Task.objects.get(pk=sweep.pk).delivered_to == ""
    for pitch_task in Task.objects.filter(role="research"):
        assert pitch_task.number == 0 and pitch_task.pk != sweep.pk


def test_the_security_role_can_only_read() -> None:
    from core import policy

    assert policy.ROLE_CAPABILITIES["security"] == policy.READ_CAPABILITIES
    assert "security" not in policy.SUPPORTING_ROLES  # a session can't delegate one
