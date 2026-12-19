import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core import history
from core.models import BoardImport, BoardRecord

pytestmark = pytest.mark.django_db
BOARD = "jprevc/factory-board"
SECRET_TEXT = "customer-4711 paid 12.50"
needs_gpg = pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg is not installed")


def issue(number: int, label: str, body: str = "", **kw: Any) -> dict[str, Any]:
    return {"number": number, "title": f"Title {number}", "body": body, "labels": [{"name": label}], "state": "OPEN",
            "createdAt": "2026-01-02T03:04:05Z", "closedAt": None, "comments": [], **kw}


def export() -> list[dict[str, Any]]:
    """A linked fixture: an incident that names a retro and an app PR, a report, a security finding, a duplicate and an unlabelled issue."""
    return [
        issue(1, "incident", f"{SECRET_TEXT}. See #2 and jprevc/app#40.", comments=[{"author": {"login": "jprevc"}, "body": "fixed in #3", "createdAt": "2026-01-03T00:00:00Z"}]),
        issue(2, "retro", "Retro of #1."),
        issue(3, "report", "Weekly numbers."),
        issue(4, "security", "A finding."),
        {**issue(5, "report", "Weekly numbers."), "title": "Title 3"},
        {"number": 6, "title": "README", "body": "", "labels": [], "state": "OPEN", "comments": []},
    ]


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    path = tmp_path / "pass"
    path.write_text("correct horse battery staple\n")
    return path


def test_import_keeps_provenance_links_and_reconciles_counts_skips_and_duplicates() -> None:
    found = history.import_board(export(), BOARD)
    assert (found.source_total, found.classified, found.skipped, found.created) == (6, 5, [6], 5)
    assert found.duplicates == [[3, 5]] and found.clean
    first = BoardRecord.objects.get(board=BOARD, number=1)
    assert (first.kind, first.links, first.external_links) == ("incident", [2, 3], ["jprevc/app#40"])
    assert first.comments[0]["author"] == "jprevc"
    assert history.migration_status(BOARD) == "verified"


def test_a_second_import_changes_nothing_and_a_replay_updates_only_what_moved() -> None:
    history.import_board(export(), BOARD)
    again = history.import_board(export(), BOARD)
    assert (again.created, again.updated, again.unchanged) == (0, 0, 5)
    moved = export()
    moved[1]["body"] = "Retro of #1, edited."
    moved.append(issue(7, "incident", "New during the transition."))
    replay = history.import_board(moved, BOARD)
    assert (replay.created, replay.updated, replay.unchanged) == (1, 1, 4)
    assert BoardRecord.objects.count() == 6


def test_a_dangling_link_pauses_the_migration_and_deletes_nothing() -> None:
    history.import_board(export(), BOARD)
    broken = [i for i in export() if i["number"] != 2]  # #1 still names #2
    found = history.import_board(broken, BOARD)
    assert not found.clean and found.unresolved_links == [(1, 2)]
    assert history.migration_status(BOARD) == "paused" and not history.ready_to_retire(BOARD)
    assert BoardRecord.objects.filter(number=2).exists()  # the store keeps what the export lost


def test_the_summary_and_discrepancies_carry_no_record_text() -> None:
    found = history.import_board(export()[:1], BOARD)  # #1 names #2 and #3, absent
    shown = found.summary() + "".join(found.discrepancies) + str(BoardImport.objects.get().discrepancies)
    assert SECRET_TEXT not in shown and "Title" not in shown


@needs_gpg
def test_a_backup_is_encrypted_owner_only_and_proves_a_restore(tmp_path: Path, secret: Path) -> None:
    history.import_board(export(), BOARD)
    path = history.backup(tmp_path / "offhost", secret)
    assert SECRET_TEXT.encode() not in path.read_bytes() and path.stat().st_mode & 0o077 == 0
    assert (tmp_path / "offhost").stat().st_mode & 0o077 == 0
    assert history.verify_restore(path, secret, BOARD) == [] and history.ready_to_retire(BOARD)
    before = {r.number: r.content_hash for r in BoardRecord.objects.all()}
    BoardRecord.objects.all().delete()  # the host is lost
    assert history.restore(path, secret) == 5
    assert {r.number: r.content_hash for r in BoardRecord.objects.all()} == before
    assert BoardRecord.objects.get(number=1).opened_at is not None


@needs_gpg
def test_a_wrong_passphrase_a_damaged_backup_and_a_drifted_store_are_refused(tmp_path: Path, secret: Path) -> None:
    history.import_board(export(), BOARD)
    path = history.backup(tmp_path, secret)
    wrong = tmp_path / "wrong"
    wrong.write_text("nope")
    with pytest.raises(history.HistoryError):
        history.verify_restore(path, wrong, BOARD)
    with pytest.raises(history.HistoryError, match="empty store"):
        history.restore(path, secret)
    BoardRecord.objects.filter(number=2).update(content_hash="0" * 64)
    assert history.verify_restore(path, secret, BOARD) == ["record 2 differs from the store"]
    assert not history.ready_to_retire(BOARD)
    path.write_bytes(path.read_bytes()[:-20])
    with pytest.raises(history.HistoryError):
        history.verify_restore(path, secret, BOARD)


@needs_gpg
def test_the_command_runs_the_whole_rehearsal(tmp_path: Path, secret: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "board.json"
    source.write_text(json.dumps(export()))
    call_command("board_history", "import", str(source))
    call_command("board_history", "backup", str(tmp_path / "b"), "--passphrase-file", str(secret))
    file = next((tmp_path / "b").iterdir())
    call_command("board_history", "verify-restore", str(file), "--passphrase-file", str(secret))
    call_command("board_history", "status")
    out = capsys.readouterr().out
    assert "5 classified, 1 skipped" in out and "restore proven" in out and "verified, ready to retire: True" in out
    source.write_text(json.dumps(export()[1:]))
    with pytest.raises(CommandError, match="paused"):
        call_command("board_history", "import", str(source))
