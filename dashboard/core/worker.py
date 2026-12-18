"""The disposable worker a Task runs in: one detached process the scheduler can find again after its own restart.

A worker is named by a ref, `<pid>:<start time>`. The start time keeps a recycled pid from passing for the worker.
"""

import os
import shlex
import signal
import subprocess
from pathlib import Path

from .models import Task

COMMAND_ENV = "FACTORY_WORKER_COMMAND"


class WorkerError(Exception):
    """The worker could not be started."""


def read_start_time(pid: int) -> str | None:
    """Returns the process's start time in clock ticks since boot, or None when no live process has this pid."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    fields = stat.rsplit(")", 1)[1].split()  # the name in field 2 may hold spaces and brackets
    if fields[0] == "Z":
        return None  # exited, waiting to be reaped
    return fields[19]


def start(task: Task) -> str:
    """Starts a detached worker for the Task from the command in $FACTORY_WORKER_COMMAND and returns its ref."""
    command = os.environ.get(COMMAND_ENV, "")
    if not command:
        raise WorkerError(f"${COMMAND_ENV} is not set")
    env = {**os.environ, "FACTORY_TASK_ID": str(task.pk), "FACTORY_TASK_REPO": task.repo, "FACTORY_TASK_NUMBER": str(task.number)}
    try:
        process = subprocess.Popen(shlex.split(command), env=env, start_new_session=True, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise WorkerError(str(e)) from e
    return f"{process.pid}:{read_start_time(process.pid) or ''}"


def is_alive(ref: str) -> bool | None:
    """True when the worker is running, False when it is gone, None when the ref is unreadable and nobody can tell."""
    pid, _, started = ref.partition(":")
    if not pid.isdigit() or not started:
        return None
    return read_start_time(int(pid)) == started


def stop(ref: str) -> None:
    """Asks this one worker to end, if it is still the process the ref names; no other process is touched."""
    if is_alive(ref):
        os.kill(int(ref.partition(":")[0]), signal.SIGTERM)
