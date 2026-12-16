from pathlib import Path

import pytest
from django.db import connection
from django.test import Client
from pytest_django.fixtures import Settings

pytestmark = pytest.mark.django_db


def test_healthz_is_ok() -> None:
    assert Client().get("/healthz", HTTP_HOST="bosgame:8600").status_code == 200


def test_healthz_is_exempt_from_the_host_redirect() -> None:
    assert Client().get("/healthz", HTTP_HOST="192.168.1.5:8600").status_code == 200


def test_healthz_is_503_when_sqlite_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("down")

    monkeypatch.setattr(connection, "cursor", boom)
    assert Client().get("/healthz", HTTP_HOST="bosgame:8600").status_code == 503


def test_other_host_is_redirected_to_canonical() -> None:
    response = Client().get("/?a=1", HTTP_HOST="localhost:8000")
    assert response.status_code in (301, 302)
    assert response["Location"] == "http://bosgame:8600/?a=1"




def test_wal_mode_is_on(tmp_path: Path, settings: Settings) -> None:
    # In-memory SQLite can't be WAL, so open a file database with the project's init_command.
    import sqlite3

    init = settings.DATABASES["default"]["OPTIONS"]["init_command"]
    con = sqlite3.connect(tmp_path / "x.db")
    con.executescript(init)
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_settings_configure_wal_without_atomic_requests(settings: Settings) -> None:
    db = settings.DATABASES["default"]
    assert "journal_mode=WAL" in db["OPTIONS"]["init_command"]
    assert db["OPTIONS"]["transaction_mode"] == "IMMEDIATE"
    assert db["OPTIONS"]["timeout"] == 20
    assert not db.get("ATOMIC_REQUESTS")


def test_host_names_follow_the_environment() -> None:
    import os
    import subprocess
    import sys

    code = "import django; django.setup(); from factory_dashboard import settings; from core import local; print(settings.CANONICAL_HOST, local.FACTORY_REPO)"

    def names(**env: str) -> str:
        base = {k: v for k, v in os.environ.items() if k not in ("FACTORY_CANONICAL_HOST", "FACTORY_REPO")}
        base["DJANGO_SETTINGS_MODULE"] = "factory_dashboard.settings"
        out = subprocess.run([sys.executable, "-c", code], env=base | env, capture_output=True, text=True, check=True, cwd=Path(__file__).parent.parent)
        return out.stdout.strip()

    assert names() == "bosgame:8600 jprevc/software-factory"
    assert names(FACTORY_CANONICAL_HOST="box.lan:9000", FACTORY_REPO="me/factory") == "box.lan:9000 me/factory"
