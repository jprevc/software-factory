"""The `inbox` command: look at what needs the Owner and send the urgent parts to the configured channel."""

from typing import Any

from django.core.management.base import BaseCommand

from core import inbox, review_queue
from core.models import InboxEntry


class Command(BaseCommand):
    """Refreshes Now → Needs you and notifies; run it from a timer so a serious concern reaches the Owner without the dashboard open."""

    help = "Refresh Needs you, then send each new or materially changed intervention to FACTORY_NOTIFY_URL (or its _FILE)."

    def handle(self, *args: Any, **options: Any) -> None:
        """Prints how many entries are open and how many notifications went out."""
        inbox.refresh()
        review_queue.notify()  # a review notice that failed to send is tried again here
        self.stdout.write(f"{InboxEntry.objects.filter(resolved_at=None).count()} open, {inbox.notify()} sent")
