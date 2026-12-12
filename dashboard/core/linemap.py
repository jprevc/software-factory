"""The Now tab's line map: the pipeline as a metro line. Python decides every position and count; the template only draws.

Labels sit in fixed slots, so a poll that adds or removes a train never moves the others.
"""

from dataclasses import dataclass, field
from datetime import datetime

from .models import WorkItem
from .pipeline import STAGES, Row

LEFT, STEP = 50, 120  # first station's x, and the gap between stations
WIDTH, HEIGHT = 1060, 330
LINE_Y = 150
ABOVE = (126, 106, 86)  # label slots above the line, nearest first
BELOW = (236, 256, 276)
ARRIVAL_Y, ARRIVAL_STEP, ARRIVAL_COLS, ARRIVAL_ROWS = 196, 12, 6, 2
MAX_TRAINS = 3
BRANCH_Y, BRANCH_DOTS, BRANCH_LABELLED = 36, (92, 156), 2
LIST_MAX = 10  # lines in a "+n more" list
LIST_W = 560


@dataclass
class Train:
    row: Row
    x: int
    y: int
    anchor_y: int  # where the stem meets the dot
    label_y: int


@dataclass
class ListLine:
    y: int
    row: Row
    title: str
    job: str


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


@dataclass
class Chip:
    """The "+n more" chip and the list it opens over the map."""

    x: int
    y: int
    count: int
    where: str
    rows: list[Row]
    hidden: int  # rows beyond the list's cap
    list_x: int = 0
    list_y: int = 0
    list_h: int = 0
    lines: list["ListLine"] = field(default_factory=list)


@dataclass
class Station:
    name: str
    x: int
    above: bool  # labels above the line (even stations) or below (odd)
    count: int
    you: bool  # an item waits on the Owner here: the interchange ring
    trains: list[Train] = field(default_factory=list)
    chip: Chip | None = None
    arrivals: list[tuple[int, int, WorkItem]] = field(default_factory=list)
    more_arrivals: int = 0
    more_arrivals_xy: tuple[int, int] = (0, 0)


@dataclass
class Branch:
    trains: list[Train]
    chip: Chip | None
    join_x: int
    count: int


@dataclass
class LineMap:
    stations: list[Station]
    branch: Branch
    running: int
    arrived: int
    width: int = WIDTH
    height: int = HEIGHT
    line_y: int = LINE_Y
    merged_x: int = 0
    deployed_x: int = 0


def _order(rows: list[Row], now: datetime) -> list[Row]:
    """Waiting on you first, then oldest first."""
    return sorted(rows, key=lambda r: (not r.waiting, r.since or now))


def _chip(x: int, y: int, rows: list[Row], where: str, above: bool) -> Chip:
    shown = rows[:LIST_MAX]
    h = 12 + 22 * len(shown) + (18 if len(rows) > LIST_MAX else 0)
    chip = Chip(x, y, len(rows), where, shown, len(rows) - len(shown))
    chip.list_x = max(0, min(x, WIDTH - LIST_W))
    chip.list_h = h
    chip.list_y = max(0, y - h - 4) if above else y + 22
    chip.lines = [ListLine(chip.list_y + 24 + 22 * i, r, _cut(r.item.title, 30), _cut(r.job, 24)) for i, r in enumerate(shown)]
    return chip


def _on_branch(r: Row) -> bool:
    """An Incident or Retro the Board hasn't started implementing yet."""
    return r.pr is None and not r.running and r.origin.kind in (WorkItem.Kind.INCIDENT, WorkItem.Kind.RETRO)


def build(rows: list[Row], arrived: dict[str, list[WorkItem]], now: datetime) -> LineMap:
    on_branch = _order([r for r in rows if _on_branch(r)], now)
    on_line = [r for r in rows if not _on_branch(r)]
    stations: list[Station] = []
    for i, stage in enumerate(STAGES):
        x = LEFT + i * STEP
        here = _order([r for r in on_line if r.stage == stage], now)
        above = i % 2 == 0
        slots = ABOVE if above else BELOW
        st = Station(stage, x, above, len(here), any(r.waiting for r in here))
        for slot, r in zip(slots, here[:MAX_TRAINS], strict=False):
            st.trains.append(Train(r, x, slot, slot, slot))
        if len(here) > MAX_TRAINS:
            chip_y = (ABOVE[-1] - 20) if above else (BELOW[-1] + 20)
            st.chip = _chip(x - 4, chip_y, here[MAX_TRAINS:], stage, above)
        dots = arrived.get(stage, [])
        cap = ARRIVAL_COLS * ARRIVAL_ROWS
        shown = dots if len(dots) <= cap else dots[: cap - 1]
        for n, it in enumerate(shown):
            st.arrivals.append((x - 30 + (n % ARRIVAL_COLS) * ARRIVAL_STEP, ARRIVAL_Y + (n // ARRIVAL_COLS) * ARRIVAL_STEP, it))
        if len(dots) > cap:
            st.more_arrivals = len(dots) - len(shown)
            st.more_arrivals_xy = (x - 30 + (ARRIVAL_COLS - 1) * ARRIVAL_STEP + 14, ARRIVAL_Y + ARRIVAL_STEP + 4)
        stations.append(st)
    branch_trains = [Train(r, x, BRANCH_Y, BRANCH_Y, BRANCH_Y - 14) for r, x in zip(on_branch[:BRANCH_LABELLED], BRANCH_DOTS, strict=False)]
    branch_chip = _chip(184, BRANCH_Y - 8, on_branch[BRANCH_LABELLED:], "the Board", False) if len(on_branch) > BRANCH_LABELLED else None
    implementing = LEFT + STAGES.index("implementing") * STEP
    arrived_items = {(it.repo, it.number) for its in arrived.values() for it in its}
    return LineMap(
        stations, Branch(branch_trains, branch_chip, implementing - 20, len(on_branch)),
        running=sum(1 for r in rows if r.running), arrived=len(arrived_items),
        merged_x=LEFT + STAGES.index("merged") * STEP, deployed_x=LEFT + STAGES.index("deployed") * STEP,
    )

