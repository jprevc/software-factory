"""Verifies that a change did what it was expected to, once it is really deployed.

`expect` records, when the work is handed over, the expected outcome, the baseline when there is one, the observation window and the
regression signals. Nothing starts at PR creation: `sync` watches the host's deploy history and starts the window only when the merged
revision shows as `deployed`. `conclude` runs after the window and records improvement, regression or inconclusive, with the aggregates
it rested on. It claims no more than the data allows: too few samples, no baseline, or another deploy of the same app inside the window
make an improvement inconclusive (a regression is still reported, marked as shared). `follow_up` starts the next step once per
verification: the Owner's inbox for a regression or an inconclusive result, nothing for an improvement. Text is redacted and only
aggregates are stored, so nothing private reaches a tracker.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from statistics import fmean

from django.db import transaction
from django.utils import timezone

from .inbox import redact
from .models import Deploy, Task, Verification

DIRECTIONS = ("up", "down")
MIN_SAMPLES = 5  # fewer measurements than this prove nothing
MARGIN = 0.10  # a change smaller than this share of the baseline is noise
DEPLOYED = "deployed"


class Invalid(ValueError):
    """The expectation is incomplete or malformed; the message says which part."""


def expect(task: Task, *, app: str, merge_sha: str, metric: str, expected: str, direction: str, window_hours: int,
           baseline: float | None = None, regression_signals: dict[str, float] | None = None) -> Verification:
    """Records the expectation for a Task's change; asking again for the same revision and metric returns the first row."""
    if direction not in DIRECTIONS:
        raise Invalid("direction must be up or down")
    if not (app and merge_sha and metric and expected.strip()):
        raise Invalid("an expectation names the app, revision, metric and expected outcome")
    if window_hours < 1:
        raise Invalid("the observation window must be at least an hour")
    row, _ = Verification.objects.get_or_create(
        task=task, merge_sha=merge_sha, metric=metric,
        defaults={"app": app, "expected": redact(expected)[:300], "direction": direction, "baseline": baseline, "window_hours": window_hours,
                  "regression_signals": dict(regression_signals or {})})
    return row


def _is(deploy: Deploy, sha: str) -> bool:
    return bool(deploy.sha) and (sha.startswith(deploy.sha) or deploy.sha.startswith(sha))


def sync(*, now: datetime | None = None) -> int:
    """Starts the window of each verification whose revision the host reports deployed, and lists overlapping deploys; returns how many started."""
    now = now or timezone.now()
    started = 0
    for v in Verification.objects.filter(status__in=("awaiting_deploy", "observing")):
        deploys = list(Deploy.objects.filter(app=v.app, result=DEPLOYED).order_by("at"))
        if v.status == "awaiting_deploy":
            mine = next((d for d in deploys if _is(d, v.merge_sha)), None)
            if mine is None:
                continue
            v.deployed_at, v.status = mine.at, "observing"
            started += 1
        assert v.deployed_at is not None
        end = v.deployed_at + timedelta(hours=v.window_hours)
        v.overlaps = [d.sha[:7] for d in deploys if v.deployed_at < d.at <= end and not _is(d, v.merge_sha)]
        v.save(update_fields=["deployed_at", "status", "overlaps"])
    return started


def record(v: Verification, *, samples: Iterable[tuple[datetime, float]] = (), signals: dict[str, float] | None = None) -> None:
    """Adds measurements of the metric and the highest value of each regression signal; only a deployed revision takes any."""
    if v.status != "observing" or v.deployed_at is None:
        return
    end = v.deployed_at + timedelta(hours=v.window_hours)
    kept = [[at.isoformat(), float(value)] for at, value in samples if v.deployed_at <= at <= end]
    breaches = dict(v.breaches)
    for name, value in (signals or {}).items():
        if name in v.regression_signals and value > breaches.get(name, float("-inf")):
            breaches[name] = float(value)
    v.samples, v.breaches = v.samples + kept, breaches
    v.save(update_fields=["samples", "breaches"])


def conclude(v: Verification, *, now: datetime | None = None) -> str:
    """Records the verdict once the window is over and returns the status; before then it stays observing."""
    now = now or timezone.now()
    if v.status != "observing" or v.deployed_at is None or now < v.deployed_at + timedelta(hours=v.window_hours):
        return v.status
    values = [value for _, value in v.samples]
    over = sorted(n for n, value in v.breaches.items() if n in v.regression_signals and value > v.regression_signals[n])
    shared = bool(v.overlaps)
    mean = fmean(values) if values else None
    change = (mean - v.baseline) / abs(v.baseline) if mean is not None and v.baseline else None
    signed = None if change is None else (change if v.direction == "up" else -change)
    if over:
        status, reason = "regression", "A regression signal went past its limit."
    elif signed is not None and len(values) >= MIN_SAMPLES and signed <= -MARGIN:
        status, reason = "regression", "The outcome moved the wrong way."
    elif len(values) < MIN_SAMPLES:
        status, reason = "inconclusive", "Too few measurements in the window."
    elif signed is None:
        status, reason = "inconclusive", "No baseline to compare with."
    elif signed < MARGIN:
        status, reason = "inconclusive", "The change is within noise."
    elif shared:
        status, reason = "inconclusive", "It improved, but another deploy overlaps the window."
    else:
        status, reason = "improvement", "The outcome moved the expected way."
    v.status, v.concluded_at = status, now
    v.evidence = {"samples": len(values), "mean": mean, "baseline": v.baseline, "change": change, "signals_over": over, "reason": reason,
                  "attribution": "shared" if shared else "sole", "overlaps": v.overlaps}
    v.save(update_fields=["status", "concluded_at", "evidence"])
    return status


def follow_up(v: Verification) -> str:
    """Decides the next step once: `owner` for a regression or an inconclusive result, `none` for an improvement; "" while it is open.

    Repeating the call changes nothing, so a repeated sweep never starts the follow-up twice.
    """
    if v.status not in ("improvement", "regression", "inconclusive"):
        return ""
    with transaction.atomic():
        row = Verification.objects.select_for_update().get(pk=v.pk)
        if not row.followup:
            row.followup = "none" if row.status == "improvement" else "owner"
            row.save(update_fields=["followup"])
    v.followup = row.followup
    return row.followup


def run(*, now: datetime | None = None) -> None:
    """One pass: start windows on real deploys, conclude finished ones and start each follow-up."""
    now = now or timezone.now()
    sync(now=now)
    for v in Verification.objects.filter(status="observing"):
        conclude(v, now=now)
    for v in Verification.objects.filter(followup="").exclude(status__in=("awaiting_deploy", "observing")):
        follow_up(v)
