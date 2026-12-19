"""The `recover` command: trusted automation's only way to run a project's preauthorized recovery procedure."""

import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core import recovery


class Command(BaseCommand):
    """Runs one procedure from the project's .factory/recovery.json, or acknowledges an escalated run."""

    help = "Run a declared recovery procedure if its condition holds now, verify the result and record it. Set FACTORY_RECOVERY=off to switch recovery off (manual response stays available)."

    def add_arguments(self, parser: CommandParser) -> None:
        """Takes the project, its directory, the procedure and an optional target; or --acknowledge ID."""
        parser.add_argument("project", nargs="?", help="The project's name, as shown in the history.")
        parser.add_argument("directory", nargs="?", type=Path, help="The project's checkout directory, which holds .factory/recovery.json.")
        parser.add_argument("procedure", nargs="?", help="A procedure name the definition declares.")
        parser.add_argument("target", nargs="?", default="", help="One of the procedure's declared targets; optional when it declares one.")
        parser.add_argument("--acknowledge", type=int, metavar="ID", help="Mark an escalated run as seen by the Owner, so the procedure may run again.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Prints only the state and the fixed reason; the exit status is non-zero unless service was restored or the condition did not hold."""
        if options["acknowledge"] is not None:
            if not recovery.acknowledge(options["acknowledge"]):
                raise CommandError("no open escalated run with that id")
            return
        if not (options["project"] and options["directory"] and options["procedure"]):
            raise CommandError("project, directory and procedure are required")
        outcome = recovery.run(options["directory"], options["project"], options["procedure"], target=options["target"], enabled=os.environ.get("FACTORY_RECOVERY", "on") != "off")
        self.stdout.write(f"{outcome.state}: {outcome.action.reason}")
        if outcome.state != "restored" and outcome.action.reason != recovery.REASONS["condition not met"]:
            raise CommandError("the Owner is needed" if outcome.escalated else "nothing was run")
