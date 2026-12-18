"""Both collectors through persistence, the dashboard and the dispatch gate, on fixtures: no live subscription call."""

import json
import stat
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from core import capacity_store, scheduler, worker
from core.capacity import Mode, Provider
from core.models import CapacityAttempt, CapacitySample, DisplaySettings, Task

pytestmark = pytest.mark.django_db
SECRET = "sk-secret-token-DO-NOT-STORE"


def reading(five: float | None, seven: float | None, *, taken_at: object = None, resets: object = None) -> str:
    """A script's one-line output; a None window is left out, as a partial response."""
    now = timezone.now()
    resets = resets or (now + timedelta(hours=3)).isoformat()
    windows = {k: {"utilization": v, "resets_at": resets} for k, v in (("five_hour", five), ("seven_day", seven)) if v is not None}
    return json.dumps({"windows": windows, "taken_at": str(taken_at or now.isoformat()), "token": SECRET})


def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str, output: str) -> None:
    script = tmp_path / env.lower()
    script.write_text(f"#!/usr/bin/env bash\ncat <<'EOF'\n{output}\nEOF\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv(env, str(script))


def both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, claude: str, codex: str) -> None:
    stub(tmp_path, monkeypatch, "FACTORY_USAGE_READING", claude)
    stub(tmp_path, monkeypatch, "FACTORY_CODEX_READING", codex)


def fake_start(started: list[int]) -> Callable[[Task], str]:
    def start(task: Task) -> str:
        started.append(task.pk)
        return "1:1"

    return start


def page() -> str:
    return Client().get("/", HTTP_HOST="bosgame:8600").content.decode()


def test_both_providers_are_stored_with_every_window_and_no_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.25, 0.5), reading(0.1, 0.2))
    call_command("usage")
    assert {a.provider: (a.ok, a.probe) for a in CapacityAttempt.objects.all()} == {"claude": (True, True), "codex": (True, False)}
    claude = {s.window: s for s in CapacitySample.objects.filter(provider="claude")}
    assert claude["five_hour"].remaining == pytest.approx(0.75) and claude["seven_day"].remaining == pytest.approx(0.5)
    assert claude["five_hour"].resets_at is not None
    stored = " ".join(str(v) for row in [*CapacityAttempt.objects.values(), *CapacitySample.objects.values()] for v in row.values())
    assert SECRET not in stored


def test_providers_refresh_independently(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, "", reading(0.1, 0.2))
    call_command("usage")
    assert {a.provider: a.ok for a in CapacityAttempt.objects.all()} == {"claude": False, "codex": True}
    call_command("usage", provider="codex")
    assert CapacityAttempt.objects.filter(provider="claude").count() == 1


def test_a_partial_response_keeps_its_window_and_fails_the_missing_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.2), reading(0.3, None))
    call_command("usage")
    assert not CapacityAttempt.objects.get(provider="codex").ok
    panel = {p.name: p for p in capacity_store.panels(timezone.now(), repos=["jprevc/app"])}["Codex"]
    states = {w.label: (w.freshness, w.left_pct) for w in panel.windows}
    assert states == {"Five-hour": ("fresh", 70), "Weekly": ("failed", None)}
    assert not capacity_store.eligibility(Provider.CODEX, public=False, mode=Mode.INTERACTIVE, now=timezone.now()).eligible


def test_public_codex_stays_interactive_and_eligibility_is_apart_from_availability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.1), reading(0.1, 0.1))
    call_command("usage")
    now = timezone.now()
    assert capacity_store.eligibility(Provider.CODEX, public=True, mode=Mode.INTERACTIVE, now=now).eligible
    blocked = capacity_store.eligibility(Provider.CODEX, public=True, mode=Mode.UNATTENDED, now=now)
    assert not blocked.eligible and blocked.reasons == ["public Codex work stays interactive"]
    assert all(w.usable for w in blocked.windows)  # capacity is there; the rule, not the reading, blocks it


def test_an_expired_reading_is_stale_and_shows_as_history_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.1), reading(0.4, 0.4, resets=(timezone.now() - timedelta(minutes=1)).isoformat()))
    call_command("usage")
    panel = {p.name: p for p in capacity_store.panels(timezone.now(), repos=[])}["Codex"]
    assert [w.freshness for w in panel.windows] == ["stale", "stale"]
    assert "last reliable 60 % left" in panel.windows[0].history and "history, not usable" in panel.windows[0].history
    assert panel.windows[0].left_pct is None  # never shown as current


def test_missed_refreshes_warn_and_a_fresh_reading_clears_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.1), "")
    for _ in range(3):
        call_command("usage")
    html = page()
    assert "GAP: 3 missed in a row" in html and "script missing" not in html and "no usable reading" in html
    stub(tmp_path, monkeypatch, "FACTORY_CODEX_READING", reading(0.5, 0.5))
    call_command("usage")
    assert "GAP:" not in page()


def test_the_gap_threshold_is_configurable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.1), "")
    DisplaySettings.objects.create(capacity_gap_after=2)
    for _ in range(2):
        call_command("usage")
    assert "GAP: 2 missed in a row" in page()


def test_freshness_is_configured_by_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.1), reading(0.1, 0.1))
    call_command("usage")
    later = timezone.now() + timedelta(minutes=20)
    DisplaySettings.objects.create(claude_fresh_minutes=30, codex_fresh_minutes=10)
    assert capacity_store.eligibility(Provider.CLAUDE, public=False, mode=Mode.UNATTENDED, now=later).eligible
    assert not capacity_store.eligibility(Provider.CODEX, public=False, mode=Mode.INTERACTIVE, now=later).eligible


def test_readings_survive_a_restart() -> None:
    now = timezone.now()
    attempt = CapacityAttempt.objects.create(provider="claude", at=now, ok=True, source="claude-haiku-probe", probe=True)
    CapacitySample.objects.create(attempt=attempt, provider="claude", window="five_hour", observed_at=now, remaining=0.5, source="x")
    CapacitySample.objects.create(attempt=attempt, provider="claude", window="seven_day", observed_at=now, remaining=0.5, source="x")
    # A restart keeps nothing in memory: the judgement reads the rows alone.
    assert capacity_store.eligibility(Provider.CLAUDE, public=False, mode=Mode.UNATTENDED, now=now).eligible


def test_stale_failed_or_missing_evidence_blocks_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[int] = []
    monkeypatch.setattr(worker, "start", fake_start(started))
    task = Task.objects.create(repo="jprevc/app", number=1, request_id="issue", title="x")
    assert scheduler.tick("s") is None and started == []  # missing
    assert "five_hour reading is missing" in Task.objects.get(pk=task.pk).reason
    now = timezone.now()
    old = CapacityAttempt.objects.create(provider="claude", at=now - timedelta(hours=1), ok=True, source="s", probe=True)
    for window in ("five_hour", "seven_day"):
        CapacitySample.objects.create(attempt=old, provider="claude", window=window, observed_at=now - timedelta(hours=1), remaining=0.9, source="s")
    assert scheduler.tick("s") is None and started == []  # stale
    failed = CapacityAttempt.objects.create(provider="claude", at=now, ok=False, source="s", probe=True, error="no usable reading")
    CapacitySample.objects.create(attempt=failed, provider="claude", window="five_hour", observed_at=now, source="s", error="no usable reading")
    assert scheduler.tick("s") is None and started == []  # failed
    assert "failed" in Task.objects.get(pk=task.pk).reason


def test_a_fresh_reading_lets_dispatch_resume(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    started: list[int] = []
    monkeypatch.setattr(worker, "start", fake_start(started))
    Task.objects.create(repo="jprevc/app", number=1, request_id="issue", title="x")
    assert scheduler.tick("s") is None
    stub(tmp_path, monkeypatch, "FACTORY_USAGE_READING", reading(0.1, 0.1))
    call_command("usage", provider="claude")
    assert scheduler.tick("s") is not None and len(started) == 1


def test_the_panel_shows_both_providers_and_no_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    both(tmp_path, monkeypatch, reading(0.1, 0.1), reading(0.1, 0.1))
    call_command("usage")
    assert "Claude capacity" in page() and "Codex capacity" in page()
    assert SECRET not in page()
