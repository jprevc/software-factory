"""The rollout: the factory moves routes from the hosted router to the local executor by itself, and the Owner supervises through the inbox (ADR 0028).

For each repo in `run-targets` it takes the routes `triage`, `steward`, `implement` in that order. lead-finder goes first: another repo starts a
route only after lead-finder proved it. A route is cut over (the `FACTORY_LOCAL_ROUTES` variable, then `factory-execute cutover`), its reconcile list
settled, and proven after N clean local runs. A failed, stuck or duplicated run before that rolls the route back and holds it on every repo.

Every side effect goes through `Ports`, and the step that is about to run is stored first (`RolloutRoute.step`), so a restart repeats a step
that is idempotent and never skips one. The rollout reads only the executor's own output and the variable: no GitHub comment, title or body reaches it.
"""

import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from django.db import IntegrityError

from . import config, learn
from .collect import bump_stamp
from .models import RolloutControl, RolloutRoute, RolloutRun

ROUTES = ("triage", "steward", "implement")
LEAD = "lead-finder"
VARIABLE = "FACTORY_LOCAL_ROUTES"
STATES = {"waiting": "Waiting", "cutting_over": "Cutting over", "proving": "Proving", "proven": "Proven", "rolled_back": "Rolled back"}
_SAFE = re.compile(r"reconcile: #(\d+): agent-working was left on")
_BRANCH = re.compile(r"reconcile: agent/\d+: a branch with no PR")
_NOTHING = "reconcile: nothing was left mid-way"
_PENDING = re.compile(r"pending: PR #(\d+) keeps its unanswered Owner feedback")
RUN_TIMEOUT = 3900  # a cutover waits up to an hour for the hosted jobs of the route


@dataclass(frozen=True)
class Result:
    """What one `factory-execute` call printed and whether it succeeded."""

    ok: bool
    lines: list[str]


class Ports(Protocol):
    """Everything the rollout does outside its own database: tests stand in for these."""

    def repos(self) -> list[str]:
        """The repos in `run-targets`."""

    def get_routes(self, repo: str) -> list[str]:
        """The routes `FACTORY_LOCAL_ROUTES` lists on the repo."""

    def set_routes(self, repo: str, routes: list[str]) -> None:
        """Writes the variable with the Dashboard app; an empty list deletes it."""

    def execute(self, action: str, repo: str, route: str) -> Result:
        """Runs `factory-execute cutover` or `rollback`."""

    def release(self, repo: str, number: int) -> bool:
        """Clears a stale `agent-working` label so the issue is replayed."""

    def outcomes(self) -> list[dict[str, Any]]:
        """The executor's record of its local runs, oldest first."""


def control() -> RolloutControl:
    """The rollout's one control row."""
    return RolloutControl.objects.get_or_create(pk=1)[0]


def is_enabled() -> bool:
    """True when the Owner switched the rollout on."""
    return RolloutControl.objects.filter(pk=1, enabled=True).exists()


def set_enabled(on: bool) -> None:
    """The Owner's one switch. Off pauses the rollout between steps; a route that is cut over stays so."""
    RolloutControl.objects.update_or_create(pk=1, defaults={"enabled": on})
    bump_stamp()


def resume_route(route: str) -> bool:
    """The Owner lets a held route start again on every repo, from waiting. Returns whether it was held."""
    ctl = control()
    if route not in ctl.held:
        return False
    ctl.held = {k: v for k, v in ctl.held.items() if k != route}
    ctl.save(update_fields=["held"])
    RolloutRoute.objects.filter(route=route, state=RolloutRoute.State.ROLLED_BACK).update(state=RolloutRoute.State.WAITING, clean_runs=0, reason="", step="")
    RolloutRun.objects.filter(route=route, judged=False).update(judged=True)  # what ran before the hold does not count again
    bump_stamp()
    return True


def resume_repo(repo: str) -> bool:
    """The Owner settled what the reconcile list held: the repo's rollout goes on. Returns whether it was paused."""
    changed = RolloutRoute.objects.filter(repo=repo, paused=True).update(paused=False, reason="")
    bump_stamp()
    return bool(changed)


def order(repos: list[str]) -> list[str]:
    """lead-finder first, then the rest as `run-targets` lists them."""
    return sorted(repos, key=lambda r: r.split("/")[-1].lower() != LEAD)


def _is_lead(repo: str) -> bool:
    return repo.split("/")[-1].lower() == LEAD


def _row(repo: str, route: str) -> RolloutRoute:
    return RolloutRoute.objects.get_or_create(repo=repo, route=route)[0]


def _can_start(row: RolloutRoute, ctl: RolloutControl, repos: list[str]) -> str:
    """Why this waiting route may not start yet, or "" when it may."""
    if row.route in ctl.held:
        return "held"
    if RolloutRoute.objects.filter(repo=row.repo, paused=True).exists():
        return "paused"
    earlier = ROUTES[: ROUTES.index(row.route)]
    if RolloutRoute.objects.filter(repo=row.repo, route__in=earlier).exclude(state__in=[RolloutRoute.State.PROVEN, RolloutRoute.State.ROLLED_BACK]).exists():
        return "earlier"
    if not _is_lead(row.repo):
        lead = [r for r in repos if _is_lead(r)]
        if not lead or not RolloutRoute.objects.filter(repo=lead[0], route=row.route, state=RolloutRoute.State.PROVEN).exists():
            return "lead"
    return ""


def ingest(ports: Ports) -> int:
    """Stores the executor's new run records, marking one `duplicate` when its work already ran. Returns how many were new."""
    new = 0
    for rec in ports.outcomes():
        try:
            source_id, repo, route = str(rec["id"])[:80], str(rec["repo"])[:100], str(rec["route"])[:12]
            at = datetime.fromisoformat(str(rec["at"]))
            outcome = str(rec["outcome"])
        except (KeyError, ValueError):
            continue
        if route not in ROUTES or outcome not in ("done", "stuck", "failed") or RolloutRun.objects.filter(source_id=source_id).exists():
            continue
        key = str(rec.get("key") or "")[:120]
        wake = rec.get("wake")
        if key and RolloutRun.objects.filter(repo=repo, route=route, key=key, outcome="done").exists():
            outcome = "duplicate"
        try:
            RolloutRun.objects.create(source_id=source_id, repo=repo, route=route, key=key, outcome=outcome, at=at,
                                      wake_seconds=float(wake) if isinstance(wake, int | float) else None)
        except IntegrityError:
            continue
        new += 1
    return new


def _routes_without(routes: list[str], route: str) -> list[str]:
    return [r for r in routes if r != route]


def _roll_back(row: RolloutRoute, why: str, ports: Ports) -> None:
    """Gives the route back to the hosted router, holds it on every repo and tells the Owner once through the inbox (which reads the hold)."""
    ctl = control()
    ctl.held = {**ctl.held, row.route: why[:300]}
    ctl.save(update_fields=["held"])
    RolloutRoute.objects.filter(pk=row.pk).update(state=RolloutRoute.State.ROLLED_BACK, step="rollback", reason=why[:300])
    _finish_rollback(RolloutRoute.objects.get(pk=row.pk), ports)
    bump_stamp()


def _finish_rollback(row: RolloutRoute, ports: Ports) -> None:
    """Stops the poll, then drops the route from the variable. Both repeat safely, so a restart in between runs them again."""
    done = ports.execute("rollback", row.repo, row.route)
    pending = sorted({int(m[1]) for line in done.lines if (m := _PENDING.match(line))})
    note = f"Feedback kept pending on PR {', '.join(f'#{n}' for n in pending)}." if pending else ""
    if not done.ok:
        RolloutRoute.objects.filter(pk=row.pk).update(reason=f"{row.reason} (the executor's rollback failed: stop its poll by hand)"[:300])
    ports.set_routes(row.repo, _routes_without(ports.get_routes(row.repo), row.route))
    RolloutRoute.objects.filter(pk=row.pk).update(step="", note=note)


def _prove(ports: Ports) -> None:
    """Judges the runs reported for routes that are proving: the first bad one rolls its route back, enough clean ones prove it."""
    needed = config.current().rollout_clean_runs
    for run in RolloutRun.objects.filter(judged=False).order_by("at", "id"):
        rows = RolloutRoute.objects.filter(route=run.route, state=RolloutRoute.State.PROVING)
        rows = rows if run.repo == "*" else rows.filter(repo=run.repo)
        if not rows.exists():
            if not RolloutRoute.objects.filter(route=run.route, repo=run.repo, state=RolloutRoute.State.CUTTING_OVER).exists():
                RolloutRun.objects.filter(pk=run.pk).update(judged=True)  # nothing waits on it
            continue
        RolloutRun.objects.filter(pk=run.pk).update(judged=True)
        for row in rows:
            if run.outcome != "done":
                what = {"stuck": "a run got stuck", "duplicate": "work was dispatched twice", "failed": "a poll or run failed"}[run.outcome]
                _roll_back(row, f"While proving {run.route} on {row.repo}: {what}.", ports)
                continue
            clean = row.clean_runs + 1
            RolloutRoute.objects.filter(pk=row.pk).update(clean_runs=clean, **({"state": RolloutRoute.State.PROVEN} if clean >= needed else {}))
    bump_stamp()


def _classify(lines: list[str]) -> tuple[list[int], bool, list[str]]:
    """Splits cutover's reconcile lines into (stale labels safe to clear, whether anything else is unsafe, branches left alone).

    Only the exact wording `factory-execute` prints counts as safe: anything else, whatever it says, holds the repo.
    """
    safe: list[int] = []
    branches: list[str] = []
    unsafe = False
    for line in (x for x in lines if x.startswith("reconcile:")):
        if (m := _SAFE.fullmatch(line)):
            safe.append(int(m[1]))
        elif _BRANCH.fullmatch(line):
            branches.append(line)
        elif line != _NOTHING:
            unsafe = True
    return safe, unsafe, branches


def _cut_over(row: RolloutRoute, ports: Ports) -> None:
    """Advances one route through variable, cutover and reconcile; each step is stored before it runs."""
    State = RolloutRoute.State
    if row.step in ("", "variable"):
        RolloutRoute.objects.filter(pk=row.pk).update(state=State.CUTTING_OVER, step="variable", reason="")
        routes = ports.get_routes(row.repo)
        if row.route not in routes:
            ports.set_routes(row.repo, [*routes, row.route])
        RolloutRoute.objects.filter(pk=row.pk).update(step="cutover")
        row.step = "cutover"
    done = ports.execute("cutover", row.repo, row.route)
    safe, unsafe, branches = _classify(done.lines)
    if not done.ok:
        _roll_back(row, f"The cutover of {row.route} on {row.repo} was refused or failed.", ports)
        return
    note = f"{len(branches)} agent branch(es) with no PR listed and left alone." if branches else ""
    if unsafe:
        RolloutRoute.objects.filter(pk=row.pk).update(paused=True, step="cutover", note=note, reason=f"The reconcile list for {row.route} on {row.repo} holds something only you can settle.")
        return
    if safe:
        released = [n for n in safe if ports.release(row.repo, n)]
        if len(released) != len(safe):
            RolloutRoute.objects.filter(pk=row.pk).update(paused=True, step="cutover", note=note, reason=f"A stale agent-working label on {row.repo} could not be cleared.")
            return
        again = ports.execute("cutover", row.repo, row.route)  # replays what the cleared labels left waiting
        if not again.ok:
            _roll_back(row, f"The replay after clearing stale labels of {row.route} on {row.repo} failed.", ports)
            return
    RolloutRoute.objects.filter(pk=row.pk).update(state=State.PROVING, step="", note=note, clean_runs=0)


def step(*, ports: Ports | None = None) -> None:
    """One pass of the rollout. While the Owner's switch is off it only finishes a rollback begun earlier, so it is safe to call from every scheduler tick."""
    if not is_enabled():
        if RolloutRoute.objects.filter(step="rollback").exists():
            ports = ports or HostPorts()
            for row in RolloutRoute.objects.filter(step="rollback"):
                _finish_rollback(row, ports)
        return
    ports = ports or HostPorts()
    State = RolloutRoute.State
    repos = order(ports.repos())
    for repo in repos:
        for route in ROUTES:
            _row(repo, route)
    ingest(ports)
    for row in RolloutRoute.objects.filter(step="rollback"):  # a restart in the middle of a rollback finishes it first
        _finish_rollback(row, ports)
    _prove(ports)
    ctl = control()
    for row in RolloutRoute.objects.filter(state=State.CUTTING_OVER, paused=False).order_by("id"):  # a restart in the middle of a cutover repeats it
        _cut_over(row, ports)
    for repo in repos:  # at most one new route starts per pass, so one thing at a time is judged
        started = False
        for route in ROUTES:
            row = _row(repo, route)
            if row.state == State.WAITING and not _can_start(row, ctl, repos):
                _cut_over(row, ports)
                started = True
                break
        if started:
            break
    bump_stamp()


def board() -> list[dict[str, Any]]:
    """What the dashboard shows: each repo with its routes and their states, in rollout order."""
    out: dict[str, dict[str, Any]] = {}
    for row in RolloutRoute.objects.all():
        entry = out.setdefault(row.repo, {"repo": row.repo, "routes": [], "paused": ""})
        entry["routes"].append({"route": row.route, "state": row.state, "label": STATES[row.state], "clean_runs": row.clean_runs, "reason": row.reason, "note": row.note})
        if row.paused:
            entry["paused"] = row.reason
    for entry in out.values():
        entry["routes"].sort(key=lambda r: ROUTES.index(r["route"]))
    return sorted(out.values(), key=lambda e: (not _is_lead(e["repo"]), e["repo"]))


# ---- the real ports ----


def _executor() -> list[str]:
    return shlex.split(os.environ.get("FACTORY_EXECUTE_COMMAND") or str(Path(__file__).resolve().parents[2] / "host" / "factory-execute"))


class HostPorts:  # pragma: no cover - the live ports reach GitHub and the executor; the fixtures stand in for them
    """The Dashboard app writes the variable; `factory-execute` does the rest."""

    def repos(self) -> list[str]:
        """The repos in `run-targets`."""
        return learn.run_targets()

    def _client(self) -> Any:
        from . import model_setting

        return model_setting.make_client()

    def get_routes(self, repo: str) -> list[str]:
        """The routes the variable lists."""
        return [r for r in (self._client().get_variable(repo, VARIABLE) or "").split(",") if r]

    def set_routes(self, repo: str, routes: list[str]) -> None:
        """Writes the variable, or deletes it when no route is left."""
        client = self._client()
        if routes:
            client.set_variable(repo, VARIABLE, ",".join(routes))
        else:
            client.delete_variable(repo, VARIABLE)

    def execute(self, action: str, repo: str, route: str) -> Result:
        """Runs the executor; its output is read for the exact lines it prints, nothing else."""
        try:
            done = subprocess.run([*_executor(), action, repo, route], capture_output=True, text=True, timeout=RUN_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            return Result(False, [])
        return Result(done.returncode == 0, done.stdout.splitlines())

    def release(self, repo: str, number: int) -> bool:
        """Clears the stale label through the executor's own token."""
        try:
            return subprocess.run([*_executor(), "release", repo, str(number)], capture_output=True, timeout=300).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def outcomes(self) -> list[dict[str, Any]]:
        """The last records of the executor's outcome file."""
        path = Path(os.environ.get("FACTORY_EXECUTE_OUTCOMES") or Path.home() / ".local" / "state" / "factory-execute" / "outcomes.jsonl")
        try:
            lines = path.read_text().splitlines()[-2000:]
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
        return out
