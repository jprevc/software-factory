"""Observe GitHub work and queue it as Tasks, without starting any agent.

A signed notification only names an issue; polling names every open one. Both end in `sync_issue`,
which reads the issue from GitHub and settles its Tasks, so repeats and races converge on one Task per request.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import triage
from .github import Client, GitHubError
from .models import Delivery, Task

READY_LABEL = "ready-for-agent"
PARKED_LABEL = "parked"
DECISION_LABEL = "wayfinder"  # a planning decision: closing it never starts implementation
REQUEST_PREFIX = "factory:"  # an Owner comment that starts with this asks for more work on the issue
ISSUE_EVENTS = {"issues": "issue", "issue_comment": "issue", "pull_request": "pull_request"}


def signature_ok(secret: bytes, body: bytes, header: str) -> bool:
    """True when `header` is GitHub's HMAC-SHA256 of `body` under `secret`; an empty secret never matches."""
    if not secret:
        return False
    want = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want.encode(), header.encode())


def notified_issue(event: str, payload: object) -> tuple[str, int] | None:
    """The (repo, issue number) a notification names, or None when it names nothing we watch."""
    section = ISSUE_EVENTS.get(event)
    if section is None or not isinstance(payload, dict):
        return None
    repo = (payload.get("repository") or {}).get("full_name")
    obj = payload.get(section)
    number = obj.get("number") if isinstance(obj, dict) else None
    if not isinstance(repo, str) or repo.count("/") != 1:
        return None
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return None
    return repo, number


def record_delivery(delivery_id: str, repo: str, number: int) -> bool:
    """Keep a wakeup for the scheduler; False when this delivery was already seen (a redelivery)."""
    try:
        with transaction.atomic():
            Delivery.objects.create(delivery_id=delivery_id, repo=repo, number=number, received_at=timezone.now())
    except IntegrityError:
        return False
    return True


@dataclass(frozen=True)
class Request:
    """One thing the Owner asked for on an issue."""

    request_id: str
    text: str


@dataclass(frozen=True)
class Snapshot:
    """An issue as GitHub reports it now, cut down to what the Owner wrote."""

    repo: str
    number: int
    title: str
    state: str
    labels: frozenset[str]
    blocked_by: int
    requests: list[Request]
    agent_input: dict[str, Any]


def read_issue(client: Client, repo: str, number: int, *, trusted: frozenset[str] = frozenset()) -> Snapshot:
    """Fetch the issue and its comments and keep only the Owner's words (and `trusted` automation logins) for agents."""
    owner = repo.split("/")[0]
    allowed = {owner, *trusted}
    issue = client.get(f"/repos/{repo}/issues/{number}")
    comments = client.get(f"/repos/{repo}/issues/{number}/comments?per_page=100")
    by_owner = (issue.get("user") or {}).get("login") == owner
    requests = [Request("issue", issue.get("body") or "")] if by_owner and READY_LABEL in _labels(issue) else []
    kept = [{"id": c["id"], "author": c["user"]["login"], "body": c.get("body") or ""} for c in comments if (c.get("user") or {}).get("login") in allowed]
    for c in kept:
        if c["author"] == owner and c["body"].lstrip().lower().startswith(REQUEST_PREFIX):
            requests.append(Request(f"comment:{c['id']}", c["body"]))
    agent_input = {"title": issue["title"] if by_owner else "", "body": (issue.get("body") or "") if by_owner else "", "comments": kept}
    summary = issue.get("issue_dependencies_summary") or {}
    return Snapshot(repo, number, issue["title"], issue["state"], frozenset(_labels(issue)), int(summary.get("blocked_by", 0)), requests, agent_input)


def _labels(issue: dict[str, Any]) -> list[str]:
    return [label["name"] if isinstance(label, dict) else label for label in issue.get("labels", [])]


def judge(snap: Snapshot) -> tuple[Task.Status, str]:
    """Where a Task for this issue stands, and the reason shown to the Owner."""
    if snap.state != "open":
        return Task.Status.CANCELLED, "The issue is closed."
    if PARKED_LABEL in snap.labels:
        return Task.Status.PARKED, f"Parked: remove the `{PARKED_LABEL}` label to resume."
    if triage.HOSTED_LABEL in snap.labels:
        return Task.Status.BLOCKED, "Hosted triage or implementation still holds this issue."
    if snap.blocked_by:
        return Task.Status.BLOCKED, f"Blocked by {snap.blocked_by} open {'dependency' if snap.blocked_by == 1 else 'dependencies'}."
    return Task.Status.QUEUED, "Eligible: waiting for a free execution slot."


def revision_of(snap: Snapshot, request: Request) -> str:
    """A hash of the title and the Owner's text for this request."""
    return hashlib.sha256(json.dumps([snap.title, request.text], sort_keys=True).encode()).hexdigest()


def sync_issue(client: Client, repo: str, number: int, *, trusted: frozenset[str] = frozenset()) -> list[Task]:
    """Read the issue from GitHub and settle its Tasks: create the missing ones, refresh the waiting ones, return them all.

    A planning decision gets none, open or closed. A Task that is running or done is left as it is.
    """
    snap = read_issue(client, repo, number, trusted=trusted)
    if DECISION_LABEL in snap.labels:
        return []
    triage.ingest_comments(repo, number, snap.agent_input["comments"], request_prefix=REQUEST_PREFIX)
    status, reason = judge(snap)
    seen = {r.request_id for r in snap.requests}
    with transaction.atomic():
        for request in snap.requests:
            _settle(snap, request, status, reason)
        # A request the Owner has since deleted or un-labelled no longer stands, unless work on it began.
        Task.objects.filter(repo=repo, number=number, status__in=[Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED]).exclude(request_id__in=seen).update(
            status=Task.Status.CANCELLED, reason="The Owner's request is gone."
        )
        if snap.state != "open":
            Task.objects.filter(repo=repo, number=number, status__in=[Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED]).update(status=status, reason=reason)
    return list(Task.objects.filter(repo=repo, number=number))


def _settle(snap: Snapshot, request: Request, status: Task.Status, reason: str) -> None:
    """Create or refresh the Task for one request. get_or_create leans on the unique key, so a racing twin finds the row."""
    if snap.state != "open":
        return  # a closed issue starts nothing; its waiting Tasks are cancelled by the caller
    revision = revision_of(snap, request)
    status, reason = triage.overlay(snap.repo, snap.number, request.request_id, revision, status, reason)
    task, created = Task.objects.get_or_create(
        repo=snap.repo,
        number=snap.number,
        request_id=request.request_id,
        defaults={"status": status, "reason": reason, "title": snap.title, "revision": revision, "agent_input": snap.agent_input},
    )
    if created or task.status in (Task.Status.RUNNING, Task.Status.DONE, Task.Status.CANCELLED):
        return
    task.status, task.reason, task.title = status, reason, snap.title
    if task.revision != revision:
        # What triage attached to the Task survives a refresh of the Owner's words.
        task.revision, task.agent_input = revision, {**snap.agent_input, **({"triage": task.agent_input["triage"]} if "triage" in task.agent_input else {})}
    task.save()


def poll(client: Client, repos: list[str], *, trusted: frozenset[str] = frozenset()) -> int:
    """Recover missed notifications: sync every open issue labelled ready, every issue with a live Task and every unprocessed wakeup. Returns how many issues it read."""
    targets: set[tuple[str, int]] = set()
    for repo in repos:
        for issue in client.get(f"/repos/{repo}/issues?state=open&labels={READY_LABEL}&per_page=100"):
            if "pull_request" not in issue:
                targets.add((repo, issue["number"]))
    live = [Task.Status.QUEUED, Task.Status.BLOCKED, Task.Status.PARKED]
    targets |= {(t.repo, t.number) for t in Task.objects.filter(status__in=live, number__gt=0)}
    pending = list(Delivery.objects.filter(processed_at__isnull=True))
    targets |= {(d.repo, d.number) for d in pending}
    read = 0
    for repo, number in sorted(targets):
        if repo not in repos:
            continue
        try:
            sync_issue(client, repo, number, trusted=trusted)
        except GitHubError:
            continue  # its wakeups stay unprocessed, and the next poll tries again
        Delivery.objects.filter(repo=repo, number=number, id__in=[d.id for d in pending]).update(processed_at=timezone.now())
        read += 1
    return read
