"""The `inbox` command: look at what needs the Owner and send the urgent parts to the configured channel."""

from typing import Any

from django.core.management.base import BaseCommand

from core import inbox


class Command(BaseCommand):
    """Refreshes the Inbox and notifies; run it from a timer so a serious concern reaches the Owner without the dashboard open."""

    help = "Refresh the Inbox, then send each new or materially changed intervention to FACTORY_NOTIFY_URL (or its _FILE)."

    def handle(self, *args: Any, **options: Any) -> None:
        """Prints how many entries are open and how many notifications went out."""
        inbox.refresh()
        self.stdout.write(f"{inbox.open_count()} open, {inbox.notify()} sent")
