"""Prints each role's verdict: who runs it now, and what is missing before its hosted workflow may go (#517)."""

from typing import Any

from django.core.management.base import BaseCommand

from core import roles


class Command(BaseCommand):
    """One plain line per role, then the workflows that can be retired and those still held."""

    help = "Show each role's state and the workflows it holds back. Reads only; it changes nothing."

    def handle(self, *args: Any, **options: Any) -> None:
        """Prints the verdicts."""
        found = roles.verdicts(roles.HostPorts())
        for line in roles.report(found):
            self.stdout.write(line)
        self.stdout.write("retirable: " + (", ".join(roles.retirable(found)) or "none"))
        for wf, held in roles.holding(found).items():
            self.stdout.write(f"held: {wf} by {', '.join(held)}")
