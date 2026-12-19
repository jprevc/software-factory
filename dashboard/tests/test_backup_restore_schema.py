"""factory-backup's restore pauses a database with the dashboard's real, migrated schema.

The tools tests use a hand-written table; this one catches a migration that changes SchedulerControl
in a way the restore doesn't handle, before a real restore does."""
import sqlite3
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest
from django.db import connection

from core.models import SchedulerControl

_path = Path(__file__).parents[2] / "host" / "factory-backup"
_spec = spec_from_loader("factory_backup", SourceFileLoader("factory_backup", str(_path)))
assert _spec and _spec.loader
fb = module_from_spec(_spec)
_spec.loader.exec_module(fb)


def migrated_copy(dest: Path) -> Path:
    """A file copy of the test database, which pytest-django built by running every migration."""
    # serialize() snapshots the open in-memory database in one call; backup() would wait on the test's own transaction.
    connection.ensure_connection()
    raw = connection.connection
    assert isinstance(raw, sqlite3.Connection)
    dest.write_bytes(raw.serialize())
    return dest


@pytest.mark.django_db
def test_restore_pauses_a_migrated_database_with_no_control_row(tmp_path: Path) -> None:
    SchedulerControl.objects.all().delete()
    db = migrated_copy(tmp_path / "db.sqlite3")
    fb.pause_restored(db)
    row = sqlite3.connect(db).execute("SELECT paused, discovery_paused FROM core_schedulercontrol WHERE id = 1").fetchone()
    assert row == (1, 1)


@pytest.mark.django_db
def test_restore_pauses_a_migrated_database_with_a_running_control_row(tmp_path: Path) -> None:
    SchedulerControl.objects.update_or_create(pk=1, defaults={"paused": False, "discovery_paused": False})
    db = migrated_copy(tmp_path / "db.sqlite3")
    fb.pause_restored(db)
    row = sqlite3.connect(db).execute("SELECT paused, discovery_paused FROM core_schedulercontrol WHERE id = 1").fetchone()
    assert row == (1, 1)
