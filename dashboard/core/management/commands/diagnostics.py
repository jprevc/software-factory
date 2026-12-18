"""The `diagnostics` command: collects a project's declared diagnostic operations and stores their sanitized results."""

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core import diagnostics


class Command(BaseCommand):
    """Collects every operation a project declares and prunes evidence past its retention."""

    help = "Collect a project's approved diagnostics from its .factory/diagnostics.json: each declared operation once, filtered, stored with provenance and freshness. Prunes results older than 14 days."

    def add_arguments(self, parser: CommandParser) -> None:
        """Takes the project to collect."""
        parser.add_argument("project", help="The project's name, as shown with its evidence.")
        parser.add_argument("directory", type=Path, help="The project's checkout directory, which holds .factory/diagnostics.json.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Collects and stores each operation, printing only its name and its failure reason, if any."""
        for evidence in diagnostics.collect_all(options["directory"], options["project"]):
            self.stdout.write(f"{evidence.operation or '-'}: {evidence.failure or f'{len(evidence.values)} values'}")
        diagnostics.prune()
