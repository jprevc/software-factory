"""The pipeline stage of a Work item, derived on read from what collection stored. Nothing here is saved."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.utils import timezone

from .config import current
from .local import autodeploy_apps, deployed_at
from .models import Event, Run, WorkItem

STAGES = ("pitched", "triage", "queued", "implementing", "PR open", "CI", "review", "steward", "merged", "deployed")
ORIGINS = (WorkItem.Kind.ISSUE, WorkItem.Kind.INCIDENT, WorkItem.Kind.SECURITY, WorkItem.Kind.RETRO, WorkItem.Kind.REPORT, WorkItem.Kind.PITCH)
# The kind labels a Pitch carries; the Pitch badge shows the one it has.
PITCH_KINDS = ("bug", "documentation", "enhancement", "monitoring", "standards", "refactor", "naming", "dead-code", "slop")
# The Kanban's four Columns, each folding in the pipeline stages it names.
COLUMNS = (
    ("Not started", ("pitched", "triage", "queued")),
    ("Building", ("implementing",)),
    ("On the PR", ("PR open", "CI", "review", "steward")),
    ("Shipped", ("merged", "deployed")),
)
SHIPPED = 3  # the index in COLUMNS of Shipped
BOARD_ROW = "Board"
# The labels that ask the Owner, and what the Waiting column says for each.
WAITING_LABELS = {
    "needs-info": "Needs your answer",
    "needs-grilling": "Needs grilling",
    "grill": "Needs grilling",
    "ready-for-human": "Yours to build",
    "human": "Yours to build",
}


@dataclass
class Row:
    """A Card on the pipeline: an origin issue and its PR, the stage it is at and why it waits on the Owner, if it does."""

    origin: WorkItem
    pr: WorkItem | None
    stage: str
    since: datetime | None  # when the item reached this stage
    waiting: str = ""  # why it waits on the Owner; empty when it doesn't
    waiting_since: datetime | None = None
    job: str = ""  # the Run in flight, or what the item waits on
    running: bool = False
    app: str = ""
    leaves: datetime | None = None  # when a shipped Card leaves the Kanban; None while it is still on its way
    entered: datetime | None = None  # when it entered its Column, if that was a forward move from the Column before; else None

    @property
    def item(self) -> WorkItem:
        """Returns the PR when there is one, else the origin issue."""
        return self.pr or self.origin

    @property
    def kind(self) -> str:
        """Returns "pr" when the Card has a PR, else its origin's kind."""
        return "pr" if self.pr else self.origin.kind

    @property
    def severity(self) -> str:
        """A Security finding's level, from its `severity:<level>` label; empty for any other Card."""
        if self.origin.kind != WorkItem.Kind.SECURITY:
            return ""
        return next((lb.split(":", 1)[1] for lb in self.origin.labels if lb.startswith("severity:")), "")

    @property
    def pitch_kind(self) -> str:
        """The kind label a Pitch carries (`naming`, `bug`, ...); empty for anything else."""
        if self.origin.kind != WorkItem.Kind.PITCH:
            return ""
        return next((k for k in PITCH_KINDS if k in self.origin.labels), "")

    @property
    def other(self) -> bool:
        """An Other PR: the PR is its own Card, with no origin behind it."""
        return self.origin.kind == WorkItem.Kind.OTHER_PR

    @property
    def target(self) -> WorkItem:
        """What needs the Owner on GitHub: the PR when there is one, else the issue."""
        return self.pr or self.origin

    @property
    def target_label(self) -> str:
        """The button's words: `Open PR #14` or `Open issue #24`."""
        t = self.target
        noun = "PR" if t.kind in (WorkItem.Kind.AGENT_PR, WorkItem.Kind.OTHER_PR) else t.get_kind_display().lower()
        return f"Open {noun} #{t.number}"

    @property
    def done(self) -> bool:
        """At its end stage: shipped, and on its 24 h clock."""
        return self.leaves is not None


def short(repo: str) -> str:
    """Returns the repo's name without its owner."""
    return repo.rsplit("/", 1)[-1]


def app_of(repo: str, cfg: dict[str, Any]) -> str:
    """The app a repo belongs to (apps.json), else the repo's own name."""
    for app in cfg.get("apps", []):
        if repo == app["repo"] or repo in app.get("repos", []):
            return str(app["name"])
    return short(repo)


def attributed_app(origin: WorkItem, cfg: dict[str, Any]) -> str | None:
    """The app a Security finding names with its `app:<repo>` label (an app's name or repo, owner or not), else None."""
    if origin.kind != WorkItem.Kind.SECURITY:
        return None
    for lb in origin.labels:
        if lb.startswith("app:"):
            name = lb[4:]
            for app in cfg.get("apps", []):
                if name in (app["name"], app["repo"], short(app["repo"])) or name in app.get("repos", []):
                    return str(app["name"])
            return short(name)
    return None


def app_order(cfg: dict[str, Any]) -> list[str]:
    """Returns the app names in the order apps.json lists them."""
    return [a["name"] for a in cfg.get("apps", [])]


def column_of(stage: str) -> int:
    """The index in COLUMNS of the Column a pipeline stage is folded into."""
    return next(i for i, (_, stages) in enumerate(COLUMNS) if stage in stages)


def _since(events: list[Event], label: str) -> datetime | None:
    stamps = [e.at for e in events if e.kind == "labeled" and e.detail == label]
    return max(stamps, default=None)


def _minutes(since: datetime | None, now: datetime) -> str:
    return f" · {max(0, int((now - since).total_seconds() // 60))} min" if since else ""


def derive(origin: WorkItem, pr: WorkItem | None, runs: list[Run], events: list[Event], deployed: dict[str, str],
           now: datetime) -> Row | None:
    """The Row for an origin and its Agent PR, or None when it isn't on the pipeline (parked, closed, nothing to do).

    An Other PR is passed as both: it is its own origin.
    """
    cfg_ = current()
    not_started = timedelta(minutes=cfg_.not_started_minutes)
    labels = set(origin.labels)
    if "later" in labels:
        return None
    retried = False  # an earlier Agent PR was closed unmerged: the Card went back, so a move forward is no news
    if pr is not None and pr.state == "closed":
        pr, retried = None, True
    flying = [r for r in runs if r.status in ("queued", "in_progress")]
    running = {k: next((r for r in sorted(flying, key=lambda r: r.started_at or now, reverse=True) if r.kind == k), None)
               for k in ("triage", "implement", "steward", "audit", "retro")}
    row = Row(origin, pr, "", None)

    if pr is not None and pr.state == "merged":
        row.stage = "merged"
        row.since = row.entered = pr.closed_at
        if pr.repo in deployed:
            at = deployed_at(pr, deployed)
            if at is not None:
                row.stage, row.since = "deployed", at
            else:
                row.job = "waiting for autodeploy"
        if row.job == "" and row.since is not None:
            row.leaves = row.since + timedelta(hours=cfg_.shipped_hours)
        return row
    if pr is not None:  # open
        steward = running["steward"]
        if steward is not None:
            rounds = sum(1 for r in runs if r.kind == "steward" and (r.started_at or now) <= (steward.started_at or now))
            row.stage, row.since, row.running = "steward", steward.started_at, True
            row.job = f"steward round {rounds}{_minutes(steward.started_at, now)}"
        elif pr.ci_state == "":
            row.stage, row.since, row.job = "PR open", pr.created_at, "waiting for CI to report"
        elif pr.ci_state in ("pending", "red"):
            row.stage, row.since = "CI", pr.ci_started_at or pr.created_at
            row.job = "CI running" if pr.ci_state == "pending" else "CI red" if pr.kind == WorkItem.Kind.OTHER_PR else "CI red, waiting for a steward round"  # a bot's Other PR gets none
        else:
            row.stage, row.since, row.job = "review", pr.ci_completed_at or pr.created_at, "waiting for your review"
        row.entered = None if pr.kind == WorkItem.Kind.OTHER_PR else pr.created_at  # an Other PR starts On the PR
        # A conflict is the steward's to merge: it reaches the Owner only as ready-for-human, when the steward gives up.
        if pr.conflict and steward is None:
            row.job = "merge conflict" if pr.kind == WorkItem.Kind.OTHER_PR else "merge conflict, waiting for a steward round"
    else:
        if origin.state != "open":
            return None
        implement = running["implement"] or running["audit"] or running["retro"]
        triage = running["triage"]
        if implement is not None:
            row.stage, row.since, row.running = "implementing", implement.started_at, True
            row.job = f"{implement.kind} run{_minutes(implement.started_at, now)}"
        elif triage is not None:
            row.stage, row.since, row.running = "triage", triage.started_at, True
            row.job = f"triage run{_minutes(triage.started_at, now)}"
        elif origin.kind == WorkItem.Kind.SECURITY:
            # A Security finding waits on the Owner until closed; with an Agent PR it moves on like an Incident.
            row.stage, row.since, row.job = "triage", origin.created_at, "waiting on you"
            row.waiting, row.waiting_since = "Needs your decision", origin.created_at
        elif origin.kind in (WorkItem.Kind.INCIDENT, WorkItem.Kind.RETRO) or "agent-working" in labels:
            row.stage = "implementing"
            row.since = _since(events, "agent-working") or origin.created_at
            row.job = "waiting for the implement run"
        elif origin.kind == WorkItem.Kind.REPORT:
            return None  # a Report is on the pipeline only while its audit runs
        elif "needs-triage" in labels:
            row.stage, row.since, row.job = "triage", _since(events, "needs-triage") or origin.created_at, "waiting for triage"
        elif "ready-for-agent" in labels:
            row.stage, row.since, row.job = "queued", _since(events, "ready-for-agent") or origin.created_at, "waiting for the factory"
            if row.since and now - row.since > not_started:
                row.waiting, row.waiting_since = "Not started", row.since + not_started
        elif origin.kind == WorkItem.Kind.PITCH:
            # Undecided: the Owner approves it (ready-for-agent), sends it to triage (needs-triage) or parks it (later).
            row.stage, row.since, row.job = "pitched", origin.created_at, "waiting on you"
            row.waiting, row.waiting_since = "Needs your decision", origin.created_at
        else:
            row.stage, row.since = "triage", origin.updated_at or origin.created_at
        if row.stage == "implementing" and origin.kind in (WorkItem.Kind.ISSUE, WorkItem.Kind.PITCH) and not retried:
            row.entered = implement.started_at if implement is not None else _since(events, "agent-working")
    # The steward hands an Agent PR over with ready-for-human on the PR itself, not on its origin.
    asks = labels | (set(pr.labels) if pr is not None else set())
    for label, why in WAITING_LABELS.items():
        if label in asks:
            row.waiting, row.waiting_since = why, _since(events, label) or origin.updated_at
            if not row.running:
                row.job = "waiting on you"
            break
    if row.waiting and row.waiting_since is None:
        row.waiting_since = row.since
    return row


def _agent_prs() -> dict[tuple[str, int], WorkItem]:
    """The Agent PR of each origin: its open or merged one in preference to a closed one."""
    prs: dict[tuple[str, int], WorkItem] = {}
    for p in WorkItem.objects.filter(kind=WorkItem.Kind.AGENT_PR, origin_number__isnull=False).order_by("number"):
        key = (p.origin_repo, p.origin_number or 0)
        if p.state != "closed" or key not in prs:
            prs[key] = p
    return prs


def left_today(now: datetime) -> list[WorkItem]:
    """Origins closed since local midnight with no merged Agent PR and no open one: they left without shipping."""
    midnight = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    prs = _agent_prs()
    closed = WorkItem.objects.filter(kind__in=ORIGINS, state="closed", closed_at__gte=midnight).order_by("closed_at")
    return [o for o in closed if (p := prs.get((o.repo, o.number))) is None or p.state == "closed"]


def pipeline(cfg: dict[str, Any], now: datetime) -> list[Row]:
    """Every Row still on the Kanban: the open origins, open Agent PRs, and merged ones for 24 h after their end stage.

    Other PRs are Cards of their own, on the same terms.
    """
    deployed = autodeploy_apps(cfg) if cfg.get("apps") else {}
    prs = _agent_prs()
    origins = {(o.repo, o.number): o for o in WorkItem.objects.filter(kind__in=ORIGINS)}
    keys = {k for k, o in origins.items() if o.state == "open"}
    keys |= {k for k, p in prs.items() if p.state in ("open", "merged") and k in origins}
    for p in WorkItem.objects.filter(kind=WorkItem.Kind.OTHER_PR, state__in=("open", "merged")):
        origins[(p.repo, p.number)] = prs[(p.repo, p.number)] = p
        keys.add((p.repo, p.number))
    ids = [i.pk for k in keys for i in (origins[k], prs.get(k)) if i is not None]
    runs: dict[int, list[Run]] = defaultdict(list)
    for r in Run.objects.filter(work_item__in=ids):
        runs[r.work_item_id or 0].append(r)
    events: dict[int, list[Event]] = defaultdict(list)
    for e in Event.objects.filter(work_item__in=ids, kind="labeled"):
        events[e.work_item_id or 0].append(e)
    rows: list[Row] = []
    for k in keys:
        o, pr = origins[k], prs.get(k)
        merged_run_ids = list({i.pk for i in (o, pr) if i is not None})
        row = derive(o, pr, [r for i in merged_run_ids for r in runs[i]], [e for i in merged_run_ids for e in events[i]], deployed, now)
        if row is None or (row.leaves is not None and row.leaves <= now):
            continue
        row.app = attributed_app(o, cfg) or app_of((pr or o).repo, cfg)
        rows.append(row)
    order = app_order(cfg)
    rows.sort(key=lambda r: (order.index(r.app) if r.app in order else len(order), r.app, STAGES.index(r.stage), r.since or now))
    return rows


def needs_you(rows: list[Row], now: datetime) -> list[Row]:
    """Every Card that waits on the Owner, from every repo, the one waiting longest first."""
    return sorted((r for r in rows if r.waiting), key=lambda r: r.waiting_since or now)


@dataclass
class Ghost:
    """A Card that moved on from this Column under the ghost setting ago."""

    row: Row
    to: str  # the Column it moved to
    at: datetime


@dataclass
class KanbanRow:
    """One app's row on the Kanban: its Cards by Column, the ghost Cards below them, and how many need the Owner."""

    app: str
    cells: list[list[Row]]  # one list of Cards per Column
    ghosts: list[list[Ghost]]  # one list per Column, below its Cards
    needs_you: int
    shown: list[int]  # per Column, how many of its Cards show before the fold: the fold setting, or more if that many need the Owner


def kanban(rows: list[Row], cfg: dict[str, Any], now: datetime) -> list[KanbanRow]:
    """A row per app in apps.json order, then any other repo, then the Board; an app with no Card gets none.

    Within a cell the Cards that need the Owner come first, then the later stage, then the oldest.
    In Shipped, after those that need the Owner, the Card that reached its end stage last comes first.
    """
    names = app_order(cfg)
    settings = current()
    ghost_for = timedelta(minutes=settings.ghost_minutes)

    def where(r: Row) -> str:
        return BOARD_ROW if r.app == short(r.item.repo) and r.app not in names and r.item.repo == cfg.get("board") else r.app

    present = {where(r) for r in rows}
    others = sorted(present - set(names) - {BOARD_ROW})
    order = [n for n in names if n in present] + others + ([BOARD_ROW] if BOARD_ROW in present else [])
    out = []
    for name in order:
        mine = [r for r in rows if where(r) == name]
        cells: list[list[Row]] = [[] for _ in COLUMNS]
        for r in sorted(mine, key=lambda r: (not r.waiting, -STAGES.index(r.stage), r.since or now)):
            cells[column_of(r.stage)].append(r)
        cells[SHIPPED].sort(key=lambda r: (not r.waiting, -(r.since or now).timestamp()))
        ghosts: list[list[Ghost]] = [[] for _ in COLUMNS]
        for r in mine:
            col = column_of(r.stage)
            if col > 0 and r.entered is not None and timedelta(0) <= now - r.entered < ghost_for:
                ghosts[col - 1].append(Ghost(r, COLUMNS[col][0], r.entered))
        out.append(KanbanRow(name, cells, ghosts, sum(1 for r in mine if r.waiting), [max(settings.fold_after, sum(1 for r in c if r.waiting)) for c in cells]))
    return out
