"""The `reviews` command: the Owner's side of the interactive Codex review queue."""

from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core import review_queue
from core.models import ReviewRequest, ReviewSession


class Command(BaseCommand):
    """Queue a review (the executor), list the pending ones, open a session, record verdicts and close the session."""

    help = "queue REPO PR REVISION | list | session | record ID FILE | done SESSION_ID | notify"

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Takes the action and its arguments."""
        parser.add_argument("action", choices=["queue", "list", "session", "record", "done", "notify"])
        parser.add_argument("args", nargs="*")

    def handle(self, *args: Any, **options: Any) -> None:
        """Runs the action."""
        action, rest = options["action"], args
        try:
            getattr(self, f"do_{action}")(*rest)
        except (review_queue.Invalid, TypeError, ValueError, ReviewRequest.DoesNotExist, ReviewSession.DoesNotExist) as e:
            raise CommandError(str(e) or f"{action}: wrong arguments") from None

    def do_queue(self, repo: str, number: str, revision: str) -> None:
        """Queues the review and notifies. Prints `private` for a repo reviewed unattended, `queued ID`, or the recorded verdict's status."""
        request = review_queue.queue(repo, int(number), revision)
        if request is None:
            self.stdout.write("private")
            return
        self.stdout.write(f"queued {request.pk}" if request.status == "pending" else f"recorded {request.status}")
        review_queue.notify()

    def do_list(self) -> None:
        """Prints the pending requests."""
        for r in review_queue.pending():
            self.stdout.write(f"{r.pk}\t{r.repo}#{r.number}\t{r.revision[:12]}")

    def do_session(self) -> None:
        """Opens a session: one read-only workspace per pending request."""
        session, ready, failed = review_queue.start_session()
        if not ready:
            self.stdout.write("nothing to review")
            return
        self.stdout.write(f"session {session.pk}: {len(ready)} to review")
        for p in ready:
            self.stdout.write(f"{p.request.pk}\t{p.request.repo}#{p.request.number}\t{p.workspace}")
        for r, why in failed:
            self.stdout.write(f"{r.pk}\t{r.repo}#{r.number}\tnot prepared: {why}")
        self.stdout.write(f"Review each in turn, record its verdict with `reviews record ID verdict.json`, then `reviews done {session.pk}`.")

    def do_record(self, request_id: str, path: str) -> None:
        """Records and posts one verdict."""
        status = review_queue.record_file(ReviewRequest.objects.get(pk=int(request_id)), Path(path))
        self.stdout.write(f"{request_id}: {status}")

    def do_done(self, session_id: str) -> None:
        """Closes the session."""
        review_queue.end_session(ReviewSession.objects.get(pk=int(session_id)))
        self.stdout.write("closed")

    def do_notify(self) -> None:
        """Sends the notifications still owed."""
        self.stdout.write(f"{review_queue.notify()} sent")
