"""The `usage` command: takes one Usage reading and saves it."""

import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import UsageReading
from core.usage_reading import parse_reading

KEEP = timedelta(days=8)
TIMEOUT_S = 150


def reading_script() -> Path:
    """Returns the path of the usage-reading script."""
    return Path(os.environ.get("FACTORY_USAGE_READING") or Path(__file__).resolve().parents[4] / ".github/actions/usage-gate/usage-reading")


class Command(BaseCommand):
    """Takes a Usage reading and stores it."""

    help = "Take one Usage reading with the shared usage-reading script and save it."

    def handle(self, *args: Any, **options: Any) -> None:
        """Runs the usage-reading script and saves its reading, or reports why it could not."""
        try:
            out = subprocess.run([str(reading_script())], capture_output=True, text=True, timeout=TIMEOUT_S).stdout
        except (OSError, subprocess.TimeoutExpired) as e:
            self.stderr.write(f"usage-reading failed: {e}")
            return
        parsed = parse_reading(out)
        if parsed is None:
            self.stderr.write("no usable reading; nothing saved")
            return
        taken_at, windows = parsed
        UsageReading.objects.create(taken_at=taken_at, windows=windows)
        UsageReading.objects.filter(taken_at__lt=timezone.now() - KEEP).delete()
        self.stdout.write(f"saved a reading from {datetime.isoformat(taken_at)}")
