import os
from pathlib import Path

import pytest
from django.utils import timezone
from pytest_django.fixtures import Settings

from core import resources
from core.models import CapacityAttempt, CapacitySample

# Tests run on in-memory SQLite and never touch ~/.local/state.
os.environ.setdefault("FACTORY_DASHBOARD_DB", ":memory:")


@pytest.fixture(autouse=True)
def plain_static_storage(settings: Settings) -> None:
    # The manifest storage needs collectstatic; tests render {% static %} without it.
    settings.STORAGES = {**settings.STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


@pytest.fixture(autouse=True)
def owner_gate_off(request: pytest.FixtureRequest, settings: Settings) -> None:
    # Page tests don't carry the proxy's identity; tests marked owner_gate keep the gate on.
    if request.node.get_closest_marker("owner_gate") is None:
        settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if not m.endswith("OwnerMiddleware")]


@pytest.fixture(autouse=True)
def private_ledger(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # No test reads or writes the host's real factory-learn ledger.
    monkeypatch.setenv("FACTORY_LEARN_LEDGER", str(tmp_path / "ledger.json"))


@pytest.fixture(autouse=True)
def no_live_codex(monkeypatch: pytest.MonkeyPatch) -> None:
    # No test calls a subscription: the Codex reading script is absent unless a test stubs it.
    monkeypatch.setenv("FACTORY_CODEX_READING", "/nonexistent/codex-reading")


@pytest.fixture(autouse=True)
def roomy_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    # Dispatch reads this host's CPU, memory and disk: a test sees a roomy machine unless it sets its own headroom.
    monkeypatch.setattr(resources, "read", lambda: resources.Headroom(0.9, 0.9, 0.9))


@pytest.fixture
def fresh_capacity() -> None:
    """Dispatch needs a fresh capacity reading; a test about something else asks for one with half of each window left."""
    now = timezone.now()
    attempt = CapacityAttempt.objects.create(provider="claude", at=now, ok=True, source="claude-haiku-probe", probe=True)
    for window in ("five_hour", "seven_day"):
        CapacitySample.objects.create(attempt=attempt, provider="claude", window=window, observed_at=now, remaining=0.5, source="claude-haiku-probe")


@pytest.fixture(autouse=True)
def no_real_retirement(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # The live tree still holds the retired workflows; no page test should show the Owner's real approval entry.
    from core import retirement

    monkeypatch.setattr(retirement, "ROOT", tmp_path / "no-tree")
