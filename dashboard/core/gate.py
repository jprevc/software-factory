"""The Stage 5 gate: the rollout turns discovery on per repo, checks the gate from recorded evidence and pauses discovery when an item fails.

A repo gets discovery once its `triage` and `steward` routes are proven. lead-finder goes first; another repo follows once lead-finder
passes every gate item. Each item is judged from `GateEvidence` rows, which this module collects from the Tasks and Investigations discovery
already keeps and from the weekly audits the dashboard stores (`improve`, which is factory-wide: any repo's evidence counts): an item is `passing` with a pass and no failure, `failing` with any failure,
`waiting` with neither. A new failure pauses discovery (the Stage 5 rollback point; existing Tasks and PRs carry on) and puts one fixed
sentence in the inbox. Nothing from GitHub or a Task's text reaches that sentence (ADR 0028's hostile-comment rule).
"""

from datetime import datetime, timedelta

from django.utils import timezone

from . import initiative, learn, rollout
from .collect import bump_stamp
from .local import FACTORY_REPO
from .models import (
    DiscoveryRepo,
    GateEvidence,
    Investigation,
    Report,
    RolloutRoute,
    SchedulerControl,
    Task,
)

ITEMS = {
    "task-to-pr": "A discovered Task through to a PR",
    "ask": "An ask in the inbox",
    "link": "A cross-repo link with its own permissions",
    "learn": "A rejected PR not proposed again",
    "improve": "A self-improvement PR from the audit",
}
FACTORY_WIDE = ("improve",)  # judged on every repo's evidence: the audit improves the factory, not one app
NEEDS = ("triage", "steward")  # the routes that must be proven before a repo gets discovery
_SUPPRESSED = "suppressed by factory-learn"


def record(item: str, repo: str, outcome: str, key: str, *, now: datetime | None = None) -> bool:
    """Keeps one observation; a key seen before changes nothing. Returns whether it was new."""
    if item not in ITEMS or outcome not in ("pass", "fail"):
        raise ValueError("item must be a gate item and outcome pass or fail")
    _, new = GateEvidence.objects.get_or_create(key=key[:120], defaults={"item": item, "repo": repo, "outcome": outcome, "at": now or timezone.now()})
    return new


def collect(*, now: datetime | None = None) -> int:
    """Turns what discovery has recorded into evidence rows. Returns how many were new."""
    now = now or timezone.now()
    new = 0
    for t in Task.objects.filter(origin=initiative.ORIGIN, role="implementation", depth=1, status__in=[Task.Status.DONE, Task.Status.CANCELLED]):
        new += record("task-to-pr", t.repo, "pass" if t.status == Task.Status.DONE else "fail", f"task:{t.pk}", now=now)
    for inv in Investigation.objects.filter(outcome="asked"):
        new += record("ask", inv.repo, "pass" if inv.question else "fail", f"ask:{inv.pk}", now=now)  # an ask with no question shows the Owner nothing
    for t in Task.objects.filter(origin=initiative.ORIGIN, depth__gte=2):
        source = t.related.exclude(repo=t.repo).first()
        if source is not None:
            ok = t.parent_id is None and t.depth <= initiative.MAX_DEPTH  # it took its own repo's permissions, and stopped at the depth limit
            new += record("link", source.repo, "pass" if ok else "fail", f"link:{t.pk}", now=now)
    for inv in Investigation.objects.filter(reason__startswith=_SUPPRESSED):
        again = Investigation.objects.filter(repo=inv.repo, area=inv.area, created_at__gt=inv.created_at, task__isnull=False).exists()
        new += record("learn", inv.repo, "fail" if again else "pass", f"learn:{inv.pk}", now=now)
    new += _collect_improve(now)
    return new


def _collect_improve(now: datetime) -> int:
    """The audit improves the factory itself: a changed item with a PR passes, and changes with no PR a day after the report fail. One row per week."""
    new = 0
    for report in Report.objects.exclude(audit=None):
        audit = report.audit or {}
        changed = [c for c in audit.get("changed") or [] if isinstance(c, dict)]
        if not changed:
            continue
        key = f"improve:{report.week}"
        if audit.get("pr") or any(c.get("pr") for c in changed):
            new += record("improve", FACTORY_REPO, "pass", key, now=now)
        elif (stamp := report.audit_at or report.filed_at) is not None and now - stamp > timedelta(days=1):
            new += record("improve", FACTORY_REPO, "fail", key, now=now)
    return new


def status(*, repo: str | None = None) -> list[dict[str, str]]:
    """Each gate item as `passing`, `failing` or `waiting`, from the evidence of one repo or of every repo."""
    rows = GateEvidence.objects.filter(repo=repo) if repo else GateEvidence.objects.all()
    out = []
    for item, label in ITEMS.items():
        scope = GateEvidence.objects.all() if item in FACTORY_WIDE else rows
        outcomes = set(scope.filter(item=item).values_list("outcome", flat=True))
        state = "failing" if "fail" in outcomes else "passing" if "pass" in outcomes else "waiting"
        out.append({"item": item, "label": label, "state": state})
    return out


def passed(repo: str) -> bool:
    """True when every gate item passes on this repo."""
    return all(i["state"] == "passing" for i in status(repo=repo))


def is_on(repo: str) -> bool:
    """True when the rollout turned discovery on for the repo."""
    return DiscoveryRepo.objects.filter(repo=repo).exists()


def _ready(repo: str) -> bool:
    return all(RolloutRoute.objects.filter(repo=repo, route=r, state=RolloutRoute.State.PROVEN).exists() for r in NEEDS)


def enable(repos: list[str], *, now: datetime) -> list[str]:
    """Turns discovery on for each repo whose routes are proven, lead-finder first and the others once lead-finder passes. Returns the repos it turned on."""
    ordered = rollout.order(repos)
    lead_passed = any(rollout._is_lead(r) and passed(r) for r in ordered)  # noqa: SLF001
    turned = []
    for repo in ordered:
        if is_on(repo) or not _ready(repo) or (not rollout._is_lead(repo) and not lead_passed):  # noqa: SLF001
            continue
        DiscoveryRepo.objects.get_or_create(repo=repo, defaults={"enabled_at": now})
        turned.append(repo)
    return turned


def pause_on_failure() -> str:
    """Pauses discovery for the first unjudged failure and says why in plain words; returns that reason, or "" when nothing failed."""
    bad = GateEvidence.objects.filter(outcome="fail", judged=False).order_by("at", "id").first()
    if bad is None:
        return ""
    reason = f"Stage 5 gate item failed: {ITEMS[bad.item]} on {bad.repo}."
    GateEvidence.objects.filter(outcome="fail", judged=False).update(judged=True)
    initiative.pause_discovery()
    SchedulerControl.objects.filter(pk=1).update(discovery_reason=reason)
    return reason


def reason() -> str:
    """Why the gate paused discovery, or ""."""
    row = SchedulerControl.objects.filter(pk=1, discovery_paused=True).first()
    return row.discovery_reason if row else ""


def watching(settings: "sweeps.Settings | None" = None) -> bool:
    """True when discovery is configured and the rollout turned it on for a configured repo: evidence and failures matter then, whatever the rollout switch says."""
    from . import sweeps  # noqa: PLC0415  (sweeps imports this module)

    settings = settings or sweeps.load_settings()
    return any(is_on(repo) for repo in settings.repos)


def watch(*, now: datetime | None = None) -> str:
    """Collects evidence and pauses discovery on an unjudged failure. Returns the pause reason, or "". Needs no rollout switch: expansion alone sits behind it."""
    collect(now=now or timezone.now())
    reason_ = pause_on_failure()
    bump_stamp()
    return reason_


def step(*, repos: list[str] | None = None, now: datetime | None = None) -> None:
    """One scheduler pass: collect evidence, pause on a failure, then turn discovery on where it is due. Once the Owner's rollout switch is off,
    discovery already running keeps its evidence and failure pause, and nothing new is turned on."""
    now = now or timezone.now()
    if not rollout.is_enabled():
        if watching():
            watch(now=now)
        return
    if not watch(now=now) and not initiative.discovery_paused():
        enable(learn.run_targets() if repos is None else repos, now=now)
