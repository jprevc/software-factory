"""The `collect` command: reads the factory's state from GitHub into the database."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core import learn
from core.collect import bump_stamp, run_collection
from core.github import Client, mint_token, urllib_transport
from core.local import Paths, collect_local
from core.pings import drain


def configured_repos(cfg: dict[str, Any]) -> list[str]:
    """Every app repo in apps.json (an app may span several), then the Board."""
    repos: list[str] = []
    for app in cfg["apps"]:
        for repo in [app["repo"], *app.get("repos", [])]:
            if repo not in repos:
                repos.append(repo)
    return [*(r for r in repos if r != cfg["board"]), cfg["board"]]


class Command(BaseCommand):
    """Collects the factory's state from GitHub into the database."""

    help = "Collect the factory's state from GitHub into the database."

    def add_arguments(self, parser: Any) -> None:
        """Adds the --pings and --since options."""
        parser.add_argument("--pings", metavar="DIR", help="drain this Ping spool directory: fetch only the items its files name (default: collect everything)")
        parser.add_argument("--since", help="backfill: read every issue, PR and run since this date (YYYY-MM-DD) (default: a normal incremental collection)")

    def handle(self, *args: Any, **options: Any) -> None:
        """Runs one collection and prints what it did, or fails when apps.json cannot be read."""
        path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
        try:
            cfg = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            raise CommandError(f"cannot read {path}: {e}") from e
        token = os.environ.get("FACTORY_GITHUB_TOKEN") or mint_token()
        since = None
        if options["since"]:
            try:
                since = datetime.fromisoformat(options["since"]).replace(tzinfo=UTC)
            except ValueError as e:
                raise CommandError(f"--since wants a date like 2026-01-31: {e}") from e
        client = Client(urllib_transport, token)
        if options["pings"]:
            drain(client, cfg["board"], configured_repos(cfg), Path(options["pings"]).expanduser(), self.stdout.write)
            return
        collection = run_collection(client, cfg["board"], configured_repos(cfg), backfill_since=since)
        local = collect_local(client, cfg, Paths.default(path.parent), timezone.now())
        owner = os.environ.get("FACTORY_OWNER") or cfg.get("owner") or cfg["board"].split("/")[0]
        ingest = learn.ingest_live(client, learn.run_targets(), owner=owner, since=learn.since_last())
        self.stdout.write(f"learn: {ingest.events} new events ({ingest.fetched} read, {ingest.failed_repos} repos failed)")
        bump_stamp()  # last: Now's open tabs redraw once everything above is in
        note = " (rate limit low: collected only what Now needs)" if collection.low_rate_limit else ""
        self.stdout.write(
            f"collected in {collection.duration_s:.1f}s: {collection.api_calls} calls, "
            f"{collection.not_modified} not modified, {collection.errors} errors{note}"
        )
        self.stdout.write("local: " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in local.items()))
        if collection.errors:
            raise CommandError("some requests failed")
