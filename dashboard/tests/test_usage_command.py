import json
import stat
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import timezone

from core.models import UsageReading

pytestmark = pytest.mark.django_db


def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str) -> None:
    script = tmp_path / "usage-reading"
    script.write_text(f"#!/usr/bin/env bash\ncat <<'EOF'\n{output}\nEOF\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FACTORY_USAGE_READING", str(script))


def test_usage_saves_a_reading_and_prunes_old_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = timezone.now()
    windows = {"five_hour": {"utilization": 0.3}, "seven_day": {"utilization": 0.6}}
    stub(tmp_path, monkeypatch, json.dumps({"windows": windows, "taken_at": now.isoformat()}))
    UsageReading.objects.create(taken_at=now - timedelta(days=9), windows={})
    call_command("usage")
    row = UsageReading.objects.get()
    assert row.windows == windows


def test_usage_saves_nothing_when_the_script_prints_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub(tmp_path, monkeypatch, "")
    call_command("usage")
    assert UsageReading.objects.count() == 0


def test_usage_survives_a_missing_script(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_USAGE_READING", "/nonexistent/usage-reading")
    call_command("usage")
    assert UsageReading.objects.count() == 0


def test_the_default_script_is_the_shared_one(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.management.commands.usage import reading_script

    monkeypatch.delenv("FACTORY_USAGE_READING", raising=False)
    assert reading_script().is_file()
