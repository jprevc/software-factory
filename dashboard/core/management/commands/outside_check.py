"""The `outside_check` command: the outside checks' verdict reaches the rollout and the inbox."""

from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core import inbox, rollout


class Command(BaseCommand):
    """`record NAME...` names the checks that failed (none: all passed). A failure pauses the rollout and opens one inbox entry."""

    help = "Record which outside checks failed (ADR 0013 and 0014)."

    def add_arguments(self, parser: CommandParser) -> None:
        """The failed check names."""
        parser.add_argument("failed", nargs="*")

    def handle(self, *args: Any, **options: Any) -> None:
        """Stores the verdict and refreshes the inbox; prints counts only."""
        paused = rollout.record_outside(options["failed"])
        inbox.refresh()
        self.stdout.write(f"{len(rollout.outside_failing())} failing, {'paused' if paused else 'not paused'}")
