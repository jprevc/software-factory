"""The `scheduler` command: the one supervised process that starts Tasks, and the Owner's controls over it."""

import os
import socket
import time
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core import (
    dispatch,
    gate,
    initiative,
    retirement,
    rollout,
    scheduler,
    security_sweeps,
)
from core.local import FACTORY_REPO


class Command(BaseCommand):
    """Runs the scheduler, or pauses, resumes, cancels or reprioritizes work, or reports a worker's heartbeat, progress and end."""

    help = "Run the scheduler (`run`), or `pause`, `resume`, `pause-discovery`, `resume-discovery`, `security-sweep`, `cancel`, `priority`, `override`, `lane`, `heartbeat`, `progress`, `complete`, `fail`."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declares one subcommand per action."""
        sub = parser.add_subparsers(dest="action", required=True, title="actions", metavar="action")
        run = sub.add_parser("run", help="start queued Tasks, one at a time", description="Check surviving workers, then start queued Tasks one at a time until stopped.")
        run.add_argument("--once", action="store_true", help="make one pass and exit")
        run.add_argument("--interval", type=int, default=30, help="seconds between passes (default: 30)")
        pause = sub.add_parser("pause", help="stop starting Tasks; running work is left alone", description="Pause the scheduler: nothing new starts until `resume`.")
        pause.add_argument("reason", nargs="?", default="", help="why it is paused, shown on the Tasks tab")
        sub.add_parser("resume", help="start Tasks again after a pause", description="Lift the pause so queued Tasks start again.")
        sub.add_parser("pause-discovery", help="hold new Sweeps and routes; existing Tasks and PRs carry on", description="Pause discovery: no new Sweep or discovered work starts until `resume-discovery`.")
        sub.add_parser("resume-discovery", help="let discovery start again", description="Lift the discovery pause.")
        sec = sub.add_parser("security-sweep", help="queue a security Sweep now", description="Queue one security Sweep now (today's repo in the rotation, or REPO). Needs FACTORY_SECURITY_SWEEP.")
        sec.add_argument("repo", nargs="?", default="", help="owner/name of an eligible repo (default: today's pick)")
        cancel = sub.add_parser("cancel", help="cancel a queued Task", description="Cancel a queued Task; running work is left alone.")
        cancel.add_argument("task", type=int, help="id of the Task")
        prio = sub.add_parser("priority", help="change a queued Task's priority", description="Set the priority of a queued Task; running work is left alone.")
        prio.add_argument("task", type=int, help="id of the Task")
        prio.add_argument("value", type=int, help="the new priority")
        override = sub.add_parser("override", help="put a waiting Task ahead of every lane", description="Owner override: a waiting Task goes first, whatever its lane. Use --off to take it back.")
        override.add_argument("task", type=int, help="id of the Task")
        override.add_argument("--off", action="store_true", help="take the override back (default: set it)")
        lane = sub.add_parser("lane", help="move a waiting Task to a queue lane", description="Set the queue lane of a waiting Task: urgent, feedback, work or routine.")
        lane.add_argument("task", type=int, help="id of the Task")
        lane.add_argument("name", choices=dispatch.LANES, help="the lane, most urgent first: urgent, feedback, work, routine")
        beat = sub.add_parser("heartbeat", help="worker: report that it is alive", description="Called by a worker to say it is alive. A heartbeat is not progress.")
        beat.add_argument("task", type=int, help="id of the Task the worker runs")
        prog = sub.add_parser("progress", help="worker: record confirmed progress", description="Called by a worker to record the last confirmed progress.")
        prog.add_argument("task", type=int, help="id of the Task the worker runs")
        prog.add_argument("note", help="what was confirmed")
        done = sub.add_parser("complete", help="worker: report the Task finished", description="Called by a worker when its Task has finished.")
        done.add_argument("task", type=int, help="id of the Task that finished")
        done.add_argument("--result", default="", help="what the Task hands back; a Sweep's findings as JSON")
        fail = sub.add_parser("fail", help="worker: report the Task could not finish", description="Called by a worker when its Task ended without finishing. The Task is cancelled with the reason; it is never reported as done.")
        fail.add_argument("task", type=int, help="id of the Task that failed")
        fail.add_argument("--reason", required=True, help="why it failed, in words that hold no private data")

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
        elif action == "pause-discovery":
            initiative.pause_discovery()
        elif action == "resume-discovery":
            initiative.resume_discovery()
        elif action == "security-sweep":
            queued = security_sweeps.queue_now(security_sweeps.load_settings(), options["repo"] or None, now=timezone.now())
            self.stdout.write(f"queued {queued.repo}" if queued else "nothing queued")
        elif action == "cancel":
            self.stdout.write("cancelled" if scheduler.cancel(task) else "nothing to cancel")
        elif action == "priority":
            self.stdout.write("set" if scheduler.reprioritize(task, options["value"]) else "nothing to change")
        elif action == "override":
            self.stdout.write("set" if scheduler.set_override(task, on=not options["off"]) else "nothing to change")
        elif action == "lane":
            self.stdout.write("set" if scheduler.set_lane(task, options["name"]) else "nothing to change")
        elif action == "heartbeat":
            scheduler.heartbeat(task)
        elif action == "progress":
            scheduler.record_progress(task, options["note"])
        elif action == "complete":
            scheduler.complete(task, result=options["result"])
        elif action == "fail":
            scheduler.fail(task, reason=options["reason"])

    def _run(self, once: bool, interval: int) -> None:
        """Checks surviving workers before anything replays, then passes every `interval` seconds."""
        me = f"{socket.gethostname()}:{os.getpid()}"
        recovering = scheduler.begin_recovery()
        self.stdout.write(f"{me}: {recovering} running Task(s) to recover")
        while True:
            started = scheduler.tick(me)
            try:
                rollout.step()
            except Exception as e:  # a GitHub or executor failure must never stop the scheduler; the next pass repeats the step
                self.stderr.write(f"rollout: {type(e).__name__}")
            try:
                retirement.step(retirement.HostPorts(), FACTORY_REPO)
            except Exception as e:  # the same rule: the deletions repeat on the next pass
                self.stderr.write(f"retirement: {type(e).__name__}")
            try:
                gate.step()
            except Exception as e:  # the same rule: a failed pass repeats on the next one
                self.stderr.write(f"gate: {type(e).__name__}")
            if started:
                self.stdout.write(f"started {started}")
            if once:
                return
            time.sleep(interval)
