"""Brings docs/retirement.md's group statuses in line with the rollout's state."""

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core import roles, rollout


class Command(BaseCommand):
    """Prints the inventory with each rollout group's status, or rewrites the file with --write."""

    help = "Update docs/retirement.md from the rollout's state."

    def add_arguments(self, parser: CommandParser) -> None:
        """The file, and whether to write it."""
        parser.add_argument("--path", default=rollout.INVENTORY_DOC)
        parser.add_argument("--write", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:
        """Rewrites the statuses; the file's other text stays as written."""
        path = Path(options["path"])
        text = path.read_text()
        found = roles.verdicts(roles.HostPorts())
        new = rollout.sync_inventory(text, private={r: found[r].local for r in roles.PRIVATE})
        if options["write"]:
            path.write_text(new)
        self.stdout.write("changed" if new != text else "unchanged")
