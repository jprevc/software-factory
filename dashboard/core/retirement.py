"""Retirement (Stage 8, #441): one Owner approval publishes the workflow change, then the unused variables are deleted.

The Owner's exact approval of the workflow change (`host/factory-publish`, ADR 0014) is the only manual gate, and the Now list shows it as one
entry. Nothing is deleted until that approval has been spent on a publication *and* the merged tree no longer contains the retired workflows.
A variable is deleted only when the inventory (`docs/retirement.md`) lists it and nothing in the live tree reads it any more.
Secrets and credentials are never deleted here: no agent token can, so the entry lists them by name with the one `gh secret delete` command
per repo for the Owner's own session.
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = "docs/retirement.md"
RETIRED_WORKFLOWS = (".github/workflows/update.yml", ".github/workflows/sweep.yml")
SCAN = (".github", "host", "dashboard/core", "skills", "scripts", "systemd", "bin")
_BACKTICKED = re.compile(r"`([A-Z][A-Z0-9_]{2,})`")
_SECTION = re.compile(r"^## (.+)$", re.M)


class Ports(Protocol):
    """What retirement does outside its own logic: tests stand in for these."""

    def repos(self) -> list[str]:
        """The repos in `run-targets`."""

    def has_variable(self, repo: str, name: str) -> bool:
        """Whether the repo still has the variable."""

    def delete_variable(self, repo: str, name: str) -> None:
        """Deletes the variable with the Dashboard app."""


@dataclass(frozen=True)
class Plan:
    """What retirement would do now."""

    unused: list[str] = field(default_factory=list)  # variables nothing reads: to delete after approval
    kept: list[str] = field(default_factory=list)  # variables something still reads
    secrets: list[str] = field(default_factory=list)  # secrets nothing reads: the Owner deletes them
    pending_publication: bool = False  # the retired workflows are still in the tree


def inventory_names(text: str, section: str) -> list[str]:
    """The names in the first column of the inventory's `## section` table, in order."""
    parts = _SECTION.split(text)
    body = next((parts[i + 1] for i in range(1, len(parts) - 1, 2) if parts[i].strip().startswith(section)), "")
    names = []
    for line in body.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells and (m := _BACKTICKED.fullmatch(cells[0])):
            names.append(m[1])
    return names


def read_tree(root: Path) -> str:
    """The text of every file the live factory could read a variable or secret from."""
    out = []
    for top in SCAN:
        for path in sorted((root / top).rglob("*")) if (root / top).is_dir() else []:
            if path.is_file() and "node_modules" not in path.parts and "tests" not in path.parts and "__pycache__" not in path.parts:
                try:
                    out.append(path.read_text())
                except (OSError, UnicodeDecodeError):
                    continue
    return "\n".join(out)


def in_use(name: str, tree: str) -> bool:
    """True when something in the tree reads the name."""
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", tree) is not None


def plan(*, root: Path | None = None) -> Plan:
    """The variables and secrets the inventory lists that nothing in the live tree reads, and whether the workflow change is still unpublished."""
    root = root or ROOT
    text = (root / INVENTORY).read_text()
    tree = read_tree(root)
    variables, secrets = inventory_names(text, "Variables"), inventory_names(text, "Secrets")
    return Plan(unused=[v for v in variables if not in_use(v, tree)], kept=[v for v in variables if in_use(v, tree)],
                secrets=[s for s in secrets if not in_use(s, tree)],
                pending_publication=any((root / f).exists() for f in RETIRED_WORKFLOWS))


def audit_path() -> Path:
    """`factory-publish`'s audit log."""
    return Path(os.environ.get("FACTORY_PUBLISH_AUDIT") or Path.home() / ".local" / "state" / "factory-relay" / "publish-audit.jsonl")


def approved(audit: Path, repo: str) -> bool:
    """True when the Owner's approval was spent on a publication to the repo: the audit holds a `published` line for it."""
    try:
        lines = audit.read_text().splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("outcome") == "published" and rec.get("repository") == repo.lower() and rec.get("approver"):
            return True
    return False


def secret_commands(secrets: list[str], repos: list[str]) -> list[str]:
    """One `gh secret delete` command per repo, naming every unused secret; never a value."""
    names = " ".join(secrets)
    return [f"for s in {names}; do gh secret delete $s --repo {r}; done" for r in repos] if secrets else []


def step(ports: Ports, repo: str, *, audit: Path | None = None, root: Path | None = None) -> list[tuple[str, str]]:
    """Deletes the unused variables on every repo that still has them and returns what it deleted.

    Nothing happens without a spent approval, nor while the retired workflows are still in the tree, nor for a variable something reads.
    """
    if not approved(audit or audit_path(), repo):
        return []
    root = root or ROOT
    p = plan(root=root)
    if p.pending_publication:
        return []
    tree = read_tree(root)
    done = []
    for name in p.unused:
        if in_use(name, tree):  # re-checked against the tree at deletion time
            continue
        for r in ports.repos():
            if ports.has_variable(r, name):
                ports.delete_variable(r, name)
                done.append((r, name))
    return done


class HostPorts:  # pragma: no cover - the live ports reach GitHub; the fixtures stand in for them
    """The Dashboard app deletes the variables."""

    def _client(self):  # type: ignore[no-untyped-def]
        from . import model_setting

        return model_setting.make_client()

    def repos(self) -> list[str]:
        """The repos in `run-targets`."""
        from . import learn

        return learn.run_targets()

    def has_variable(self, repo: str, name: str) -> bool:
        """Whether the repo has the variable."""
        return self._client().get_variable(repo, name) is not None

    def delete_variable(self, repo: str, name: str) -> None:
        """Deletes it."""
        self._client().delete_variable(repo, name)
