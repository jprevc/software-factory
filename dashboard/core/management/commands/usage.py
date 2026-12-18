"""The `usage` command: refreshes both providers' capacity and saves the Claude Usage reading."""

import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core import capacity_store
from core.capacity import Provider
from core.models import UsageReading
from core.usage_reading import parse_reading

KEEP = timedelta(days=8)
TIMEOUT_S = 150


def reading_script() -> Path:
    """Returns the path of the usage-reading script."""
    return Path(os.environ.get("FACTORY_USAGE_READING") or Path(__file__).resolve().parents[4] / ".github/actions/usage-gate/usage-reading")


class Command(BaseCommand):
    """Takes a reading from each provider and stores it."""

    help = "Refresh Claude and Codex capacity: one reading each, stored with failures, so the dashboard and the scheduler see how fresh each is. Claude's also feeds the Usage block."

    def add_arguments(self, parser: CommandParser) -> None:
        """Lets one provider be refreshed alone."""
        parser.add_argument("--provider", choices=[p.value for p in Provider], help="Refresh only this provider (default: both, each independently).")

    def handle(self, *args: Any, **options: Any) -> None:
        """Refreshes each provider on its own, so one provider failing never skips the other."""
        chosen = [Provider(options["provider"])] if options.get("provider") else list(Provider)
        for provider in chosen:
            output: list[str | None] = []

            def run(p: Provider, *, output: list[str | None] = output) -> str | None:
                try:
                    text = subprocess.run([str(capacity_store.script_path(p))], capture_output=True, text=True, timeout=TIMEOUT_S).stdout
                except (OSError, subprocess.TimeoutExpired) as e:
                    self.stderr.write(f"{p.value} reading failed: {type(e).__name__}")
                    text = None
                output.append(text)
                return text

            attempt = capacity_store.refresh(provider, runner=run)
            if not attempt.ok:
                self.stderr.write(f"{provider.value}: no usable reading ({attempt.error})")
            if provider is Provider.CLAUDE and output and output[0] is not None and (parsed := parse_reading(output[0])):
                taken_at, windows = parsed
                UsageReading.objects.create(taken_at=taken_at, windows=windows)
                self.stdout.write(f"saved a reading from {datetime.isoformat(taken_at)}")
        UsageReading.objects.filter(taken_at__lt=timezone.now() - KEEP).delete()
        capacity_store.prune()
