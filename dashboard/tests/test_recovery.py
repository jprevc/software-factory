"""Recovery: only declared procedures run, under their condition, and a result is verified, recorded and never blindly replayed."""

import json
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils import timezone

from core import recovery
from core.models import RecoveryAction

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
UNIT = "scraper.service"


def _beat(project_dir: Path, outcome: str, at: datetime) -> None:
    """Appends one scrape record to the project's log."""
    with (project_dir / "scrape.jsonl").open("a") as log:
        log.write(json.dumps({"at": at.isoformat(), "outcome": outcome}) + "\n")


@pytest.fixture
def project_dir(tmp_path: Path, db: None) -> Path:
    """A project whose scrape log shows only failures, with one diagnostic and one restart procedure over it."""
    (tmp_path / ".factory").mkdir()
    (tmp_path / ".factory/diagnostics.json").write_text(json.dumps({"version": 1, "operations": {
        "scrape": {"kind": "jsonl", "path": "scrape.jsonl", "time_field": "at", "label_field": "outcome", "labels": ["listings", "failed"], "arguments": {"window_hours": {"low": 1, "default": 1, "high": 24}}, "max_age_minutes": 30},
    }}))
    (tmp_path / ".factory/recovery.json").write_text(json.dumps({"version": 1, "procedures": {
        "restart_scraper": {
            "diagnostic": "scrape", "when": {"label": "failed", "comparator": "above", "value": 2}, "healthy": {"label": "listings", "comparator": "above", "value": 0},
            "action": "restart_unit", "targets": [UNIT], "settle_seconds": 0, "manual": "ssh in and restart the scraper",
        },
    }}))
    for _ in range(3):
        _beat(tmp_path, "failed", NOW - timedelta(minutes=5))
    return tmp_path


class Fake:
    """An executor that records what it was asked to run and can change the world the way a real restart would."""

    def __init__(self, project_dir: Path, result: str = "ok", heal: bool = True, at: datetime = NOW + timedelta(minutes=3)) -> None:
        self.project_dir, self.result, self.heal, self.at = project_dir, result, heal, at
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(argv)
        if self.heal:
            _beat(self.project_dir, "listings", self.at)
        return self.result


def _go(project_dir: Path, fake: Fake, *, name: str = "restart_scraper", target: str = "", enabled: bool = True, at: datetime = NOW) -> recovery.Outcome:
    """Runs a request with a fixed clock; the clock reads `at` before the action and the fake's time after it."""
    ticks = iter([at, at + timedelta(minutes=1, seconds=1), at + timedelta(minutes=1, seconds=2)])
    return recovery.run(project_dir, "shop", name, target=target, enabled=enabled, executor=fake, sleep=lambda _: None, now=lambda: next(ticks))


def test_declared_procedure_restores_and_is_recorded(project_dir: Path) -> None:
    fake = Fake(project_dir)
    outcome = _go(project_dir, fake)
    assert outcome.state == "restored" and not outcome.escalated
    assert fake.calls == [["systemctl", "--user", "restart", UNIT]]
    row = RecoveryAction.objects.get()
    assert row.seen == {"failed": 3.0} and row.verified == {"failed": 3.0, "listings": 1.0}


def test_undeclared_procedure_and_target_are_refused_without_running(project_dir: Path) -> None:
    fake = Fake(project_dir)
    assert _go(project_dir, fake, name="rm -rf /").state == "refused"
    assert _go(project_dir, fake, target="sshd.service").state == "refused"
    assert fake.calls == []
    assert {a.reason for a in RecoveryAction.objects.all()} == {recovery.REASONS["procedure not declared"], recovery.REASONS["target not declared"]}
    assert "rm" not in "".join(a.procedure + a.target for a in RecoveryAction.objects.all())


def test_condition_is_checked_at_execution(project_dir: Path) -> None:
    (project_dir / "scrape.jsonl").write_text(json.dumps({"at": (NOW - timedelta(minutes=2)).isoformat(), "outcome": "listings"}) + "\n")
    fake = Fake(project_dir)
    assert _go(project_dir, fake).action.reason == recovery.REASONS["condition not met"]
    assert fake.calls == []


def test_stale_or_missing_evidence_refuses(project_dir: Path) -> None:
    fake = Fake(project_dir)
    assert _go(project_dir, fake, at=NOW + timedelta(hours=2)).action.reason == recovery.REASONS["evidence unavailable"]
    (project_dir / "scrape.jsonl").unlink()
    assert _go(project_dir, fake).action.reason == recovery.REASONS["evidence unavailable"]
    assert fake.calls == []


def test_failed_action_escalates(project_dir: Path) -> None:
    outcome = _go(project_dir, Fake(project_dir, result="failed", heal=False))
    assert outcome.state == "failed" and outcome.escalated


def test_health_not_restored_escalates(project_dir: Path) -> None:
    outcome = _go(project_dir, Fake(project_dir, heal=False))
    assert outcome.state == "ambiguous" and outcome.escalated  # no evidence newer than the action: cannot claim success
    assert outcome.action.reason == recovery.REASONS["verification unclear"]


def test_fresh_evidence_that_still_looks_bad_is_failure(project_dir: Path) -> None:
    class StillBad(Fake):
        def __call__(self, argv: list[str]) -> str:
            _beat(self.project_dir, "failed", self.at)
            return super().__call__(argv)

    outcome = _go(project_dir, StillBad(project_dir, heal=False))
    assert outcome.state == "failed" and outcome.action.reason == recovery.REASONS["not restored"] and outcome.escalated


def test_ambiguous_completion_is_never_replayed(project_dir: Path) -> None:
    fake = Fake(project_dir, result="unknown", heal=False)
    first = _go(project_dir, fake)
    assert first.state == "ambiguous" and first.escalated
    later = _go(project_dir, fake, at=NOW + timedelta(hours=3))
    assert later.action.reason == recovery.REASONS["unresolved"] and len(fake.calls) == 1
    assert recovery.acknowledge(first.action.id)
    _beat(project_dir, "failed", NOW + timedelta(hours=3))
    for _ in range(2):
        _beat(project_dir, "failed", NOW + timedelta(hours=3))
    assert _go(project_dir, Fake(project_dir, at=NOW + timedelta(hours=3, minutes=3)), at=NOW + timedelta(hours=3)).state == "restored"


def test_interrupted_run_blocks_replay(project_dir: Path) -> None:
    RecoveryAction.objects.create(project="shop", procedure="restart_scraper", target=UNIT, state="started", reason="x", started_at=NOW - timedelta(hours=5))
    fake = Fake(project_dir)
    assert _go(project_dir, fake).action.reason == recovery.REASONS["unresolved"] and fake.calls == []


def test_cooldown_after_a_restore(project_dir: Path) -> None:
    assert _go(project_dir, Fake(project_dir)).state == "restored"
    fake = Fake(project_dir)
    assert _go(project_dir, fake, at=NOW + timedelta(minutes=10)).action.reason == recovery.REASONS["cooling down"] and fake.calls == []


def test_disabled_recovery_records_and_runs_nothing(project_dir: Path) -> None:
    fake = Fake(project_dir)
    outcome = _go(project_dir, fake, enabled=False)
    assert outcome.state == "refused" and outcome.action.reason == recovery.REASONS["disabled"] and fake.calls == []


@pytest.mark.parametrize("change", [
    {"action": "run_shell"}, {"targets": ["a b.service"]}, {"targets": []}, {"when": {"label": "x", "comparator": "equals", "value": 1}}, {"settle_seconds": 9999},
])
def test_invalid_definitions_are_refused(project_dir: Path, change: dict[str, object]) -> None:
    path = project_dir / ".factory/recovery.json"
    document = json.loads(path.read_text())
    document["procedures"]["restart_scraper"].update(change)
    path.write_text(json.dumps(document))
    fake = Fake(project_dir)
    assert _go(project_dir, fake).action.reason == recovery.REASONS["definition invalid"] and fake.calls == []


def test_missing_definition(tmp_path: Path, db: None) -> None:
    assert _go(tmp_path, Fake(tmp_path)).action.reason == recovery.REASONS["no definition"]


def test_command_disabled_by_environment(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_RECOVERY", "off")
    out = StringIO()
    with pytest.raises(CommandError, match="nothing was run"):
        call_command("recover", "shop", str(project_dir), "restart_scraper", stdout=out)
    assert "recovery is switched off" in out.getvalue()


def test_command_fails_loudly_when_the_owner_is_needed(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recovery, "subprocess_executor", lambda argv: "unknown")
    (project_dir / "scrape.jsonl").unlink()
    for _ in range(3):
        _beat(project_dir, "failed", timezone.now() - timedelta(minutes=1))
    with pytest.raises(CommandError):
        call_command("recover", "shop", str(project_dir), "restart_scraper", stdout=StringIO())


def test_history_page_lists_runs_and_escalations(project_dir: Path) -> None:
    _go(project_dir, Fake(project_dir, result="unknown", heal=False))
    page = Client().get("/recovery", HTTP_HOST="bosgame:8600").content.decode()
    assert "restart_scraper" in page and "Owner needed" in page and "ambiguous" in page.lower()


def test_a_rival_claim_stands_down(project_dir: Path) -> None:
    """A run that finds another's open claim after taking the write lock runs nothing."""
    original = recovery._blocked
    calls = []

    def blocked(*args: object, **kwargs: object) -> str | None:
        calls.append(kwargs.get("own"))
        return None if not kwargs.get("own") else "unresolved"

    recovery._blocked = blocked
    try:
        fake = Fake(project_dir)
        outcome = _go(project_dir, fake)
    finally:
        recovery._blocked = original
    assert outcome.state == "refused" and fake.calls == [] and len(calls) == 2


def test_executor_that_raises_is_ambiguous_and_acknowledgeable(project_dir: Path) -> None:
    def boom(argv: list[str]) -> str:
        raise RuntimeError("secret path /etc/x")

    ticks = iter([NOW, NOW + timedelta(minutes=1)])
    outcome = recovery.run(project_dir, "shop", "restart_scraper", executor=boom, sleep=lambda _: None, now=lambda: next(ticks))
    assert outcome.state == "ambiguous" and "secret" not in outcome.action.reason
    assert recovery.acknowledge(outcome.action.id)


def test_a_healthy_check_needs_its_label_and_a_non_object_definition_is_invalid(project_dir: Path) -> None:
    check = recovery.Check("failed_jobs", "below", 1)
    assert not check.holds({}, absent_is_zero=False) and check.holds({}, absent_is_zero=True)
    (project_dir / ".factory/recovery.json").write_text("[]")
    assert _go(project_dir, Fake(project_dir)).action.reason == recovery.REASONS["definition invalid"]
