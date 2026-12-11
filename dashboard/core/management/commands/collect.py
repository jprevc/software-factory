import json
import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.collect import run_collection
from core.github import Client, mint_token, urllib_transport


def configured_repos(cfg: dict[str, Any]) -> list[str]:
    """Every app repo in apps.json (an app may span several), then the Board."""
    repos: list[str] = []
    for app in cfg["apps"]:
        for repo in [app["repo"], *app.get("repos", [])]:
            if repo not in repos:
                repos.append(repo)
    return [*(r for r in repos if r != cfg["board"]), cfg["board"]]


class Command(BaseCommand):
    help = "Collect the factory's state from GitHub into the database."

    def handle(self, *args: Any, **options: Any) -> None:
        path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
        try:
            cfg = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            raise CommandError(f"cannot read {path}: {e}") from e
        token = os.environ.get("FACTORY_GITHUB_TOKEN") or mint_token()
        collection = run_collection(Client(urllib_transport, token), cfg["board"], configured_repos(cfg))
        note = " (rate limit low: collected only what Now needs)" if collection.low_rate_limit else ""
        self.stdout.write(
            f"collected in {collection.duration_s:.1f}s: {collection.api_calls} calls, "
            f"{collection.not_modified} not modified, {collection.errors} errors{note}"
        )
        if collection.errors:
            raise CommandError("some requests failed")
