"""Project diagnostics: finds the operations a project declares and collects only those, returning sanitized evidence.

A project versions `.factory/diagnostics.json` beside its code. It declares each operation: where
its data lives (a JSON-lines file, a read-only SQLite file, or the host's own disk and load), the
one measure to take, the labels a result may carry, and the bounded integer arguments a caller may
pass. Nothing else runs: an undeclared operation or argument is rejected, no shell or network is
involved, and a source path cannot leave the project directory.

Filtering happens here, before anything is stored or shown to an agent. A result is a set of
labelled numbers. A label outside the declared list becomes `other`, and a failure is one fixed
sentence from `REASONS`, never an exception message, a path or a record.
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from django.utils import timezone

from .models import DiagnosticEvidence

logger = logging.getLogger(__name__)

DEFINITION = Path(".factory/diagnostics.json")
KEEP = timedelta(days=14)  # temporary diagnostics, per the plan's retention table
KINDS = ("jsonl", "sqlite", "host")
MEASURES = ("count", "sum", "max")
HOST_METRICS = ("disk_free_fraction", "load_per_cpu")
LABEL_PATTERN = re.compile(r"^[a-z0-9_.-]{1,40}$")
NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
OTHER = "other"
MAX_RECORDS = 50_000  # a bounded read: more lines than this in a file is a failure, not a long wait
REASONS = (
    "no definition",
    "definition invalid",
    "operation not declared",
    "argument not declared",
    "argument out of bounds",
    "source unavailable",
    "source unreadable",
    "too many records",
    "no records in window",
)


@dataclass(frozen=True)
class Bound:
    """The inclusive integer range a caller's argument must fall in, with the value used when it passes none."""

    low: int
    high: int
    default: int


@dataclass(frozen=True)
class Operation:
    """One approved diagnostic: its source, its single measure and the labels and arguments it allows."""

    name: str
    kind: str
    path: str = ""  # relative to the project directory
    time_field: str = ""
    label_field: str = ""
    value_field: str = ""
    measure: str = "count"
    query: str = ""
    metric: str = ""
    labels: tuple[str, ...] = ()
    arguments: dict[str, Bound] = field(default_factory=dict)
    max_age_minutes: int = 60


@dataclass(frozen=True)
class Evidence:
    """What one collection yields: labelled numbers with their provenance and freshness, or one fixed failure reason."""

    project: str
    operation: str
    kind: str
    revision: str  # the definition file's content hash, so evidence names the rules that filtered it
    collected_at: datetime
    source_time: datetime | None
    values: dict[str, float]
    failure: str = ""

    def is_fresh(self, *, max_age_minutes: int) -> bool:
        """Returns True when the newest data behind the values is no older than the operation allows."""
        return self.source_time is not None and self.collected_at - self.source_time <= timedelta(minutes=max_age_minutes)


class DefinitionError(ValueError):
    """The project's definition file is missing or breaks the schema; its text is always fixed."""


def _text(entry: dict[str, Any], key: str, *, pattern: re.Pattern[str] = NAME_PATTERN, required: bool = False) -> str:
    """Returns the entry's string for the key, "" when absent and not required, and raises DefinitionError when it breaks the pattern."""
    value = entry.get(key, "")
    if (value == "" and not required) or (isinstance(value, str) and pattern.match(value)):
        return str(value)
    raise DefinitionError(key)


def _parse_bound(raw: Any) -> Bound:
    """Returns the Bound for one declared argument, raising DefinitionError unless low <= default <= high are all integers."""
    if not isinstance(raw, dict):
        raise DefinitionError("argument")
    low, default, high = raw.get("low"), raw.get("default"), raw.get("high")
    if not (isinstance(low, int) and isinstance(default, int) and isinstance(high, int)) or isinstance(default, bool) or isinstance(low, bool) or isinstance(high, bool):
        raise DefinitionError("argument")
    if not low <= default <= high:
        raise DefinitionError("argument")
    return Bound(low=low, high=high, default=default)


def _parse_operation(name: str, entry: Any) -> Operation:
    """Returns the validated Operation, raising DefinitionError on any field the schema does not allow."""
    if not isinstance(entry, dict) or not NAME_PATTERN.match(name):
        raise DefinitionError("operation")
    kind = entry.get("kind")
    if kind not in KINDS:
        raise DefinitionError("kind")
    labels = entry.get("labels", [])
    if not isinstance(labels, list) or not all(isinstance(label, str) and LABEL_PATTERN.match(label) for label in labels):
        raise DefinitionError("labels")
    measure = entry.get("measure", "count")
    max_age = entry.get("max_age_minutes", 60)
    if measure not in MEASURES or not isinstance(max_age, int) or isinstance(max_age, bool) or max_age < 1:
        raise DefinitionError("measure")
    arguments = entry.get("arguments", {})
    if not isinstance(arguments, dict) or not all(NAME_PATTERN.match(str(key)) for key in arguments):
        raise DefinitionError("arguments")
    operation = Operation(
        name=name,
        kind=kind,
        path=_text(entry, "path", pattern=re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")),
        time_field=_text(entry, "time_field"),
        label_field=_text(entry, "label_field"),
        value_field=_text(entry, "value_field"),
        measure=measure,
        query=str(entry.get("query", "")),
        metric=_text(entry, "metric"),
        labels=tuple(labels),
        arguments={key: _parse_bound(raw) for key, raw in arguments.items()},
        max_age_minutes=max_age,
    )
    _check_complete(operation)
    return operation


def _check_complete(operation: Operation) -> None:
    """Raises DefinitionError when the operation lacks what its kind needs, or its path or query could reach beyond the declaration."""
    if operation.kind == "host":
        if operation.metric not in HOST_METRICS:
            raise DefinitionError("metric")
        return
    if not operation.path or ".." in Path(operation.path).parts:
        raise DefinitionError("path")
    if operation.kind == "jsonl" and not operation.time_field:
        raise DefinitionError("time_field")
    if operation.kind == "jsonl" and operation.measure != "count" and not operation.value_field:
        raise DefinitionError("value_field")
    if operation.kind == "sqlite" and not _is_single_select(operation.query):
        raise DefinitionError("query")


def _is_single_select(query: str) -> bool:
    """Returns True for exactly one SELECT statement: no second statement and no write keyword."""
    lowered = query.strip().lower()
    return lowered.startswith("select") and ";" not in lowered and not re.search(r"\b(insert|update|delete|drop|alter|attach|pragma|create|replace)\b", lowered)


def load_definition(project_dir: Path) -> tuple[dict[str, Operation], str]:
    """Returns the project's declared operations by name and the definition's content hash; raises DefinitionError when missing or invalid."""
    try:
        raw = (project_dir / DEFINITION).read_bytes()
    except OSError:
        raise DefinitionError("missing") from None
    try:
        document = json.loads(raw)
    except ValueError:
        raise DefinitionError("json") from None
    operations = document.get("operations") if isinstance(document, dict) else None
    if document.get("version") != 1 or not isinstance(operations, dict):
        raise DefinitionError("version")
    return {name: _parse_operation(name, entry) for name, entry in operations.items()}, hashlib.sha256(raw).hexdigest()[:12]


def _resolve_arguments(operation: Operation, requested: dict[str, Any]) -> dict[str, int] | str:
    """Returns the arguments to use (declared defaults filled in), or the REASONS failure when one is undeclared or out of bounds."""
    for name in requested:
        if name not in operation.arguments:
            return REASONS[3]
    chosen: dict[str, int] = {}
    for name, bound in operation.arguments.items():
        value = requested.get(name, bound.default)
        if isinstance(value, bool) or not isinstance(value, int) or not bound.low <= value <= bound.high:
            return REASONS[4]
        chosen[name] = value
    return chosen


def _inside(project_dir: Path, relative: str) -> Path | None:
    """Returns the file's real path when it stays inside the project directory, otherwise None."""
    root = project_dir.resolve()
    candidate = (root / relative).resolve()
    return candidate if candidate.is_relative_to(root) and candidate.is_file() else None


def _label(raw: Any, operation: Operation) -> str:
    """Returns the record's label when the operation declares it, otherwise `other`."""
    return raw if isinstance(raw, str) and raw in operation.labels else OTHER


def _number(raw: Any) -> float | None:
    """Returns the value as a float when it is a real number, otherwise None (booleans and text are not numbers)."""
    return float(raw) if isinstance(raw, int | float) and not isinstance(raw, bool) else None


def _parse_time(raw: Any) -> datetime | None:
    """Returns the ISO time as an aware datetime, or None when it does not parse."""
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _combine(measure: str, total: dict[str, float], label: str, value: float) -> None:
    """Folds one value into the label's running total by the operation's measure."""
    total[label] = max(total.get(label, value), value) if measure == "max" else total.get(label, 0.0) + value


def _read_jsonl(operation: Operation, path: Path, window_hours: int, now: datetime) -> tuple[dict[str, float], datetime | None] | str:
    """Returns the labelled aggregate over the window and the newest record's time, or a REASONS failure; no record is kept."""
    totals: dict[str, float] = {}
    newest: datetime | None = None
    since = now - timedelta(hours=window_hours)
    try:
        with path.open(encoding="utf-8") as lines:
            for count, line in enumerate(lines, start=1):
                if count > MAX_RECORDS:
                    return REASONS[7]
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                at = _parse_time(record.get(operation.time_field)) if isinstance(record, dict) else None
                if at is None or at < since:
                    continue
                newest = max(newest, at) if newest else at
                value = 1.0 if operation.measure == "count" else _number(record.get(operation.value_field))
                if value is not None:
                    _combine(operation.measure, totals, _label(record.get(operation.label_field), operation), value)
    except (OSError, UnicodeDecodeError):
        return REASONS[6]
    return (totals, newest) if totals else REASONS[8]


def _read_sqlite(operation: Operation, path: Path, arguments: dict[str, int], now: datetime) -> tuple[dict[str, float], datetime | None] | str:
    """Returns the declared query's (label, number) rows as labelled values, read-only, or a REASONS failure."""
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only = ON")
            rows = connection.execute(operation.query, arguments).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return REASONS[6]
    totals: dict[str, float] = {}
    for row in rows:
        value = _number(row[1]) if len(row) > 1 else None
        if value is not None:
            _combine(operation.measure, totals, _label(row[0], operation), value)
    return (totals, now) if totals else REASONS[8]


def _read_host(operation: Operation, now: datetime) -> tuple[dict[str, float], datetime | None] | str:
    """Returns the host's disk-free fraction or one-minute load per CPU as one value named for the metric."""
    try:
        if operation.metric == "disk_free_fraction":
            usage = os.statvfs("/")
            value = usage.f_bavail / usage.f_blocks
        else:
            value = os.getloadavg()[0] / (os.cpu_count() or 1)
    except (OSError, ZeroDivisionError):
        return REASONS[6]
    return {operation.metric: round(value, 4)}, now


def collect_one(project_dir: Path, project: str, operation_name: str, *, arguments: dict[str, Any] | None = None, now: datetime | None = None) -> Evidence:
    """Returns sanitized evidence for one declared operation; any rejection or failure is an Evidence carrying one fixed reason.

    The operation and argument names the caller sent are never echoed into the evidence or the log when they are not declared.
    """
    now = now or timezone.now()
    try:
        operations, revision = load_definition(project_dir)
    except DefinitionError as error:
        reason = REASONS[0] if str(error) == "missing" else REASONS[1]
        return Evidence(project, "", "", "", now, None, {}, reason)

    def failed(reason: str, *, kind: str = "", name: str = "") -> Evidence:
        """Returns a failure Evidence that carries only the reason and the declared name."""
        return Evidence(project, name, kind, revision, now, None, {}, reason)

    operation = operations.get(operation_name)
    if operation is None:
        logger.warning("diagnostics: %s rejected an undeclared operation", project)
        return failed(REASONS[2])
    chosen = _resolve_arguments(operation, arguments or {})
    if isinstance(chosen, str):
        return failed(chosen, kind=operation.kind, name=operation.name)
    outcome: tuple[dict[str, float], datetime | None] | str
    if operation.kind == "host":
        outcome = _read_host(operation, now)
    else:
        path = _inside(project_dir, operation.path)
        if path is None:
            outcome = REASONS[5]
        elif operation.kind == "jsonl":
            outcome = _read_jsonl(operation, path, chosen.get("window_hours", 24), now)
        else:
            outcome = _read_sqlite(operation, path, chosen, now)
    if isinstance(outcome, str):
        return failed(outcome, kind=operation.kind, name=operation.name)
    values, source_time = outcome
    return Evidence(project, operation.name, operation.kind, revision, now, source_time, values)


def collect_all(project_dir: Path, project: str, *, now: datetime | None = None) -> list[Evidence]:
    """Collects every declared operation with its default arguments, stores each result and returns them; a missing definition yields one failure."""
    now = now or timezone.now()
    try:
        names = list(load_definition(project_dir)[0])
    except DefinitionError:
        names = [""]
    results = [collect_one(project_dir, project, name, now=now) for name in names]
    for evidence in results:
        store(evidence)
    return results


def store(evidence: Evidence) -> DiagnosticEvidence:
    """Saves the evidence and returns its row."""
    return DiagnosticEvidence.objects.create(
        project=evidence.project,
        operation=evidence.operation,
        kind=evidence.kind,
        revision=evidence.revision,
        collected_at=evidence.collected_at,
        source_time=evidence.source_time,
        values=evidence.values,
        failure=evidence.failure,
    )


def prune(*, now: datetime | None = None) -> int:
    """Deletes evidence older than the 14-day retention and returns how many rows went."""
    return DiagnosticEvidence.objects.filter(collected_at__lt=(now or timezone.now()) - KEEP).delete()[0]
