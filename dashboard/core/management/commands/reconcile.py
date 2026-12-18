"""The `reconcile` command: reads the issues GitHub notified about, or that polling finds, into Tasks."""

import json
import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.github import Client, mint_token, urllib_transport
from core.management.commands.collect import configured_repos
from core.tasks import poll


class Command(BaseCommand):
    """Settles Tasks from GitHub's current state. It starts no agent."""

    help = "Poll GitHub and process the notifications received, queueing one Task per Owner request."

    def handle(self, *args: Any, **options: Any) -> None:
        """Runs one reconciliation and prints how many issues it read."""
        path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
        try:
            repos = configured_repos(json.loads(path.read_text()))[:-1]  # the last is the private Board
        except (OSError, ValueError, KeyError) as e:
            raise CommandError(f"cannot read {path}: {e}") from e
        read = poll(Client(urllib_transport, mint_token()), repos)
        self.stdout.write(f"reconciled {read} issue(s)")
