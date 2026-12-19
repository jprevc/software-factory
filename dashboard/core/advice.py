"""Independent opinions, critiques and formal reviews, asked of the other vendor's coordinator through one operation.

Both directions use the same code: a Claude coordinator asks Codex and a Codex coordinator asks Claude. Each adviser is given the same
versioned context (rules, skills, glossary, ADRs, map, prior decisions and ticket). An opinion withholds the requester's proposal so the
answer stays independent; a critique includes it. A change to any input after the context was prepared marks the advice stale.

Optional advice follows the Task's `advice` setting: Automatic (within the run budget and the disclosure policy), Ask first (waits for the
Owner) or Disabled. Formal review is mandatory: no setting suppresses it, and when the adviser is unavailable it waits. Optional advice that
cannot run now is queued, or the requester proceeds without it. The adviser's response and the Owner's judgment are stored apart.
"""

import hashlib
import json
from collections.abc import Mapping

from django.utils import timezone

from . import policy
from .models import Advice, Task

PROVIDERS = ("claude", "codex")
KINDS = ("opinion", "critique", "review")
CONTEXT_ITEMS = ("rules", "skills", "glossary", "adrs", "map", "decisions", "ticket")
OPEN = ("awaiting_owner", "queued")


class Refused(Exception):
    """The request was malformed or not allowed to run; the message says why."""


def version_of(items: Mapping[str, str]) -> str:
    """Returns a digest of the context items, the same for any requester that supplies the same text."""
    return hashlib.sha256(json.dumps({k: items[k] for k in sorted(items)}, separators=(",", ":")).encode()).hexdigest()[:16]


def adviser_for(requester: str) -> str:
    """Returns the other vendor: independence needs a different provider than the one that wrote the proposal."""
    if requester not in PROVIDERS:
        raise Refused(f"unknown provider {requester!r}")
    return PROVIDERS[1 - PROVIDERS.index(requester)]


def request(task: Task, *, kind: str, requester: str, items: Mapping[str, str], proposal: str = "", available: bool = True,
            disclosable: frozenset[str] = frozenset(CONTEXT_ITEMS)) -> Advice:
    """Records one request and decides what happens to it now; returns the row, whose status is the decision.

    `available` says whether the adviser's capacity can take it now. `disclosable` names the context items the disclosure policy lets
    leave for the other vendor.
    """
    if kind not in KINDS:
        raise Refused(f"unknown kind {kind!r}")
    unknown = set(items) - set(CONTEXT_ITEMS)
    if unknown:
        raise Refused(f"unknown context items: {', '.join(sorted(unknown))}")
    given = dict(items)
    if kind != "opinion":
        given["proposal"] = proposal  # an opinion withholds it; the version covers it only when it is given
    row = Advice(task=task, kind=kind, requester=requester, adviser=adviser_for(requester), context=given, context_version=version_of(given))
    mandatory = kind == "review"
    settings = policy.resolve(task)
    if not mandatory:
        spent = Advice.objects.filter(task=task, kind__in=("opinion", "critique")).exclude(status__in=("skipped", "refused")).count()
        withheld = sorted(set(items) - disclosable)
        if settings.advice == "disabled":
            return _save(row, "skipped", "optional advice is disabled")
        if withheld:
            return _save(row, "refused", f"the disclosure policy withholds {', '.join(withheld)}")
        if spent >= settings.budget_runs:
            return _save(row, "refused", f"the Task's budget of {settings.budget_runs} runs is spent")
        if settings.advice == "ask":
            return _save(row, "awaiting_owner", "waiting for the Owner to approve")
    return _save(row, *_when(available, mandatory))


def _when(available: bool, mandatory: bool) -> tuple[str, str]:
    """Returns the status and reason for a request nothing else holds back."""
    if available:
        return "queued", "ready for the adviser"
    return "queued", "the adviser is unavailable: it waits" if mandatory else "the adviser is unavailable: queued, or continue without it"


def _save(row: Advice, status: str, reason: str) -> Advice:
    row.status, row.reason = status, reason
    row.save()
    return row


def approve(row: Advice) -> Advice:
    """The Owner lets advice that was waiting go ahead."""
    if row.status != "awaiting_owner":
        raise Refused(f"advice is {row.status}, not waiting for approval")
    return _save(row, "queued", "approved by the Owner")


def proceed_without(row: Advice) -> Advice:
    """Gives up on optional advice that is still open; a formal review can never be skipped."""
    if row.kind == "review":
        raise Refused("a formal review is mandatory")
    if row.status not in OPEN:
        raise Refused(f"advice is {row.status}, not open")
    return _save(row, "skipped", "continued without it")


def deliver(row: Advice, response: str, current: Mapping[str, str]) -> Advice:
    """Stores the adviser coordinator's response as given, flagged stale when the inputs now differ from the prepared context."""
    if row.status != "queued":
        raise Refused(f"advice is {row.status}, not ready for a response")
    now = {k: current[k] for k in row.context if k in current}
    row.stale = version_of(now) != row.context_version or set(now) != set(row.context)
    row.response = response
    return _save(row, "delivered", "delivered, stale: an input changed" if row.stale else "delivered")


def judge(row: Advice, judgment: str) -> Advice:
    """Records the Owner's judgment of a delivered response; the response itself is left untouched."""
    if row.status != "delivered":
        raise Refused("only a delivered response can be judged")
    row.owner_judgment, row.judged_at = judgment, timezone.now()
    row.save()
    return row
