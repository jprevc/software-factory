"""PROTOTYPE, throwaway (wayfinder ticket #74). Three Kanban layouts for Now, switchable with `?variant=A|B|C`.

The Cards are real Work items read off bosgame:8600 (Activity, 30 d, on 2026-12-13). Each sits at a stage it really
passed through, with the times staged so every Column has something in it. `&data=live` shows what Now held when the
snapshot was taken: one Incident. Nothing here reads the database; nothing here belongs on main.
"""

from dataclasses import dataclass, field

GH = "https://github.com/jprevc"

# The nine pipeline stages, and how each variant folds them into Columns.
STAGES = ("triage", "queued", "implementing", "PR open", "CI", "review", "steward", "merged", "deployed")
FIVE = (
    ("Triage", ("triage",)),
    ("Queued", ("queued",)),
    ("Implementing", ("implementing",)),
    ("Review & CI", ("PR open", "CI", "review", "steward")),
    ("Shipping", ("merged", "deployed")),
)
# Variant B: all nine, under three phase headings.
PHASES = (
    ("Before the PR", ("triage", "queued", "implementing")),
    ("On the PR", ("PR open", "CI", "review", "steward")),
    ("Shipped today", ("merged", "deployed")),
)
# Variant C: four Columns across a row per app.
FOUR = (
    ("Not started", ("triage", "queued")),
    ("Building", ("implementing",)),
    ("On the PR", ("PR open", "CI", "review", "steward")),
    ("Shipped", ("merged", "deployed")),
)
APPS = ("factory-dashboard", "pursegraph", "listing-watch", "factory-board")


@dataclass
class Card:
    kind: str  # the origin's kind: issue, incident, retro, report
    repo: str
    number: int
    title: str
    stage: str
    app: str
    minutes: int  # time at this stage
    pr: int | None = None
    pr_repo: str = ""
    waiting: str = ""  # why it needs the Owner; empty when it doesn't
    job: str = ""  # the Run in flight, or what the Card waits on
    running: bool = False
    ci: str = ""  # passed, running, failed; empty before CI
    rounds: int = 0
    cost: str = ""
    moved_from: str = ""  # the stage it left, when that was under 5 min ago
    leaves_in: str = ""  # Shipping only: when it drops off the Kanban

    @property
    def url(self) -> str:
        return f"{GH}/{self.repo}/issues/{self.number}"

    @property
    def ref(self) -> str:
        return f"{self.repo}#{self.number}"

    @property
    def pr_url(self) -> str:
        return f"{GH}/{self.pr_repo or self.repo}/pull/{self.pr}"

    @property
    def pr_ref(self) -> str:
        return f"{self.pr_repo or self.repo}#{self.pr}"

    @property
    def age(self) -> str:
        m = self.minutes
        return f"{m} min" if m < 60 else f"{m // 60} h" if m < 2880 else f"{m // 1440} d"

    @property
    def needs_you(self) -> bool:
        return bool(self.waiting)

    @property
    def end(self) -> bool:
        return self.stage in ("merged", "deployed")


CARDS = [
    Card("issue", "software-factory", 40, "Cut over to the Django dashboard on bosgame",
         "triage", "factory-dashboard", 48, waiting="Needs your answer", job="waiting on your answer"),
    Card("issue", "software-factory", 51, "Type hints are required in test code, enforced by mypy",
         "triage", "factory-dashboard", 1, job="triage run", running=True, cost="$0.02"),
    Card("issue", "software-factory", 41, "Remove the old factory-dashboard script",
         "queued", "factory-dashboard", 12, job="waiting for a runner"),
    Card("issue", "listing-watch", 39, "Screenshot script for before/after UI shots, documented for agents",
         "queued", "listing-watch", 41, waiting="Not started", job="queued 41 min, no implement run"),
    Card("incident", "factory-board", 10, "A Query became Failing: Spider feed, latest error ConnectTimeout",
         "implementing", "factory-board", 1320, waiting="Yours to build", job="waiting on you"),
    Card("issue", "software-factory", 39, "Open an Agent PR in a VS Code worktree from the dashboard",
         "implementing", "factory-dashboard", 4, job="implement run", running=True, cost="$0.31",
         moved_from="queued"),
    Card("issue", "software-factory", 38, "Report tab: Follow-through ledger, number board and evidence",
         "CI", "factory-dashboard", 2, pr=59, ci="running", job="CI run", running=True, cost="$0.88", moved_from="PR open"),
    Card("retro", "factory-board", 8, "Retro: jprevc/software-factory#55 Activity tab: Journeys grouped by Work item",
         "review", "factory-dashboard", 26, pr=64, pr_repo="software-factory", ci="passed", waiting="Merge conflict",
         job="waiting on you", rounds=1, cost="$0.22"),
    Card("issue", "listing-watch", 34, "Prepare the Core 5.0.0 release: version, changelog, Notificators 2.x in the image",
         "review", "listing-watch", 9, pr=35, ci="passed", job="review run", running=True, rounds=2, cost="$0.39"),
    Card("issue", "software-factory", 33, "Now tab: the line map with trains",
         "steward", "factory-dashboard", 3, pr=62, ci="failed", job="steward round 2", running=True, rounds=2,
         cost="$1.00", moved_from="review"),
    Card("issue", "listing-watch", 37, "Type hints are required in test code, enforced by mypy",
         "deployed", "listing-watch", 1200, pr=38, ci="passed", cost="$0.68", leaves_in="4 h"),
    Card("issue", "pursegraph", 265, "Standards: docstrings open with the result; function names are clear, private ones too",
         "merged", "pursegraph", 6, pr=266, ci="passed", cost="$0.16", job="waiting for autodeploy", leaves_in="24 h"),
]

LIVE = [c for c in CARDS if c.kind == "incident"]

# What left the Kanban today, so the lifecycle shows (real: closed with no PR on 2026-12-12).
LEFT = [
    ("retro", "factory-board#9", "Retro: jprevc/software-factory#59 Report tab: follow-through", "closed with no PR"),
]

LINES = [
    ("good", "factory-autodeploy", "timer active", "Good service"),
    ("down", "factory-relay", "last result exit-code", "Down"),
    ("good", "pursegraph", "32e226a deployed", "Good service"),
    ("good", "listing-watch", "999a5bd deployed", "Good service"),
    ("good", "factory-dashboard", "c09eca4 deployed", "Good service"),
    ("down", "Incidents on the Board", "", "1 open"),
    ("good", "Report", "week of 2026-12-03", "Good service"),
]


@dataclass
class Column:
    name: str
    stages: tuple[str, ...]
    cards: list[Card] = field(default_factory=list)
    ghosts: list[Card] = field(default_factory=list)  # Variant C: Cards that left this Column under 5 min ago

    @property
    def you(self) -> int:
        return sum(c.needs_you for c in self.cards)


def _order(cards: list[Card]) -> list[Card]:
    """Needs-you first, then the later stage, then the oldest."""
    return sorted(cards, key=lambda c: (not c.needs_you, -STAGES.index(c.stage), -c.minutes))


def columns(spec: tuple[tuple[str, tuple[str, ...]], ...], cards: list[Card]) -> list[Column]:
    return [Column(name, stages, _order([c for c in cards if c.stage in stages])) for name, stages in spec]


def context(variant: str, data: str) -> dict[str, object]:
    """`data`: staged (default), live (what Now held at the snapshot) or empty."""
    cards = {"live": LIVE, "empty": []}.get(data, CARDS)
    live = data in ("live", "empty")
    by_app = []
    for app in APPS:
        mine = [c for c in cards if c.app == app]
        cols = columns(FOUR, mine)
        for col in cols:
            col.ghosts = [c for c in mine if c.moved_from in col.stages and c.stage not in col.stages]
        by_app.append((app, cols, sum(c.needs_you for c in mine)))
    nine = [(phase, [Column(s, (s,), _order([c for c in cards if c.stage == s])) for s in stages]) for phase, stages in PHASES]
    return {
        "variant": variant,
        "live": live,
        "data": data,
        "variants": [("A", "Five Columns"), ("B", "Nine stages"), ("C", "Rows per app")],
        "cards": cards,
        "five": columns(FIVE, cards),
        "nine": nine,
        "by_app": [row for row in by_app if any(col.cards for col in row[1])],
        "four": FOUR,
        "left": [] if live else LEFT,
        "you": sum(c.needs_you for c in cards),
        "running": sum(c.running for c in cards),
        "lines": LINES,
    }
