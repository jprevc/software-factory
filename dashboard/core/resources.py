"""How much CPU, memory and disk the application host has free right now, as fractions from 0 to 1.

A reading that cannot be taken is None, never a full machine and never an empty one: the decision then blocks on it.
"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

WORKSPACE_ENV = "FACTORY_WORKSPACE_DIR"  # where workers write; the disk reading looks at the filesystem holding it


@dataclass(frozen=True)
class Headroom:
    """The free share of each resource, or None where it could not be read."""

    cpu_free: float | None
    memory_free: float | None
    disk_free: float | None


def read_cpu_free() -> float | None:
    """Returns the share of CPU not in use, from the one-minute load average over the core count, or None when unreadable."""
    try:
        load = os.getloadavg()[0]
    except OSError:
        return None
    return max(0.0, 1.0 - load / (os.cpu_count() or 1))


def read_memory_free() -> float | None:
    """Returns the share of memory available to new processes, from /proc/meminfo, or None when unreadable."""
    try:
        lines = Path("/proc/meminfo").read_text().splitlines()
    except OSError:
        return None
    values = {line.split(":")[0]: int(line.split(":")[1].split()[0]) for line in lines if ":" in line and line.split(":")[1].split()}
    if not values.get("MemTotal") or "MemAvailable" not in values:
        return None
    return values["MemAvailable"] / values["MemTotal"]


def read_disk_free() -> float | None:
    """Returns the free share of the filesystem holding the workspaces, or None when it cannot be measured."""
    try:
        usage = shutil.disk_usage(os.environ.get(WORKSPACE_ENV) or Path.home())
    except OSError:
        return None
    return usage.free / usage.total if usage.total else None


def read() -> Headroom:
    """Returns the host's current headroom."""
    return Headroom(read_cpu_free(), read_memory_free(), read_disk_free())
