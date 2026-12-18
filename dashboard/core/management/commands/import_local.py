"""The `import_local` command: a one-time import of what only the host has."""

import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from core.local import Paths, import_local


class Command(BaseCommand):
    """Imports what only the host has into the database, once."""

    help = "One-time import of what only the host has: the old metrics cache, deploys.jsonl, history.jsonl and latest.json."

    def add_arguments(self, parser: Any) -> None:
        """Adds the options that override where the host state is read from."""
        parser.add_argument("--metrics-dir", help="directory of the old dashboard's metrics cache (default: under ~/.config/factory-relay, or beside $FACTORY_APPS_JSON)")
        parser.add_argument("--relay-state", help="directory that holds deploys.jsonl (default: under ~/.config/factory-relay, or beside $FACTORY_APPS_JSON)")
        parser.add_argument("--report-state", help="directory that holds history.jsonl and latest.json (default: under ~/.config/factory-relay, or beside $FACTORY_APPS_JSON)")

    def handle(self, *args: Any, **options: Any) -> None:
        """Imports the host state and prints how many rows of each kind it added."""
        apps = os.environ.get("FACTORY_APPS_JSON")
        paths = Paths.default(Path(apps).parent if apps else Path.home() / ".config" / "factory-relay")
        for opt, attr in (("metrics_dir", "metrics"), ("relay_state", "relay"), ("report_state", "report")):
            if options[opt]:
                setattr(paths, attr, Path(options[opt]))
        for label, n in import_local(paths).items():
            self.stdout.write(f"{label}: {n}")
