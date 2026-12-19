"""The `board_history` command: migrate the Board's private history, reconcile it, back it up and prove a restore."""

import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core import history


class Command(BaseCommand):
    """Stage 6 of the migration. It prints counts and source numbers, never record text."""

    help = "import EXPORT | status | backup DEST | verify-restore FILE | restore FILE  (--board owner/name, --passphrase-file PATH)"

    def add_arguments(self, parser: CommandParser) -> None:
        """Takes the action, its one path, the Board and the passphrase file."""
        parser.add_argument("action", choices=["import", "status", "backup", "verify-restore", "restore"])
        parser.add_argument("path", nargs="?", type=Path)
        parser.add_argument("--board", default="jprevc/factory-board")
        parser.add_argument("--passphrase-file", type=Path)

    def handle(self, *args: Any, **options: Any) -> None:
        """Runs the action; a discrepancy or an untrusted backup is a non-zero exit with the Board left as the prior store."""
        action, path, board, secret = options["action"], options["path"], options["board"], options["passphrase_file"]
        if action == "status":
            self.stdout.write(f"{board}: {history.migration_status(board)}, ready to retire: {history.ready_to_retire(board)}")
            return
        if path is None or (action != "import" and secret is None):
            raise CommandError("this action needs a path, and a --passphrase-file unless it is import")
        try:
            if action == "import":
                found = history.import_board(json.loads(path.read_text()), board)
                self.stdout.write(found.summary())
                if not found.clean:
                    raise CommandError("migration paused, the Board stays the prior store: " + "; ".join(found.discrepancies))
            elif action == "backup":
                self.stdout.write(f"wrote {history.backup(path, secret)}")
            elif action == "verify-restore":
                problems = history.verify_restore(path, secret, board)
                if problems:
                    raise CommandError("restore not proven: " + "; ".join(problems))
                self.stdout.write("restore proven")
            else:
                self.stdout.write(f"restored {history.restore(path, secret)} records")
        except (history.HistoryError, OSError, ValueError) as error:
            raise CommandError(str(error)) from error
