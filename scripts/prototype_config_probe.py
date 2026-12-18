"""Throwaway Wayfinder probe. Run from dashboard with the locked test environment.

    uv run --locked python ../scripts/prototype_config_probe.py

A failure in the dummy case identifies a test that would try to create
a live client. The guard stops it before any token or API request.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    from core import model_setting

    def blocked():
        pytest.fail("live client attempted")

    monkeypatch.setattr(model_setting, "make_client", blocked)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp, FACTORY_RELAY_CONFIG=tmp,
                   FACTORY_APPS_JSON=f"{tmp}/apps.json", FACTORY_DASHBOARD_DB=":memory:",
                   PYTHONPATH=str(Path(__file__).resolve().parent))
        for mode in ("empty", "dummy"):
            print(mode, flush=True)
            if mode == "dummy":
                for filename in ("dashboard-app.json", "dashboard-app-key.pem"):
                    (Path(tmp) / filename).touch()
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-p", Path(__file__).stem,
                 "-q", "--tb=line", "tests/test_config.py"], env=env)
            if result.returncode:
                sys.exit(result.returncode)
