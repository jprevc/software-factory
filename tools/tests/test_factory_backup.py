"""factory-backup end to end with disposable fixtures: a throwaway gpg key, a stub rclone and a tiny database."""
import datetime as dt
import os
import sqlite3
import stat
import subprocess
from collections.abc import Iterator
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

_loader = SourceFileLoader("factory_backup", str(Path(__file__).parents[2] / "host" / "factory-backup"))
_spec = spec_from_loader("factory_backup", _loader)
assert _spec
fb = module_from_spec(_spec)
_loader.exec_module(fb)

RCLONE = """#!/usr/bin/env bash
# copyto SRC DST | lsf DIR, where a path is plain
case "$1" in
  copyto) mkdir -p "$(dirname "$3")"; cp "$2" "$3" ;;
  lsf) ls "$2" ;;
esac
"""


@pytest.fixture(autouse=True)
def stop_gpg_agents(tmp_path: Path) -> Iterator[None]:
    # gpg starts an agent per keyring and leaves it running; one left behind holds the test run's output pipe open.
    yield
    for home in tmp_path.glob("*gnupg"):
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "gpg-agent"], check=False, capture_output=True)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))
    subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", "--quick-generate-key", "backup@test.invalid", "default", "default", "never"], check=True, capture_output=True)
    db = tmp_path / "db.sqlite3"
    con = sqlite3.connect(db)
    con.executescript(
        """CREATE TABLE core_task (id integer primary key, title text);
           CREATE TABLE core_schedulercontrol (id integer primary key, paused bool, reason text, paused_at datetime);
           INSERT INTO core_task (title) VALUES ('a'), ('b');
           INSERT INTO core_schedulercontrol VALUES (1, 0, '', NULL);"""
    )
    con.commit()
    con.close()
    conf = tmp_path / "conf"
    (conf).mkdir()
    (conf / "app.json").write_text('{"owner": "me"}')
    stub = tmp_path / "rclone"
    stub.write_text(RCLONE)
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return {
        "FACTORY_BACKUP_RECIPIENT": "backup@test.invalid",
        "FACTORY_BACKUP_REMOTE": str(tmp_path / "offsite"),
        "FACTORY_BACKUP_DB": str(db),
        "FACTORY_BACKUP_CONFIG_DIRS": str(conf),
        "FACTORY_BACKUP_RCLONE": str(stub),
    }


def test_restore_without_the_original_host_keeps_dispatch_paused(env: dict[str, str], tmp_path: Path) -> None:
    name = fb.make_backup(env)
    off = Path(env["FACTORY_BACKUP_REMOTE"]) / name
    assert off.read_bytes()[:2] != b"\x1f\x8b"  # encrypted, not a bare gzip
    # The original host is gone.
    os.remove(env["FACTORY_BACKUP_DB"])
    Path(env["FACTORY_BACKUP_CONFIG_DIRS"], "app.json").unlink()
    out = tmp_path / "restored"
    summary = fb.restore(env, off, out)
    assert summary["tables"] == 2
    con = sqlite3.connect(out / "db.sqlite3")
    assert con.execute("SELECT COUNT(*) FROM core_task").fetchone() == (2,)
    assert con.execute("SELECT paused FROM core_schedulercontrol WHERE id = 1").fetchone() == (1,)
    assert (out / "config" / "conf" / "app.json").read_text() == '{"owner": "me"}'
    assert (out / fb.MARKER).exists()


def test_verify_passes_on_a_fresh_backup(env: dict[str, str]) -> None:
    fb.make_backup(env)
    assert "encrypted to the recipient" in fb.verify(env, 36)


def test_verify_needs_only_the_public_key(env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fb.make_backup(env)
    # The host's keyring: the recipient's public key and nothing else.
    public = subprocess.run(["gpg", "--batch", "--export", "backup@test.invalid"], check=True, capture_output=True).stdout
    host = tmp_path / "host-gnupg"
    host.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(host))
    subprocess.run(["gpg", "--batch", "--import"], input=public, check=True, capture_output=True)
    assert "encrypted to the recipient" in fb.verify(env, 36)


def test_verify_fails_on_a_backup_for_another_key(env: dict[str, str]) -> None:
    subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", "--quick-generate-key", "other@test.invalid", "default", "default", "never"], check=True, capture_output=True)
    fb.make_backup({**env, "FACTORY_BACKUP_RECIPIENT": "other@test.invalid"})
    with pytest.raises(fb.BackupError, match="not encrypted to the recipient"):
        fb.verify(env, 36)


def test_drill_restores_the_newest_backup(env: dict[str, str]) -> None:
    fb.make_backup(env)
    assert "restored and verified" in fb.drill(env, 36)


def test_pause_fills_a_column_a_later_migration_added(tmp_path: Path) -> None:
    # No row yet, and a NOT NULL column without a database default, as Django migrations make them.
    db = tmp_path / "db.sqlite3"
    sqlite3.connect(db).executescript(
        """CREATE TABLE core_schedulercontrol (id integer primary key, paused bool NOT NULL, reason varchar(300) NOT NULL,
           paused_at datetime NULL, discovery_paused bool NOT NULL, note text NOT NULL, retries integer NOT NULL);"""
    )
    fb.pause_restored(db)
    row = sqlite3.connect(db).execute("SELECT paused, discovery_paused, note, retries FROM core_schedulercontrol WHERE id = 1").fetchone()
    assert row == (1, 1, "", 0)


def test_pause_keeps_the_rest_of_an_existing_row(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite3"
    sqlite3.connect(db).executescript(
        """CREATE TABLE core_schedulercontrol (id integer primary key, paused bool NOT NULL, reason varchar(300) NOT NULL,
           paused_at datetime NULL, discovery_paused bool NOT NULL, note text NOT NULL);
           INSERT INTO core_schedulercontrol VALUES (1, 0, '', NULL, 0, 'kept');"""
    )
    fb.pause_restored(db)
    row = sqlite3.connect(db).execute("SELECT paused, discovery_paused, note FROM core_schedulercontrol WHERE id = 1").fetchone()
    assert row == (1, 1, "kept")


def test_verify_fails_with_no_backup_or_a_stale_one(env: dict[str, str]) -> None:
    Path(env["FACTORY_BACKUP_REMOTE"]).mkdir()
    with pytest.raises(fb.BackupError, match="no backup"):
        fb.verify(env, 36)
    fb.make_backup(env, dt.datetime.now(dt.UTC) - dt.timedelta(days=3))
    with pytest.raises(fb.BackupError, match="old"):
        fb.verify(env, 36)
    with pytest.raises(fb.BackupError, match="old"):
        fb.drill(env, 36)


def test_a_corrupt_backup_is_detected(env: dict[str, str], tmp_path: Path) -> None:
    name = fb.make_backup(env)
    off = Path(env["FACTORY_BACKUP_REMOTE"]) / name
    data = bytearray(off.read_bytes())
    data[len(data) // 2] ^= 0xFF
    off.write_bytes(bytes(data))
    with pytest.raises(fb.BackupError):
        fb.restore(env, off, tmp_path / "r")


def test_an_incomplete_backup_is_detected(tmp_path: Path) -> None:
    (tmp_path / "db.sqlite3").write_bytes(b"")
    with pytest.raises(fb.BackupError, match="no manifest"):
        fb.check_restored(tmp_path)


def test_a_database_missing_tables_is_incomplete(env: dict[str, str], tmp_path: Path) -> None:
    sqlite3.connect(env["FACTORY_BACKUP_DB"]).executescript("DROP TABLE core_task;")
    name = fb.make_backup(env)
    with pytest.raises(fb.BackupError, match="required table"):
        fb.restore(env, Path(env["FACTORY_BACKUP_REMOTE"]) / name, tmp_path / "r")


def test_a_failing_upload_fails_the_run_without_naming_the_remote(env: dict[str, str]) -> None:
    env["FACTORY_BACKUP_RCLONE"] = "false"
    with pytest.raises(fb.BackupError) as e:
        fb.make_backup(env)
    assert env["FACTORY_BACKUP_REMOTE"] not in str(e.value)


def test_missing_settings_fail_loudly(env: dict[str, str]) -> None:
    del env["FACTORY_BACKUP_RECIPIENT"]
    with pytest.raises(fb.BackupError, match="RECIPIENT"):
        fb.make_backup(env)


def test_a_settings_file_others_can_read_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "env"
    file.write_text("FACTORY_BACKUP_REMOTE=offsite:x\n")
    file.chmod(0o644)
    with pytest.raises(fb.BackupError, match="owner-only"):
        fb.settings({}, file)
    file.chmod(0o600)
    assert fb.settings({}, file)["FACTORY_BACKUP_REMOTE"] == "offsite:x"
