"""The Owner's one-click approval of a prepared workflow publication (#441), with `host/factory-publish`'s own code.

The page shows what `factory-publish show` shows: the repository, target, base, head, the workflow files and the whole patch with its digest.
Only an explicit Owner POST that names the digest and head the page showed signs an approval, exactly as `factory-publish approve` does, and
publishes it through `factory-publish`'s `publish` (signature, single use, unforced push with `FACTORY_PUBLISH_TOKEN`, audit line). The key and
the token are read here, used by that code and never returned, rendered or logged. The Owner decided this boundary on 2026-12-21 (#441):
the dashboard, behind the Owner gate and the canonical-host check, may use them on that POST and nowhere else.
"""

import datetime as dt
import importlib.machinery
import importlib.util
import json
import os
import subprocess
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

from .local import FACTORY_REPO

SCRIPT = Path(__file__).resolve().parents[2] / "host" / "factory-publish"


@cache
def factory_publish() -> ModuleType:
    """`host/factory-publish` as a module, so the crypto, rules and audit are the CLI's own."""
    loader = importlib.machinery.SourceFileLoader("factory_publish", str(SCRIPT))
    spec = importlib.util.spec_from_loader("factory_publish", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def workdir() -> Path:
    """The prepared checkout the session leaves for the Owner: `FACTORY_PUBLISH_WORKDIR`, default `~/.local/state/factory-relay/publish/software-factory`."""
    return Path(os.environ.get("FACTORY_PUBLISH_WORKDIR") or Path.home() / ".local" / "state" / "factory-relay" / "publish" / "software-factory")


def token() -> str:
    """The push credential: `FACTORY_PUBLISH_TOKEN`, else the file `FACTORY_PUBLISH_TOKEN_FILE` names (default
    `~/.config/factory-relay/publish-token`), stripped. Empty when neither holds one."""
    if value := os.environ.get("FACTORY_PUBLISH_TOKEN", ""):
        return value
    path = Path(os.environ.get("FACTORY_PUBLISH_TOKEN_FILE") or Path.home() / ".config" / "factory-relay" / "publish-token")
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def key_path() -> Path:
    """The approval signing key file, as `factory-publish` reads it."""
    return Path(os.environ.get("FACTORY_PUBLISH_KEY") or Path.home() / ".config" / "factory-relay" / "publish-key")


def audit_path() -> Path:
    """`factory-publish`'s audit log."""
    return Path(os.environ.get("FACTORY_PUBLISH_AUDIT") or Path.home() / ".local" / "state" / "factory-relay" / "publish-audit.jsonl")


def remote_url(repo: str) -> str:
    """Where the push goes: built from the repo, never the workdir's own `origin`, as `factory-publish publish` does."""
    return f"https://github.com/{repo}.git"


def target(path: Path) -> str:
    """The branch to publish to: `FACTORY_PUBLISH_TARGET`, else the workdir's checked-out branch."""
    if value := os.environ.get("FACTORY_PUBLISH_TARGET", ""):
        return value
    p = subprocess.run(["git", "-C", str(path), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "symbolic-ref", "--short", "HEAD"],
                       capture_output=True, text=True)
    return p.stdout.strip()


@dataclass(frozen=True)
class Review:
    """What the page shows: the change, or why there is nothing to approve."""

    change: dict[str, Any] = field(default_factory=dict)
    refusal: str = ""
    published: bool = False  # this exact change was already published with an approval


def already_published(audit: Path, change: dict[str, Any]) -> bool:
    """True when the audit holds a spent or published line for this repository, target, head and digest."""
    try:
        lines = audit.read_text().splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("outcome") in ("spent", "published") and all(rec.get(k) == change[k] for k in ("repository", "target", "head", "digest")):
            return True
    return False


def review() -> Review:
    """`factory-publish`'s `describe` of the prepared workdir for the factory repo, or the plain reason there is none."""
    fp = factory_publish()
    path = workdir()
    if not (path / ".git").exists():
        return Review(refusal="No prepared change: the publication workdir does not exist or is not a git checkout.")
    try:
        change = fp.describe(path, FACTORY_REPO, target(path))
    except fp.Denied as e:
        return Review(refusal=f"Refused: {e}")
    return Review(change=change, published=already_published(audit_path(), change))


def scrub(text: str, *secrets: str) -> str:
    """The text with every secret blanked, so neither the key nor the token can reach the page."""
    for s in secrets:
        if s:
            text = text.replace(s, "[hidden]")
    return text


@dataclass(frozen=True)
class Outcome:
    """What the POST did."""

    ok: bool
    said: str
    head: str = ""


def approve_and_publish(*, digest: str, head: str, approver: str, now: dt.datetime | None = None) -> Outcome:
    """Signs the Owner's approval for exactly the change shown and publishes it once. Refuses, signing nothing, when the change moved."""
    fp = factory_publish()
    seen = review()
    if seen.refusal:
        return Outcome(False, seen.refusal)
    change = seen.change
    if digest != change["digest"] or head != change["head"]:
        return Outcome(False, "Refused: the prepared change differs from the one the page showed. Nothing was signed or pushed; reload and read it again.")
    if seen.published:
        return Outcome(False, "Refused: this change was already published with an approval. Nothing was signed or pushed.")
    path = workdir()
    now = now or dt.datetime.now(dt.UTC)
    try:
        key = key_path().read_bytes().strip()
    except OSError:
        return Outcome(False, "Refused: the publish key could not be read on the host. Nothing was signed or pushed.")
    if not key:
        return Outcome(False, "Refused: the publish key is empty. Nothing was signed or pushed.")
    secret = token()
    if not secret:
        return Outcome(False, "Refused: the publish token could not be read on the host. Nothing was signed or pushed.")
    approval = fp.approve(change, key, approver, now)
    try:
        sha = fp.publish(path, remote_url(FACTORY_REPO), FACTORY_REPO, change["target"], approval, key, {FACTORY_REPO.lower()}, audit_path(), now,
                         secret)
    except fp.Denied as e:
        return Outcome(False, scrub(f"Refused: {e}", key.decode(errors="replace"), secret))
    except OSError as e:
        return Outcome(False, f"Refused: {type(e).__name__} on the host.")
    return Outcome(True, f"Published {sha} to {change['target']}.", sha)
