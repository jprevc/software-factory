"""Codex reviews that a public repo's Claude-only PRs wait for, until the Owner runs them in one interactive session.

Public Codex work stays interactive (`core.capacity.access_denial`), so the local executor queues a request for the PR at its revision
instead of reviewing it. `start_session` prepares one read-only workspace per pending request; `record` stores each verdict against its own
PR and revision and posts it once. Nothing times out into approval: only a recorded verdict is evidence (`state`). Queue length, each
request's age and the Owner's minutes per session are measurements for the dashboard alone: they are in no notification and no comment.
"""

import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils import timezone

from . import capacity_store, inbox
from .models import ReviewRequest, ReviewSession

SEVERITIES = ("critical", "high", "medium", "low", "nit")
MARKER = "<!-- factory-review {revision} -->"
_NAME = re.compile(r"^[\w.-]+/[\w.-]+$")
_REVISION = re.compile(r"^[0-9a-f]{7,64}$")


class Invalid(ValueError):
    """A request or verdict the queue refuses."""


def is_public(repo: str) -> bool:
    """Whether the repo is public: every repo not named in FACTORY_PRIVATE_REPOS is, which is the safe side."""
    return repo not in capacity_store.private_repos()


def queue(repo: str, number: int, revision: str, *, now: datetime | None = None) -> ReviewRequest | None:
    """Queues a review of the PR at `revision`; None for a private repo, which the executor reviews unattended.

    Queueing the same revision again changes nothing, and a recorded verdict is kept. A pending request for another revision goes stale;
    a stale one for this revision (the PR went back to it) is pending again.
    """
    if not _NAME.match(repo) or not _REVISION.match(revision):
        raise Invalid("a review needs owner/name and a hexadecimal revision")
    if not is_public(repo):
        return None
    now = now or timezone.now()
    with transaction.atomic():
        ReviewRequest.objects.filter(repo=repo, number=number, status="pending").exclude(revision=revision).update(status="stale")
        request, created = ReviewRequest.objects.get_or_create(repo=repo, number=number, revision=revision, defaults={"queued_at": now})
        if request.status == "stale":  # the PR went back to a revision no verdict covers: it waits again, and the Owner hears of it again
            ReviewRequest.objects.filter(pk=request.pk).update(status="pending", queued_at=now, notified_at=None)
            request.refresh_from_db()
    return request


def stale(repo: str, number: int, head: str) -> int:
    """Marks the PR's pending requests for any revision other than its current `head` stale. Returns how many."""
    return ReviewRequest.objects.filter(repo=repo, number=number, status="pending").exclude(revision=head).update(status="stale")


def pending() -> list[ReviewRequest]:
    """What still waits for a verdict, oldest first."""
    return list(ReviewRequest.objects.filter(status="pending"))


def state(repo: str, number: int, revision: str) -> str:
    """What the queue knows of the PR at this revision: none, pending, stale, clean or findings.

    A clean review is a recorded verdict with `reviewed` true and no findings. A request with no verdict is never clean, however long it waits.
    """
    request = ReviewRequest.objects.filter(repo=repo, number=number, revision=revision).first()
    return request.status if request is not None else "none"


def approved(repo: str, number: int, revision: str) -> bool:
    """True only when a clean verdict is recorded for this revision."""
    return state(repo, number, revision) == "clean"


def message(request: ReviewRequest) -> tuple[str, str]:
    """The title and body that leave the machine: the PR and what to do, with no queue length, age or minutes."""
    ref = inbox.redact(f"{request.repo}#{request.number}")
    return "Codex review needs you", f"A Codex review waits on {ref}. Start the interactive review session on the dashboard host."


def notify(*, now: datetime | None = None, send: Callable[[str, str, str, bool], None] = inbox.post) -> int:
    """Sends one notification per queued request that has none yet; a failed send is tried again. Returns how many went out."""
    now, sent = now or timezone.now(), 0
    try:
        url = inbox.channel_url()
    except OSError:
        return 0
    if not url:
        return 0
    for request in ReviewRequest.objects.filter(status="pending", notified_at=None):
        title, body = message(request)
        try:
            send(url, title, body, False)
        except (OSError, ValueError):
            continue
        ReviewRequest.objects.filter(pk=request.pk).update(notified_at=now)
        sent += 1
    return sent


def fetch_url(repo: str) -> str:
    """Where a public repo's revisions come from; FACTORY_REVIEW_SOURCE (a template with {repo}) overrides it."""
    return os.environ.get("FACTORY_REVIEW_SOURCE", "https://github.com/{repo}.git").format(repo=repo)


def checkout(repo: str, revision: str, dest: Path) -> None:
    """Checks out exactly `revision` into the new empty directory `dest`, then removes write permission: a reviewer reads, never edits."""
    if dest.exists() and any(dest.iterdir()):
        raise Invalid("a review workspace must start empty")
    dest.mkdir(parents=True, exist_ok=True)

    def git(*args: str) -> str:
        done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=dest, capture_output=True, text=True, check=False)  # noqa: S603, S607
        if done.returncode:
            raise Invalid(f"git {args[0]} failed: {done.stderr.strip()[:200]}")
        return done.stdout

    git("init", "-q")
    git("fetch", "-q", "--no-tags", fetch_url(repo), revision)
    git("checkout", "-q", "--detach", "FETCH_HEAD")
    if git("rev-parse", "HEAD").strip() != git("rev-parse", revision + "^{commit}").strip():
        raise Invalid("the workspace is not at the requested revision")
    for path in sorted(dest.rglob("*"), reverse=True):
        if not path.is_symlink():
            path.chmod(path.stat().st_mode & ~0o222)
    dest.chmod(dest.stat().st_mode & ~0o222)


@dataclass(frozen=True)
class Prepared:
    """One pending request and its own workspace."""

    request: ReviewRequest
    workspace: Path


def workspace_root() -> Path:
    """Where review workspaces go: FACTORY_REVIEW_WORKSPACES, default under the dashboard's state directory."""
    return Path(os.environ.get("FACTORY_REVIEW_WORKSPACES") or Path.home() / ".local/state/factory-dashboard/reviews")


def _remove(path: Path) -> None:
    """Deletes an old workspace, which was made read-only."""
    if path.exists():
        for p in [path, *path.rglob("*")]:
            if not p.is_symlink():
                p.chmod(p.stat().st_mode | 0o700)
        subprocess.run(["rm", "-rf", str(path)], check=True)  # noqa: S603, S607


def start_session(*, root: Path | None = None, now: datetime | None = None,
                  fetch: Callable[[str, str, Path], None] = checkout) -> tuple[ReviewSession, list[Prepared], list[tuple[ReviewRequest, str]]]:
    """Opens one Owner session over every pending request, each with a separate read-only workspace at its own revision.

    A request whose revision cannot be fetched comes back with the reason and stays pending without a workspace.
    """
    now, root = now or timezone.now(), root or workspace_root()
    session = ReviewSession.objects.create(started_at=now)
    ready: list[Prepared] = []
    failed: list[tuple[ReviewRequest, str]] = []
    for request in pending():
        dest = root / f"{request.repo.replace('/', '__')}-{request.number}-{request.revision[:12]}"
        _remove(dest)
        try:
            fetch(request.repo, request.revision, dest)
        except (Invalid, OSError) as e:
            failed.append((request, str(e)))
            continue
        ReviewRequest.objects.filter(pk=request.pk).update(session=session, workspace=str(dest))
        request.refresh_from_db()
        ready.append(Prepared(request, dest))
    if not ready:  # a session with nothing to review costs the Owner nothing and is not measured
        session.delete()
    return session, ready, failed


def end_session(session: ReviewSession, *, now: datetime | None = None) -> ReviewSession:
    """Closes the session: its length is the Owner's minutes. Closing twice keeps the first end."""
    ReviewSession.objects.filter(pk=session.pk, ended_at=None).update(ended_at=now or timezone.now())
    session.refresh_from_db()
    return session


def parse_verdict(data: object) -> tuple[bool, list[dict[str, str]]]:
    """Validates a verdict in config/review-schema.json's shape: (reviewed, findings). Anything else raises Invalid."""
    if not isinstance(data, Mapping) or set(data) != {"reviewed", "findings"} or not isinstance(data["reviewed"], bool) or not isinstance(data["findings"], list):
        raise Invalid("a verdict is {reviewed: bool, findings: [...]}")
    findings: list[dict[str, str]] = []
    for f in data["findings"]:
        if not isinstance(f, Mapping) or set(f) != {"severity", "location", "rationale"} or not all(isinstance(v, str) for v in f.values()):
            raise Invalid("a finding needs a severity, a location and a rationale, all text")
        if f["severity"] not in SEVERITIES:
            raise Invalid(f"a finding's severity is one of {', '.join(SEVERITIES)}")
        findings.append({"severity": f["severity"], "location": f["location"], "rationale": f["rationale"]})
    return data["reviewed"], findings


def render(request: ReviewRequest) -> str:
    """The verdict as the PR comment: findings only, with nothing about the queue."""
    if not request.findings:
        body = "**Independent review (Codex):** no findings."
    else:
        lines = [f"**Independent review (Codex):** {len(request.findings)} finding(s).", ""]
        lines += [f"- **{f['severity']}**: {(f['location'] + ': ') if f['location'].strip() else ''}{f['rationale']}" for f in request.findings]
        body = "\n".join(lines)
    return f"{body}\n\n{MARKER.format(revision=request.revision[:12])}"


def gh_comment(repo: str, number: int, body: str) -> None:  # pragma: no cover - needs the host's GitHub login
    """Posts a PR comment with the `gh` login of the host."""
    subprocess.run(["gh", "pr", "comment", str(number), "-R", repo, "--body", body], check=True, capture_output=True)  # noqa: S603, S607


def record(request: ReviewRequest, verdict: object, *, now: datetime | None = None, post: Callable[[str, int, str], None] = gh_comment) -> str:
    """Records the verdict for this request's own PR and revision, then posts it once. Returns the request's status.

    A stale request refuses a verdict: it is for a revision that is no longer the PR's. `reviewed: false` is no review: the request stays
    pending and its blocked count rises. A request that already has a verdict keeps it.
    """
    reviewed, findings = parse_verdict(verdict)
    now = now or timezone.now()
    with transaction.atomic():
        current = ReviewRequest.objects.select_for_update().get(pk=request.pk)
        if current.status == "stale":
            raise Invalid("this review is for a revision the PR has moved past; review the new one")
        if current.status == "pending" and not reviewed:
            ReviewRequest.objects.filter(pk=current.pk).update(blocked=current.blocked + 1)
        elif current.status == "pending":
            ReviewRequest.objects.filter(pk=current.pk).update(status="findings" if findings else "clean", findings=findings, reviewed_at=now)
    request.refresh_from_db()
    if request.status in ("clean", "findings") and request.posted_at is None:
        post(request.repo, request.number, render(request))
        ReviewRequest.objects.filter(pk=request.pk, posted_at=None).update(posted_at=now)
        request.refresh_from_db()
    return request.status


def record_file(request: ReviewRequest, path: Path, **kw: Any) -> str:
    """Reads a verdict from a JSON file and records it."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise Invalid(f"the verdict file is not readable JSON: {e}") from None
    return record(request, data, **kw)


@dataclass(frozen=True)
class Measurements:
    """The queue's private numbers: for the dashboard, never for GitHub or a notification."""

    length: int
    ages: list[tuple[ReviewRequest, int]]  # each pending request and its age in minutes
    minutes: list[int]  # the Owner's minutes of each closed session
    total_minutes: int


def measure(*, now: datetime | None = None) -> Measurements:
    """Queue length, each pending request's age and the Owner's minutes per closed session."""
    now = now or timezone.now()
    waiting = pending()
    minutes = [round((s.ended_at - s.started_at).total_seconds() / 60) for s in ReviewSession.objects.exclude(ended_at=None) if s.ended_at]
    return Measurements(len(waiting), [(r, max(0, round((now - r.queued_at).total_seconds() / 60))) for r in waiting], minutes, sum(minutes))
