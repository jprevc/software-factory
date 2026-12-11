import pytest
from django.db import connection
from django.test import Client

pytestmark = pytest.mark.django_db


def test_healthz_is_ok():
    assert Client().get("/healthz", HTTP_HOST="bosgame:8600").status_code == 200


def test_healthz_is_exempt_from_the_host_redirect():
    assert Client().get("/healthz", HTTP_HOST="192.168.1.5:8600").status_code == 200


def test_healthz_is_503_when_sqlite_fails(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(connection, "cursor", boom)
    assert Client().get("/healthz", HTTP_HOST="bosgame:8600").status_code == 503


def test_other_host_is_redirected_to_canonical():
    response = Client().get("/?a=1", HTTP_HOST="localhost:8000")
    assert response.status_code in (301, 302)
    assert response["Location"] == "http://bosgame:8600/?a=1"


def test_index_shows_four_tabs():
    body = Client().get("/", HTTP_HOST="bosgame:8600").content.decode()
    for tab in ("Now", "Activity", "Metrics", "Report"):
        assert f">{tab}</a>" in body


def test_wal_mode_is_on(tmp_path, settings):
    # In-memory SQLite can't be WAL, so open a file database with the project's init_command.
    import sqlite3

    init = settings.DATABASES["default"]["OPTIONS"]["init_command"]
    con = sqlite3.connect(tmp_path / "x.db")
    con.executescript(init)
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_settings_configure_wal_without_atomic_requests(settings):
    db = settings.DATABASES["default"]
    assert "journal_mode=WAL" in db["OPTIONS"]["init_command"]
    assert db["OPTIONS"]["transaction_mode"] == "IMMEDIATE"
    assert db["OPTIONS"]["timeout"] == 20
    assert not db.get("ATOMIC_REQUESTS")
