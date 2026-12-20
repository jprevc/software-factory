"""The `drill` command: the scheduler's two promises on a restored copy of the database, for host/factory-drill.

Run it only against a copy (FACTORY_DASHBOARD_DB): it queues one Task and lifts the pause there. It prints one JSON line of
PASS/FAIL per check, and exits non-zero when any failed. Nothing it prints holds a record.
"""

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core import scheduler
from core.models import Task


class Command(BaseCommand):
    """Checks that a restored database is paused, starts nothing while paused, and resumes only on the copy."""

    help = "On a restored copy: a queued Task does not start while paused, then `resume` lifts the pause. Prints one JSON line."

    def handle(self, *args: Any, **options: Any) -> None:
        """Runs the checks, prints their result and raises when one failed."""
        checks: dict[str, bool] = {"restored paused": scheduler.is_paused()}
        task = Task.objects.create(repo="drill/disposable", number=1, request_id="drill", title="drill")
        checks["nothing starts while paused"] = scheduler.claim_next("drill") is None and Task.objects.get(pk=task.pk).status == Task.Status.QUEUED
        scheduler.resume()
        checks["resume lifts the pause"] = not scheduler.is_paused()
        self.stdout.write(json.dumps(checks))
        if not all(checks.values()):
            raise CommandError("a scheduler check failed: " + ", ".join(k for k, v in checks.items() if not v))
