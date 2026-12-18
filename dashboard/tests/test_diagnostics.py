"""Diagnostics: declared operations over two fixture sources and the host, with nothing raw, personal or secret getting out."""

import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.core.management import call_command

from core import diagnostics
from core.models import DiagnosticEvidence

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
SECRET = "sk-live-SECRET123"
PERSON = "jane.doe@example.com"


def _write_definition(project_dir: Path, operations: dict[str, object]) -> None:
    """Writes the project's versioned definition file."""
    (project_dir / ".factory").mkdir(exist_ok=True)
    (project_dir / ".factory/diagnostics.json").write_text(json.dumps({"version": 1, "operations": operations}))


@pytest.fixture
def project_dir(tmp_path: Path) -> Path:
    """A project with a scrape log (JSON lines), a SQLite orders file and an operation for each, plus the host's disk."""
    records = [
        {"at": (NOW - timedelta(minutes=5)).isoformat(), "outcome": "listings", "count": 12, "note": f"user {PERSON} token {SECRET}"},
        {"at": (NOW - timedelta(minutes=9)).isoformat(), "outcome": "empty", "count": 0, "note": "page blank"},
        {"at": (NOW - timedelta(minutes=9)).isoformat(), "outcome": f"error for {PERSON}", "count": 3, "note": ""},
        {"at": (NOW - timedelta(hours=30)).isoformat(), "outcome": "listings", "count": 99, "note": "too old"},
    ]
    (tmp_path / "scrape.jsonl").write_text("\n".join(json.dumps(record) for record in records) + "\nnot json\n")
    connection = sqlite3.connect(tmp_path / "shop.sqlite3")
    connection.execute("create table orders (status text, email text, total real, placed text)")
    connection.executemany(
        "insert into orders values (?, ?, ?, ?)",
        [("paid", PERSON, 20.0, NOW.isoformat()), ("paid", "x@example.com", 5.0, NOW.isoformat()), ("refunded", PERSON, 7.0, NOW.isoformat())],
    )
    connection.commit()
    connection.close()
    _write_definition(
        tmp_path,
        {
            "scrape_outcomes": {
                "kind": "jsonl",
                "path": "scrape.jsonl",
                "time_field": "at",
                "label_field": "outcome",
                "labels": ["listings", "empty", "failed"],
                "arguments": {"window_hours": {"low": 1, "default": 24, "high": 72}},
                "max_age_minutes": 30,
            },
            "orders_by_status": {
                "kind": "sqlite",
                "path": "shop.sqlite3",
                "query": "select status, count(*) from orders where :window_hours > 0 group by status",
                "labels": ["paid", "refunded"],
                "arguments": {"window_hours": {"low": 1, "default": 24, "high": 24}},
            },
            "disk": {"kind": "host", "metric": "disk_free_fraction"},
        },
    )
    return tmp_path


def test_two_fixture_sources_and_the_host_return_labelled_numbers(project_dir: Path) -> None:
    scrape = diagnostics.collect_one(project_dir, "shop", "scrape_outcomes", now=NOW)
    orders = diagnostics.collect_one(project_dir, "shop", "orders_by_status", now=NOW)
    disk = diagnostics.collect_one(project_dir, "shop", "disk", now=NOW)
    assert scrape.values == {"listings": 1.0, "empty": 1.0, "other": 1.0}  # the 30-hour-old record is outside the window
    assert orders.values == {"paid": 2.0, "refunded": 1.0}
    assert list(disk.values) == ["disk_free_fraction"] and 0 <= disk.values["disk_free_fraction"] <= 1
    assert not (scrape.failure or orders.failure or disk.failure)


def test_evidence_names_where_it_came_from_and_whether_it_is_fresh(project_dir: Path) -> None:
    evidence = diagnostics.collect_one(project_dir, "shop", "scrape_outcomes", now=NOW)
    assert (evidence.project, evidence.operation, evidence.kind) == ("shop", "scrape_outcomes", "jsonl")
    assert len(evidence.revision) == 12
    assert evidence.source_time == NOW - timedelta(minutes=5)
    assert evidence.is_fresh(max_age_minutes=30)
    assert not evidence.is_fresh(max_age_minutes=3)


def test_a_stale_window_with_no_records_is_a_collection_failure(project_dir: Path) -> None:
    evidence = diagnostics.collect_one(project_dir, "shop", "scrape_outcomes", now=NOW + timedelta(days=5))
    assert evidence.failure == "no records in window" and evidence.values == {}


@pytest.mark.parametrize(
    ("operation", "arguments", "reason"),
    [
        ("rm -rf /", {}, "operation not declared"),
        ("scrape_outcomes", {"path": "/etc/passwd"}, "argument not declared"),
        ("scrape_outcomes", {"window_hours": 500}, "argument out of bounds"),
        ("scrape_outcomes", {"window_hours": "1; drop table orders"}, "argument out of bounds"),
        ("scrape_outcomes", {"window_hours": True}, "argument out of bounds"),
    ],
)
def test_undeclared_operations_and_arguments_are_rejected_without_echo(project_dir: Path, operation: str, arguments: dict[str, object], reason: str) -> None:
    evidence = diagnostics.collect_one(project_dir, "shop", operation, arguments=arguments, now=NOW)
    assert evidence.failure == reason and evidence.values == {}
    assert operation not in (evidence.operation, evidence.failure) or operation == "scrape_outcomes"


def test_a_source_path_cannot_leave_the_project(project_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.jsonl").write_text(json.dumps({"at": NOW.isoformat()}))
    (project_dir / "link.jsonl").symlink_to(outside / "secret.jsonl")
    _write_definition(project_dir, {"linked": {"kind": "jsonl", "path": "link.jsonl", "time_field": "at"}})
    assert diagnostics.collect_one(project_dir, "shop", "linked", now=NOW).failure == "source unavailable"
    _write_definition(project_dir, {"up": {"kind": "jsonl", "path": "../x.jsonl", "time_field": "at"}})
    assert diagnostics.collect_one(project_dir, "shop", "up", now=NOW).failure == "definition invalid"


@pytest.mark.parametrize("query", ["select 1; drop table orders", "delete from orders", "select 1 from orders; select 2", "pragma writable_schema=1"])
def test_a_definition_whose_query_could_write_is_invalid(project_dir: Path, query: str) -> None:
    _write_definition(project_dir, {"bad": {"kind": "sqlite", "path": "shop.sqlite3", "query": query}})
    assert diagnostics.collect_one(project_dir, "shop", "bad", now=NOW).failure == "definition invalid"


def test_missing_definition_is_reported(tmp_path: Path) -> None:
    assert diagnostics.collect_one(tmp_path, "shop", "anything", now=NOW).failure == "no definition"


def test_an_unreadable_source_fails_with_a_fixed_reason_not_its_error(project_dir: Path, caplog: pytest.LogCaptureFixture) -> None:
    (project_dir / "shop.sqlite3").write_text("not a database " + SECRET)
    with caplog.at_level(logging.DEBUG):
        evidence = diagnostics.collect_one(project_dir, "shop", "orders_by_status", now=NOW)
    assert evidence.failure == "source unreadable"
    assert SECRET not in caplog.text and str(project_dir) not in evidence.failure


def test_nothing_personal_or_secret_reaches_results_storage_output_or_logs(project_dir: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str], db: None) -> None:
    with caplog.at_level(logging.DEBUG):
        results = diagnostics.collect_all(project_dir, "shop", now=NOW)
        results.append(diagnostics.collect_one(project_dir, "shop", f"read {SECRET} {PERSON}", now=NOW))
        call_command("diagnostics", "shop", str(project_dir))
    everything = repr(results) + caplog.text + capsys.readouterr().out
    everything += "".join(json.dumps(row.values) + row.operation + row.failure + row.kind for row in DiagnosticEvidence.objects.all())
    for forbidden in (SECRET, PERSON, "page blank", "jane", "example.com", "token"):
        assert forbidden not in everything


def test_collect_all_stores_every_declared_operation_and_failures(project_dir: Path, db: None) -> None:
    (project_dir / "scrape.jsonl").unlink()
    diagnostics.collect_all(project_dir, "shop", now=NOW)
    stored = {row.operation: row for row in DiagnosticEvidence.objects.all()}
    assert set(stored) == {"scrape_outcomes", "orders_by_status", "disk"}
    assert stored["scrape_outcomes"].failure == "source unavailable"
    assert stored["orders_by_status"].values == {"paid": 2.0, "refunded": 1.0}


def test_evidence_older_than_fourteen_days_is_pruned(project_dir: Path, db: None) -> None:
    diagnostics.collect_all(project_dir, "shop", now=NOW - timedelta(days=15))
    diagnostics.collect_all(project_dir, "shop", now=NOW)
    assert diagnostics.prune(now=NOW) == 3
    assert DiagnosticEvidence.objects.count() == 3
