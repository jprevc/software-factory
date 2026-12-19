"""Compares whole-task outcomes by assignment and execution, descriptively and never to pick a winner.

One assignment is one root Task: its supporting Tasks, retries and corrections are counted into it, once. Quality comes first, then the
Owner's effort (intended, corrective and operational; waits are left out), then review evidence, elapsed time and consumption. A
number that was not recorded stays unknown: it is never counted as zero. Only a comparison of the original randomized groups of one
experiment configuration supports a causal reading; actual execution and mode are descriptive. Nothing here routes work by results.
"""

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from .models import DispatchDecision, ExperimentAssignment, Task, TaskOutcome

THIN_SAMPLE = 10  # fewer tasks than this in a group and no comparison is offered
PRACTICAL_DIFFERENCE = 0.10  # a share difference smaller than this is too small to matter, however certain
FOLLOW_UP = timedelta(days=30)
Z_SCORE = 1.96  # 95% intervals
EFFORT_KINDS = ("intended", "corrective", "operational")  # a "wait" entry is time spent waiting, which is never effort
ADVERSE_KINDS = frozenset({"defect", "reversion", "incident"})
REVIEW_STATES = ("clean", "findings", "shared", "missing")
GROUPINGS = {"group": "original group", "actual_profile": "profile that ran", "mode": "dispatch mode"}


@dataclass(frozen=True)
class Effort:
    """Owner involvement: how many times, and optionally how many minutes."""

    kind: str
    count: int
    minutes: float | None


@dataclass(frozen=True)
class Event:
    """Something that happened to the work: a failed check, defect, reversion or incident, clearly or ambiguously its own."""

    kind: str
    at: datetime
    ambiguous: bool
    new_requirement: bool


@dataclass(frozen=True)
class Finding:
    """One review finding, with what was done about it, whether anyone independent confirmed it, and what the Owner decided."""

    shared_review: bool
    disposition: str
    validation: str
    judgment: str


@dataclass(frozen=True)
class Span:
    """A stretch of working time; waits are never recorded as spans."""

    start: datetime
    end: datetime


@dataclass(frozen=True)
class Consumption:
    """What one execution used: reported tokens and an estimated quota impact, each possibly unknown, and whether it is account-wide."""

    tokens: int | None
    quota: float | None
    account_wide: bool


@dataclass(frozen=True)
class Record:
    """Everything known about one assignment, with its supporting, retried and corrective Tasks already counted in."""

    task_id: int
    experiment: str
    config_version: int
    group: str  # the original group, which an override never changes
    mode: str
    actual_profile: str
    overridden: bool
    mixed: bool
    drawn_at: datetime
    accepted_at: datetime | None
    escalated: bool
    review_state: str
    efforts: tuple[Effort, ...]
    events: tuple[Event, ...]
    findings: tuple[Finding, ...]
    spans: tuple[Span, ...]
    consumption: tuple[Consumption, ...]


@dataclass(frozen=True)
class Proportion:
    """`successes` of `total`, with a 95% Wilson interval; `rate` is None when nothing was counted."""

    successes: int
    total: int
    low: float
    high: float

    @property
    def rate(self) -> float | None:
        """Returns the share, or None when there is nothing to divide."""
        return self.successes / self.total if self.total else None


@dataclass(frozen=True)
class EffortSummary:
    """Counts per kind of effort; minutes are optional estimates, None where no entry carried one."""

    counts: Mapping[str, int]
    minutes: Mapping[str, float | None]
    without_estimate: int


@dataclass(frozen=True)
class QualitySummary:
    """Acceptance and what went wrong before acceptance, through 30 days after it, and later."""

    tasks: int
    accepted: Proportion
    checks_failed: int
    defects_before_acceptance: int  # adverse events before acceptance, or all of them while the work is not accepted
    adverse_within_30_days: Proportion  # accepted tasks with a clear adverse event; only tasks whose 30 days are over
    ambiguous_only_within_30_days: int  # tasks that look adverse only if an ambiguous event is theirs
    adverse_later: int  # accepted tasks with a clear adverse event after day 30; follow-up never really ends
    follow_up_incomplete: int  # accepted tasks still inside their 30 days
    ambiguous_events: int
    excluded_new_requirements: int


@dataclass(frozen=True)
class ReviewSummary:
    """Review evidence kept apart: how reviews ended, and each finding's disposition, validation and Owner judgment."""

    states: Mapping[str, int]
    escalated: int
    mixed: int
    overridden: int
    dispositions: Mapping[str, int]
    validations: Mapping[str, int]
    judgments: Mapping[str, int]
    shared_findings: int


@dataclass(frozen=True)
class ElapsedSummary:
    """Working time with overlaps counted once; `typical` is the median per task, None when no spans were recorded."""

    hours: float | None
    typical: float | None
    shortest: float | None
    longest: float | None
    tasks_without_spans: int


@dataclass(frozen=True)
class ConsumptionSummary:
    """Reported tokens and estimated quota impact, never added together; account-wide activity is counted but not attributed."""

    reported_tokens: int | None
    estimated_quota: float | None
    tasks_reporting_tokens: int
    tasks_without_tokens: int
    account_wide_entries: int


@dataclass(frozen=True)
class GroupSummary:
    """One group's whole-task outcomes."""

    name: str
    tasks: int
    thin: bool
    quality: QualitySummary
    effort: EffortSummary
    review: ReviewSummary
    elapsed: ElapsedSummary
    consumption: ConsumptionSummary


@dataclass(frozen=True)
class Contrast:
    """The difference in one share between two groups, with its interval and what can fairly be said about it."""

    metric: str
    left: str
    right: str
    difference: float | None
    low: float | None
    high: float | None
    verdict: str


@dataclass(frozen=True)
class Comparison:
    """A comparison by one grouping: the groups, their pairwise contrasts, the period they share and how far to trust it."""

    by: str
    groups: tuple[GroupSummary, ...]
    contrasts: tuple[Contrast, ...]
    period: tuple[datetime, datetime] | None
    outside_period: int
    causal: bool
    caveats: tuple[str, ...]


def wilson(successes: int, total: int) -> Proportion:
    """Returns `successes` of `total` with its 95% Wilson interval; the interval is 0 to 1 when nothing was counted."""
    if total == 0:
        return Proportion(0, 0, 0.0, 1.0)
    share = successes / total
    denominator = 1 + Z_SCORE**2 / total
    centre = (share + Z_SCORE**2 / (2 * total)) / denominator
    spread = Z_SCORE * math.sqrt(share * (1 - share) / total + Z_SCORE**2 / (4 * total**2)) / denominator
    return Proportion(successes, total, max(0.0, centre - spread), min(1.0, centre + spread))


def contrast(metric: str, left: tuple[str, Proportion], right: tuple[str, Proportion]) -> Contrast:
    """Returns the difference `left - right` in a share, with Newcombe's 95% interval and a plain verdict.

    A group under THIN_SAMPLE tasks gets no difference at all. Otherwise an interval that excludes zero is "different" only when the
    difference also reaches PRACTICAL_DIFFERENCE; one that sits wholly inside that range is "equivalent"; the rest is "uncertain".
    """
    (left_name, first), (right_name, second) = left, right
    if first.total < THIN_SAMPLE or second.total < THIN_SAMPLE:
        return Contrast(metric, left_name, right_name, None, None, None, "too few tasks to compare")
    assert first.rate is not None and second.rate is not None
    difference = first.rate - second.rate
    low = difference - math.hypot(first.rate - first.low, second.high - second.rate)
    high = difference + math.hypot(first.high - first.rate, second.rate - second.low)
    if low > 0 or high < 0:
        verdict = "practical difference" if abs(difference) >= PRACTICAL_DIFFERENCE else "real but too small to matter"
    elif low > -PRACTICAL_DIFFERENCE and high < PRACTICAL_DIFFERENCE:
        verdict = "equivalent within the practical range"
    else:
        verdict = "uncertain"
    return Contrast(metric, left_name, right_name, difference, low, high, verdict)


def _time(value: object) -> datetime | None:
    """Returns the ISO timestamp as a datetime, or None when it is missing or unreadable."""
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _efforts(raw: Iterable[Mapping[str, object]]) -> tuple[Effort, ...]:
    """Returns the Owner-effort entries, leaving out waits and anything of an unknown kind."""
    entries = []
    for item in raw:
        if item.get("kind") not in EFFORT_KINDS:
            continue
        minutes = item.get("minutes")
        count = item.get("count", 1)
        entries.append(Effort(str(item["kind"]), int(count) if isinstance(count, int | float) else 1, float(minutes) if isinstance(minutes, int | float) else None))
    return tuple(entries)


def _events(raw: Iterable[Mapping[str, object]]) -> tuple[Event, ...]:
    """Returns the events that have a readable time."""
    events = []
    for item in raw:
        moment = _time(item.get("at"))
        if moment is not None:
            events.append(Event(str(item.get("kind", "")), moment, item.get("attribution") == "ambiguous", bool(item.get("new_requirement"))))
    return tuple(events)


def _spans(raw: Iterable[Mapping[str, object]]) -> tuple[Span, ...]:
    """Returns the working spans that start and end at readable times, in order."""
    spans = []
    for item in raw:
        start, end = _time(item.get("start")), _time(item.get("end"))
        if start is not None and end is not None and end >= start:
            spans.append(Span(start, end))
    return tuple(spans)


def _consumption(raw: Iterable[Mapping[str, object]]) -> tuple[Consumption, ...]:
    """Returns the consumption entries, keeping a missing reading as None."""
    entries = []
    for item in raw:
        tokens, quota = item.get("tokens"), item.get("quota")
        entries.append(Consumption(int(tokens) if isinstance(tokens, int | float) else None, float(quota) if isinstance(quota, int | float) else None, bool(item.get("account_wide"))))
    return tuple(entries)


def _family(root: Task) -> list[Task]:
    """Returns the Task and every Task descended from it: its support, retries and corrections."""
    found, frontier = [root], [root.id]
    while frontier:
        children = list(Task.objects.filter(parent_id__in=frontier))
        found.extend(children)
        frontier = [child.id for child in children]
    return found


def _record(assignment: ExperimentAssignment) -> Record:
    """Returns the one Record for an assignment, merging the outcomes of its whole family of Tasks."""
    family = _family(assignment.task)
    outcomes = list(TaskOutcome.objects.filter(task__in=family).order_by("task_id"))
    root_outcome = next((outcome for outcome in outcomes if outcome.task_id == assignment.task_id), None)
    decision = DispatchDecision.objects.filter(task=assignment.task).order_by("-at", "-id").first()
    return Record(
        task_id=assignment.task_id,
        experiment=assignment.experiment.name,
        config_version=assignment.config_version,
        group=assignment.group,
        mode=decision.mode if decision and decision.mode else "unknown",
        actual_profile=assignment.override_profile or assignment.actual_profile or "unknown",
        overridden=assignment.overridden,
        mixed=assignment.mixed,
        drawn_at=assignment.drawn_at,
        accepted_at=root_outcome.accepted_at if root_outcome else None,
        escalated=any(outcome.escalated for outcome in outcomes),
        review_state=root_outcome.review_state if root_outcome else "missing",
        efforts=tuple(e for outcome in outcomes for e in _efforts(outcome.efforts)),
        events=tuple(e for outcome in outcomes for e in _events(outcome.events)),
        findings=tuple(
            Finding(item.get("review") == "shared", str(item.get("disposition") or "open"), str(item.get("validation") or "unvalidated"), str(item.get("judgment") or "none"))
            for outcome in outcomes
            for item in outcome.findings
        ),
        spans=tuple(s for outcome in outcomes for s in _spans(outcome.spans)),
        consumption=tuple(c for outcome in outcomes for c in _consumption(outcome.consumption)),
    )


def load_records() -> list[Record]:
    """Returns one Record per experiment assignment, oldest first."""
    return [_record(assignment) for assignment in ExperimentAssignment.objects.select_related("task", "experiment").order_by("id")]


def _union_hours(spans: Sequence[Span]) -> float:
    """Returns the hours covered by the spans, an overlap counted once."""
    total, reach = timedelta(), None
    for span in sorted(spans, key=lambda s: s.start):
        start = span.start if reach is None or span.start > reach else reach
        if reach is None or span.end > reach:
            total += span.end - start
            reach = span.end
    return total.total_seconds() / 3600


def _quality(records: Sequence[Record], now: datetime) -> QualitySummary:
    """Returns acceptance and adverse events for the records: before acceptance, within 30 days after it, and later."""
    accepted = [r for r in records if r.accepted_at]
    before = failed = ambiguous = excluded = later = incomplete = ambiguous_only = 0
    complete_adverse = complete = 0
    for record in records:
        counted = [e for e in record.events if not e.new_requirement]
        excluded += len(record.events) - len(counted)
        ambiguous += sum(e.ambiguous for e in counted)
        clear = [e for e in counted if not e.ambiguous]
        end = record.accepted_at
        failed += sum(e.kind == "check_failed" for e in clear if end is None or e.at <= end)
        before += sum(e.kind in ADVERSE_KINDS for e in clear if end is None or e.at <= end)
        if end is None:
            continue
        window = end + FOLLOW_UP
        later += any(e.kind in ADVERSE_KINDS and e.at > window for e in clear)
        if now < window:
            incomplete += 1
            continue
        complete += 1
        within = [e for e in counted if e.kind in ADVERSE_KINDS and end < e.at <= window]
        complete_adverse += any(not e.ambiguous for e in within)
        ambiguous_only += bool(within) and all(e.ambiguous for e in within)
    return QualitySummary(len(records), wilson(len(accepted), len(records)), failed, before, wilson(complete_adverse, complete), ambiguous_only, later, incomplete, ambiguous, excluded)


def _effort(records: Sequence[Record]) -> EffortSummary:
    """Returns effort counts per kind, with minutes summed only where an entry gave an estimate."""
    counts = dict.fromkeys(EFFORT_KINDS, 0)
    minutes: dict[str, float | None] = dict.fromkeys(EFFORT_KINDS)
    without = 0
    for entry in (e for r in records for e in r.efforts):
        counts[entry.kind] += entry.count
        if entry.minutes is None:
            without += 1
        else:
            minutes[entry.kind] = (minutes[entry.kind] or 0.0) + entry.minutes
    return EffortSummary(counts, minutes, without)


def _review(records: Sequence[Record]) -> ReviewSummary:
    """Returns how reviews ended and each finding's disposition, validation and Owner judgment, counted apart."""
    findings = [f for r in records for f in r.findings]
    states = Counter(r.review_state if r.review_state in REVIEW_STATES else "missing" for r in records)
    return ReviewSummary(
        {state: states[state] for state in REVIEW_STATES},
        sum(r.escalated for r in records),
        sum(r.mixed for r in records),
        sum(r.overridden for r in records),
        dict(Counter(f.disposition for f in findings)),
        dict(Counter(f.validation for f in findings)),
        dict(Counter(f.judgment for f in findings)),
        sum(f.shared_review for f in findings),
    )


def _elapsed(records: Sequence[Record]) -> ElapsedSummary:
    """Returns working hours with overlaps across the whole group counted once, and the spread per task."""
    per_task = [_union_hours(r.spans) for r in records if r.spans]
    every_span = [s for r in records for s in r.spans]
    return ElapsedSummary(
        _union_hours(every_span) if every_span else None,
        median(per_task) if per_task else None,
        min(per_task) if per_task else None,
        max(per_task) if per_task else None,
        sum(not r.spans for r in records),
    )


def _consumed(records: Sequence[Record]) -> ConsumptionSummary:
    """Returns reported tokens and estimated quota separately; account-wide entries are counted but left out of both sums."""
    own = [(r, c) for r in records for c in r.consumption if not c.account_wide]
    tokens = [c.tokens for _, c in own if c.tokens is not None]
    quotas = [c.quota for _, c in own if c.quota is not None]
    reporting = {r.task_id for r, c in own if c.tokens is not None}
    return ConsumptionSummary(sum(tokens) if tokens else None, sum(quotas) if quotas else None, len(reporting), len(records) - len(reporting), sum(c.account_wide for r in records for c in r.consumption))


def summarize(name: str, records: Sequence[Record], *, now: datetime) -> GroupSummary:
    """Returns the whole-task outcomes of one group's records as of `now`."""
    return GroupSummary(name, len(records), len(records) < THIN_SAMPLE, _quality(records, now), _effort(records), _review(records), _elapsed(records), _consumed(records))


def _shared_period(buckets: Mapping[str, Sequence[Record]]) -> tuple[datetime, datetime] | None:
    """Returns when every group was drawing tasks, or None when the groups never drew at the same time."""
    ranges = [(min(r.drawn_at for r in rows), max(r.drawn_at for r in rows)) for rows in buckets.values() if rows]
    if len(ranges) < 2:
        return None
    start, end = max(low for low, _ in ranges), min(high for _, high in ranges)
    return (start, end) if start <= end else None


def compare(records: Sequence[Record], *, by: str, now: datetime) -> Comparison:
    """Returns the comparison of `records` grouped by `by` (one of GROUPINGS), restricted to the period every group shares.

    Only grouping by the original group of one experiment configuration is causal; the rest describes what happened.
    """
    everything: dict[str, list[Record]] = {}
    for record in records:
        everything.setdefault(str(getattr(record, by)), []).append(record)
    period = _shared_period(everything)
    caveats = []
    kept = everything
    outside = 0
    if len(everything) >= 2:
        if period is None:
            kept, outside = {name: [] for name in everything}, len(records)
            caveats.append("the groups were never drawn in the same period, so none of their tasks are comparable")
        else:
            kept = {name: [r for r in rows if period[0] <= r.drawn_at <= period[1]] for name, rows in everything.items()}
            outside = len(records) - sum(len(rows) for rows in kept.values())
            if outside:
                caveats.append(f"{outside} tasks drawn outside the shared period are left out of the contrasts and the summaries")
    kept_records = [r for rows in kept.values() for r in rows]
    experiments = {(r.experiment, r.config_version) for r in kept_records}
    causal = by == "group" and len(experiments) == 1 and len(kept) >= 2
    if by != "group":
        caveats.append("grouped by what actually ran, so the result is descriptive: the groups were not randomized")
    elif len(experiments) > 1:
        caveats.append("these tasks span more than one experiment or configuration version, so the result is descriptive")
    if causal and any(r.overridden or r.mixed for r in kept_records):
        caveats.append("some tasks were overridden or ran mixed; they stay in their original group, so this compares what was assigned, not what ran")
    summaries = tuple(summarize(name, rows, now=now) for name, rows in sorted(kept.items()))
    contrasts = []
    for index, left in enumerate(summaries):
        for right in summaries[index + 1 :]:
            contrasts.append(contrast("accepted", (left.name, left.quality.accepted), (right.name, right.quality.accepted)))
            contrasts.append(contrast("adverse within 30 days", (left.name, left.quality.adverse_within_30_days), (right.name, right.quality.adverse_within_30_days)))
    if any(s.quality.follow_up_incomplete for s in summaries):
        caveats.append("some accepted tasks are still inside their 30 days; adverse rates count only those whose follow-up is over")
    return Comparison(by, summaries, tuple(contrasts), period, outside, causal, tuple(caveats))
