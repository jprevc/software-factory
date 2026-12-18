import os

import pytest
from pytest_django.fixtures import Settings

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
def no_live_codex(monkeypatch: pytest.MonkeyPatch) -> None:
    # No test calls a subscription: the Codex reading script is absent unless a test stubs it.
    monkeypatch.setenv("FACTORY_CODEX_READING", "/nonexistent/codex-reading")
