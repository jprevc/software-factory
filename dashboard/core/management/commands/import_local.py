import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from core.local import Paths, import_local


class Command(BaseCommand):
    help = "One-time import of what only the host has: the old metrics cache, deploys.jsonl, history.jsonl and latest.json."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--metrics-dir", help="the old dashboard's metrics cache")
        parser.add_argument("--relay-state", help="holds deploys.jsonl")
        parser.add_argument("--report-state", help="holds history.jsonl and latest.json")

    def handle(self, *args: Any, **options: Any) -> None:
        apps = os.environ.get("FACTORY_APPS_JSON")
        paths = Paths.default(Path(apps).parent if apps else Path.home() / ".config" / "factory-relay")
        for opt, attr in (("metrics_dir", "metrics"), ("relay_state", "relay"), ("report_state", "report")):
            if options[opt]:
                setattr(paths, attr, Path(options[opt]))
        for label, n in import_local(paths).items():
            self.stdout.write(f"{label}: {n}")
