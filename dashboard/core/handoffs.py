"""Handoffs: private structured checkpoints that let either provider resume work without the other's conversation history.

A handoff is one JSON file under `FACTORY_HANDOFF_DIR` (default `~/.factory/handoffs`), never a transcript or a credential. Files rather
than database rows, so they are written and read offline and survive the dashboard's integration being switched off (`FACTORY_SESSIONS=off`):
a person can then read them and continue by hand. Resuming checks the handoff against the real workspace and GitHub instead of trusting it.
A resume that could not reach GitHub, or found GitHub ahead of the handoff, leaves the handoff `pending`: claiming or publishing through
the factory is refused until `reconcile` verifies it again.
"""

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .github import Client, GitHubError

KINDS = frozenset({"milestone", "interruption", "handover"})
HISTORY = 1000  # commits of history a resume can measure the move of HEAD against
RULE_GLOBS = ("CLAUDE.md", "AGENTS.md", "GLOSSARY.md", "CODING_STANDARDS.md", "conventions/*.md", "docs/adr/*.md")


class HandoffError(Exception):
    """A handoff that cannot be saved or found."""


def disabled() -> bool:
    """Whether the session integration is switched off: handoffs stay readable and writable, nothing talks to the dashboard."""
    return os.environ.get("FACTORY_SESSIONS", "").lower() in {"off", "0", "false"}


def store() -> Path:
    """The private directory holding handoffs, created owner-only."""
    path = Path(os.environ.get("FACTORY_HANDOFF_DIR") or Path.home() / ".factory" / "handoffs")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _git(workdir: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(workdir), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.is_file() else ""


def _digests(workdir: Path, paths: list[str]) -> dict[str, str]:
    return {p: _digest(workdir / p) for p in sorted(paths)}


def _rules(workdir: Path) -> dict[str, str]:
    found = {str(p.relative_to(workdir)) for pattern in RULE_GLOBS for p in workdir.glob(pattern)}
    return _digests(workdir, sorted(found))


def workspace_facts(workdir: Path, *, artifacts: list[str] | None = None) -> dict[str, Any]:
    """What a workspace holds that a handoff records and a resume compares: branch, head, dirty files, rule and artifact digests, and recent history.

    `bin/factory-session` computes the same facts by the same rules in the session's own directory when the dashboard runs on another host,
    and sends them as JSON; `history` lets the dashboard's host tell how far HEAD moved without the workspace.
    """
    return {
        "branch": _git(workdir, "rev-parse", "--abbrev-ref", "HEAD"), "head": _git(workdir, "rev-parse", "HEAD"),
        "dirty": _git(workdir, "status", "--porcelain").splitlines(), "rules": _rules(workdir), "artifacts": _digests(workdir, artifacts or []),
        "history": _git(workdir, "rev-list", f"-n{HISTORY}", "HEAD").split(),
    }


def save(*, session: str, provider: str, repo: str, kind: str, summary: str, workdir: Path | None = None, decisions: list[str] | None = None,
         artifacts: list[str] | None = None, pr: int | None = None, facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Writes a checkpoint of the session's progress and returns it. Needs no network. `facts` are the workspace's, read where it is."""
    if kind not in KINDS:
        raise HandoffError(f"kind must be one of {', '.join(sorted(KINDS))}")
    if not summary.strip():
        raise HandoffError("a handoff needs a summary of what is done and what is next")
    if facts is None:
        facts = workspace_facts(workdir or Path("."), artifacts=artifacts)
    now = datetime.now(UTC)
    handoff = {
        "id": f"{now:%Y%m%dT%H%M%S%f}-{provider}", "saved_at": now.isoformat(), "session": session, "provider": provider, "repo": repo,
        "kind": kind, "summary": summary, "decisions": decisions or [], "pr": pr,
        "branch": facts.get("branch", ""), "head": facts.get("head", ""), "dirty": list(facts.get("dirty", [])),
        "rules": dict(facts.get("rules", {})), "artifacts": dict(facts.get("artifacts", {})),
        "reconcile": "none", "resumed_by": "", "resumed_by_provider": "",
    }
    _write(handoff)
    return handoff


def _write(handoff: dict[str, Any]) -> None:
    path = store() / f"{handoff['id']}.json"
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(handoff, f, indent=2, sort_keys=True)
    tmp.replace(path)


def all_handoffs(*, repo: str | None = None) -> list[dict[str, Any]]:
    """Every handoff, newest first, for one repo or all."""
    rows = []
    for path in store().glob("*.json"):
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if repo is None or row.get("repo") == repo:
            rows.append(row)
    return sorted(rows, key=lambda r: r["saved_at"], reverse=True)


def find(handoff_id: str, *, repo: str) -> dict[str, Any]:
    """The named handoff, or the newest one for the repo."""
    rows = all_handoffs(repo=repo)
    if handoff_id:
        rows = [r for r in rows if r["id"] == handoff_id or r["session"] == handoff_id]
    if not rows:
        raise HandoffError("no handoff found")
    return rows[0]


@dataclass
class Report:
    """What resuming found. `pending` blocks claiming and publishing until a reconcile passes."""

    handoff: dict[str, Any]
    workspace: list[str] = field(default_factory=list)
    changed_rules: list[str] = field(default_factory=list)
    changed_artifacts: list[str] = field(default_factory=list)
    github: str = ""
    conflict: bool = False
    offline: bool = False

    @property
    def pending(self) -> bool:
        """Whether claiming or publishing must wait for a reconcile."""
        return self.conflict or self.offline

    def lines(self) -> list[str]:
        """The report as the lines a resuming session reads."""
        h = self.handoff
        out = [f"handoff {h['id']} ({h['kind']}, {h['provider']} session {h['session']}, {h['saved_at']})", f"summary: {h['summary']}"]
        out += [f"unresolved decision: {d}" for d in h["decisions"]]
        out += [f"rule changed since: {p}" for p in self.changed_rules]
        out += [f"artifact changed since: {p}" for p in self.changed_artifacts]
        out += [f"workspace: {w}" for w in self.workspace]
        out.append(f"github: {self.github}")
        out.append("status: PENDING, reconcile before claiming or publishing" if self.pending else "status: verified")
        return out


def verify(handoff: dict[str, Any], workdir: Path | None, client: Client | None, *, facts: dict[str, Any] | None = None) -> Report:
    """Compares the handoff with the workspace, the rules and artifacts as they are now, and GitHub. A missing client or network is offline.

    `facts` are the workspace's as `workspace_facts` reads them, sent from the session's own host; without them `workdir` is read here.
    """
    report = Report(handoff)
    if facts is None:
        facts = workspace_facts(workdir or Path("."), artifacts=list(handoff["artifacts"]))
    head, branch = facts.get("head", ""), facts.get("branch", "")
    if branch != handoff["branch"]:
        report.workspace.append(f"on branch {branch or 'none'}, the handoff was on {handoff['branch']}")
    if head != handoff["head"]:
        history = list(facts.get("history", []))
        ahead = history.index(handoff["head"]) if handoff["head"] in history else 0
        report.workspace.append(f"HEAD moved: {ahead} new commit(s) since" if ahead else "HEAD is not a descendant of the handoff's commit")
    dirty = list(facts.get("dirty", []))
    if dirty:
        report.workspace.append(f"{len(dirty)} uncommitted change(s)")
    if not report.workspace:
        report.workspace.append("matches the handoff")
    now_rules = facts.get("rules", {})
    report.changed_rules = sorted(p for p in now_rules.keys() | handoff["rules"].keys() if now_rules.get(p) != handoff["rules"].get(p))
    now_art = facts.get("artifacts", {})
    report.changed_artifacts = sorted(p for p, d in handoff["artifacts"].items() if now_art.get(p, "") != d)
    _check_github(report, head, client)
    return report


def _check_github(report: Report, local_head: str, client: Client | None) -> None:
    handoff = report.handoff
    if client is None:
        report.offline, report.github = True, "not checked: no GitHub access"
        return
    owner = handoff["repo"].split("/")[0]
    try:
        prs = client.get(f"/repos/{handoff['repo']}/pulls?head={owner}:{handoff['branch']}&state=all")
    except (GitHubError, OSError) as e:
        report.offline, report.github = True, f"not checked: unreachable ({type(e).__name__})"
        return
    if not prs:
        report.github = f"no pull request for {handoff['branch']}" + (f", but the handoff recorded #{handoff['pr']}" if handoff["pr"] else "")
        report.conflict = bool(handoff["pr"])
        return
    pr = prs[0]
    remote = pr["head"]["sha"]
    state = "merged" if pr.get("merged_at") else pr["state"]
    report.github = f"PR #{pr['number']} is {state}, head {remote[:9]}"
    if state != "open" and handoff["kind"] != "handover":
        report.conflict = True
    if remote not in (handoff["head"], local_head):
        report.conflict = True
        report.github += ": GitHub has progress this workspace and the handoff lack"


def resume(handoff_id: str, *, repo: str, as_session: str, as_provider: str, workdir: Path | None, client: Client | None,
           facts: dict[str, Any] | None = None) -> Report:
    """Verifies a handoff for a new session, which may be the other provider, and records the resume. Never trusts the handoff alone."""
    handoff = find(handoff_id, repo=repo)
    report = verify(handoff, workdir, client, facts=facts)
    handoff.update(resumed_by=as_session, resumed_by_provider=as_provider, reconcile="pending" if report.pending else "done")
    _write(handoff)
    return report


def reconcile(handoff_id: str, *, repo: str, workdir: Path | None, client: Client | None, outcome: str = "", facts: dict[str, Any] | None = None) -> Report:
    """Verifies again after reconnecting. Passing clears the block; a conflict needs `outcome`, the Owner's or session's note of how it was settled."""
    handoff = find(handoff_id, repo=repo)
    report = verify(handoff, workdir, client, facts=facts)
    if report.offline:
        return report
    if report.conflict and not outcome.strip():
        return report
    handoff.update(reconcile="done", outcome=outcome[:300])
    _write(handoff)
    report.conflict = False
    return report


def pending_for(session: str, repo: str) -> list[str]:
    """Ids of handoffs this session resumed that still await reconciliation: while any exist it may not claim or publish."""
    return [h["id"] for h in all_handoffs(repo=repo) if h.get("resumed_by") == session and h.get("reconcile") == "pending"]
