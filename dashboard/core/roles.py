"""The private roles of the Board and the security Sweep, each judged on its own evidence (#517, finishing #321).

`board` and `sweep` in the rollout prove only what they carry: audit and retro, and the pitch Sweep. Incident triage and implementation (#515) and
the security Sweep (#516) have their own opt-ins, so neither flag says anything about them. A role is **local** only when every one of these holds:

- its local opt-in is on (the host's `board-incidents` file for `incident`; `FACTORY_SECURITY_SWEEP` and the host's `security-sweep` file for `security`);
- the hosted job is gated off: the Board's `FACTORY_LOCAL_ROUTES` lists the role (`incident` or `security`), which the Owner's workflow patch reads;
- the last N local runs the executor recorded were clean: done, and with filtered project history (#511, #502) for every repo they read;
- no hosted job of the role started inside those N runs' window: one executor per job, no duplicate.

Anything short of that is a state the Owner can read: `hosted`, `overlap` (both could run), `orphaned` (neither runs), `canary` (too few clean runs),
`blocked` (a bad run or a hosted twin), `unverified` (the hosted runs could not be read). Only `local` lets a workflow be retired. The verdict carries
fixed words and counts: nothing from an incident, finding or log reaches it.
"""

import os
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from . import config, rollout

PRIVATE = ("incident", "security")  # the roles that have their own opt-in and no rollout row
ROLES = ("pitch", "audit", "retro", *PRIVATE)
# The workflow each role runs in while it is hosted, and the roles a workflow carries: it can go only when all of them are local.
WORKFLOW_ROLES = {"sweep.yml": ("pitch",), "board.yml": ("incident", "audit", "retro"), "security-sweep.yml": ("security",)}
ROLE_JOBS = {"incident": re.compile(r"\b(triage|implement)\b"), "security": re.compile(r"security-sweep")}  # job names of a hosted twin
FOLLOWS = {"pitch": "sweep", "audit": "board", "retro": "board"}  # the rollout item whose proof these roles ride on
WORDS = {
    "hosted": "Runs hosted; the local opt-in is off.",
    "overlap": "Both could run: gate the hosted job (list the role in the Board's FACTORY_LOCAL_ROUTES) or switch the local opt-in off.",
    "orphaned": "Nothing runs it: the hosted job is gated off and the local opt-in is off.",
    "canary": "Local and gated; waiting for clean local runs.",
    "blocked": "A local run was bad, lacked history, or a hosted job ran in the same window.",
    "unverified": "The hosted runs could not be read, so a twin cannot be ruled out.",
    "local": "Proven: clean local runs with history and no hosted twin.",
}


@dataclass(frozen=True)
class Verdict:
    """One role's state, how many clean local runs it has and why, in fixed words."""

    role: str
    state: str
    clean: int = 0
    needed: int = 0

    @property
    def reason(self) -> str:
        """The fixed sentence for the state."""
        return WORDS.get(self.state, "")

    @property
    def local(self) -> bool:
        """True when the role is proven local."""
        return self.state == "local"


class Ports(Protocol):
    """What the verdict reads outside its own logic: tests stand in for these."""

    def local_on(self, role: str) -> bool:
        """Whether the role's local opt-in is on."""

    def gated(self, role: str) -> bool:
        """Whether the Board's `FACTORY_LOCAL_ROUTES` lists the role, so the hosted job skips."""

    def outcomes(self) -> list[dict[str, Any]]:
        """The executor's record of its local runs, oldest first."""

    def hosted_runs(self, role: str, since: datetime) -> int | None:
        """How many hosted jobs of the role started since then, or None when they could not be read."""


def _bad(rec: dict[str, Any]) -> bool:
    return rec.get("outcome") != "done" or rec.get("history") is False


def verdict(role: str, ports: Ports, *, needed: int | None = None) -> Verdict:
    """The private role's state from its switches, the executor's records and the hosted runs of the window."""
    needed = needed or config.current().rollout_clean_runs
    local, gated = ports.local_on(role), ports.gated(role)
    if not local and not gated:
        return Verdict(role, "hosted", 0, needed)
    if gated and not local:
        return Verdict(role, "orphaned", 0, needed)
    if local and not gated:
        return Verdict(role, "overlap", 0, needed)
    recs = sorted((r for r in ports.outcomes() if r.get("route") == role), key=lambda r: str(r.get("at", "")))
    streak = 0
    for rec in reversed(recs):
        if _bad(rec):
            break
        streak += 1
    if recs and _bad(recs[-1]):
        return Verdict(role, "blocked", 0, needed)
    if streak < needed:
        return Verdict(role, "canary", streak, needed)
    try:
        since = datetime.fromisoformat(str(recs[-needed]["at"]))
    except (ValueError, KeyError):
        return Verdict(role, "unverified", streak, needed)
    twins = ports.hosted_runs(role, since)
    if twins is None:
        return Verdict(role, "unverified", streak, needed)
    return Verdict(role, "blocked" if twins else "local", streak, needed)


def verdicts(ports: Ports) -> dict[str, Verdict]:
    """Every role's verdict. The roles that ride a rollout item are `local` or `hosted` as that item is; the private ones are judged here."""
    out = {role: Verdict(role, "local" if rollout.authority(item) == "local" else "hosted") for role, item in FOLLOWS.items()}
    for role in PRIVATE:
        out[role] = verdict(role, ports)
    return out


def retirable(found: dict[str, Verdict]) -> list[str]:
    """The hosted workflows whose every role is proven local: the only ones the retirement may remove."""
    return [wf for wf, roles in WORKFLOW_ROLES.items() if all(found[r].local for r in roles)]


def holding(found: dict[str, Verdict]) -> dict[str, list[str]]:
    """For each workflow that cannot go yet, the roles that hold it back."""
    return {wf: [r for r in roles if not found[r].local] for wf, roles in WORKFLOW_ROLES.items() if not all(found[r].local for r in roles)}


def report(found: dict[str, Verdict]) -> list[str]:
    """One plain line per role for the dashboard, `manage.py roles` and the retirement check."""
    return [f"{v.role}: {v.state} ({v.clean}/{v.needed} clean) - {v.reason}" if v.needed else f"{v.role}: {v.state} - {v.reason}" for v in found.values()]


def authority(role: str, found: dict[str, Verdict]) -> str:
    """`local` when the role is proven local, else `hosted`: the one answer the inventory prints."""
    return "local" if found[role].local else "hosted"


# ---- the real ports ----


def _config_file(env: str, name: str) -> Path:
    return Path(os.environ.get(env) or Path.home() / ".config" / "factory-relay" / name)


def opted_in(role: str, board: str, told: dict[str, Any] | None, sweep_on: bool) -> bool | None:
    """Whether the executor's own account opts `board` in for `role`, from what `factory-execute optins` told (None: it could not be asked).
    Both halves count, as the executor enforces both: the role's own file names the Board, and the Owner's board-targets authorize it."""
    if told is None:
        return None
    board = board.lower()
    if not board or board not in {str(b).lower() for b in told.get("boards", [])}:
        return False
    if role == "incident":
        return board in {str(b).lower() for b in told.get("incident", [])}
    return sweep_on and str(told.get("security", "")).lower() == board


class HostPorts:  # pragma: no cover - the live ports read the host's files and GitHub; the fixtures stand in for them
    """Reads the opt-in files, the Board's variable and the executor's outcome file; counts hosted jobs with `gh`."""

    def __init__(self) -> None:
        self._rollout = rollout.HostPorts()

    def _board(self) -> str:
        return rollout.board_repo()

    def local_on(self, role: str) -> bool:
        """The role's own opt-in, the one the executor and the scheduler read."""
        from . import security_sweeps

        board = self._board().lower()
        told = opted_in(role, board, self._rollout.optins(), role == "incident" or security_sweeps.load_settings().on)
        if told is not None:  # the executor's own account answered: the dashboard's home says nothing about it
            return told
        if role == "incident":
            try:
                return board != "" and board in {x.strip().lower() for x in _config_file("FACTORY_EXECUTE_BOARD_INCIDENTS", "board-incidents").read_text().splitlines()}
            except OSError:
                return False
        host = _config_file("FACTORY_EXECUTE_SECURITY_SWEEP", "security-sweep")
        try:
            return security_sweeps.load_settings().on and host.read_text().strip().lower() == board != ""
        except OSError:
            return False

    def gated(self, role: str) -> bool:
        """Whether the Board's variable lists the role."""
        board = self._board()
        return bool(board) and role in self._rollout.get_routes(board)

    def outcomes(self) -> list[dict[str, Any]]:
        """The executor's outcome file."""
        return self._rollout.outcomes()

    def hosted_runs(self, role: str, since: datetime) -> int | None:
        """Hosted jobs of the role that ran (were not skipped) on the Board since `since`; None when `gh` cannot read them."""
        board = self._board()
        if not board:
            return None
        try:
            stamp = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            query = f'.workflow_runs[] | select(.created_at >= "{stamp}") | .id'
            out = subprocess.run(["gh", "api", "--paginate", "--method", "GET", f"repos/{board}/actions/runs", "-q", query],
                                 capture_output=True, text=True, timeout=120, check=True).stdout.split()
            twins = 0
            for run_id in out[:200]:
                jobs = subprocess.run(["gh", "api", "--method", "GET", f"repos/{board}/actions/runs/{run_id}/jobs", "-q", '.jobs[] | select(.conclusion != "skipped") | .name'],
                                      capture_output=True, text=True, timeout=60, check=True).stdout.splitlines()
                twins += any(ROLE_JOBS[role].search(j) for j in jobs)
            return twins
        except (OSError, subprocess.SubprocessError):
            return None
