"""The `scheduler` command: the one supervised process that starts Tasks, and the Owner's controls over it."""

import os
import socket
import time
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core import scheduler


class Command(BaseCommand):
    """Runs the scheduler, or pauses, resumes, cancels or reprioritizes work, or reports a worker's heartbeat, progress and end."""

    help = "Run the scheduler (`run`), or `pause`, `resume`, `cancel`, `priority`, `heartbeat`, `progress`, `complete`."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declares one subcommand per action."""
        sub = parser.add_subparsers(dest="action", required=True)
        run = sub.add_parser("run")
        run.add_argument("--once", action="store_true", help="make one pass and exit")
        run.add_argument("--interval", type=int, default=30)
        sub.add_parser("pause").add_argument("reason", nargs="?", default="")
        sub.add_parser("resume")
        sub.add_parser("cancel").add_argument("task", type=int)
        prio = sub.add_parser("priority")
        prio.add_argument("task", type=int)
        prio.add_argument("value", type=int)
        sub.add_parser("heartbeat").add_argument("task", type=int)
        prog = sub.add_parser("progress")
        prog.add_argument("task", type=int)
        prog.add_argument("note")
        sub.add_parser("complete").add_argument("task", type=int)

    def handle(self, *args: Any, **options: Any) -> None:
        """Does the chosen action; `run` first checks surviving workers, then keeps passing until stopped."""
        action = options["action"]
        task: int = options.get("task", 0)
        if action == "run":
            self._run(options["once"], options["interval"])
        elif action == "pause":
            scheduler.pause(reason=options["reason"])
        elif action == "resume":
            scheduler.resume()
        elif action == "cancel":
            self.stdout.write("cancelled" if scheduler.cancel(task) else "nothing to cancel")
        elif action == "priority":
            self.stdout.write("set" if scheduler.reprioritize(task, options["value"]) else "nothing to change")
        elif action == "heartbeat":
            scheduler.heartbeat(task)
        elif action == "progress":
            scheduler.record_progress(task, options["note"])
        elif action == "complete":
            scheduler.complete(task)

    def _run(self, once: bool, interval: int) -> None:
        """Checks surviving workers before anything replays, then passes every `interval` seconds."""
        me = f"{socket.gethostname()}:{os.getpid()}"
        recovering = scheduler.begin_recovery()
        self.stdout.write(f"{me}: {recovering} running Task(s) to recover")
        while True:
            started = scheduler.tick(me)
            if started:
                self.stdout.write(f"started {started}")
            if once:
                return
            time.sleep(interval)
