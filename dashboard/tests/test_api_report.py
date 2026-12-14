import json
from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client

from core import numbers
from core.models import Collection, Report, Run, WorkItem

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
# A fixed morning: PR 5 is opened the day before ("10 hours ago") and merged today ("2 hours ago").
# On the real clock this held only from 02:00 to 10:00 UTC.
NOW = datetime(2026, 12, 10, 8, tzinfo=UTC)


def get(query: str) -> dict:
    response = Client().get("/api/report" + query, HTTP_HOST=HOST)
    assert response.status_code == 200
    return json.loads(response.content)


def seed() -> datetime:
    now = NOW
    pr = WorkItem.objects.create(
        kind="agent_pr", repo="o/a", number=5, title="Fix it", url="https://x/5", state="merged",
        created_at=now - timedelta(hours=10), closed_at=now - timedelta(hours=2))
    WorkItem.objects.create(kind="agent_pr", repo="o/a", number=6, state="open", created_at=now)
    WorkItem.objects.create(kind="issue", repo="o/a", number=7, title="Q", state="open", labels=["needs-info"])
    WorkItem.objects.create(kind="issue", repo="o/a", number=8, state="open", labels=["ready-for-agent"])
    WorkItem.objects.create(kind="report", repo="o/board", number=1, state="open")
    for i, (kind, result, cost, item) in enumerate([
        ("implement", "pr", 1.5, pr), ("implement", "none (error)", 0.5, None), ("triage", "needs-info", 0.25, None),
        ("steward", "pr", 0.75, pr),
    ]):
        Run.objects.create(
            repo="o/a", run_id=i, job=f"j{i}", kind=kind, status="completed", finished_at=now, result=result,
            cost_usd=cost, turns=10, duration_s=120, skills=["tdd"] if i == 0 else [], tools={"Bash": 3}, work_item=item)
    Report.objects.create(week="2026-12-01", factory={"runs": 3}, sessions={"sessions": 2})
    return now


def test_the_report_has_a_fixed_shape() -> None:
    now = seed()
    Collection.objects.create(started_at=now - timedelta(minutes=5), duration_s=60)
    today = now.date().isoformat()
    body = get(f"?since={today}&until={today}")
    assert set(body) == {"since", "until", "factory", "reports", "board", "collected_at"}
    assert body["board"] == "o/board"
    assert body["reports"] == [{"week": "2026-12-01", "factory": {"runs": 3}, "sessions": {"sessions": 2}}]
    assert datetime.fromisoformat(body["collected_at"]) == now - timedelta(minutes=4)
    f = body["factory"]
    assert set(f) == {"totals", "outcomes", "merged", "waiting", "top_runs", "skills", "tdd_implement_runs", "implement_runs", "pitches", "security"}
    assert f["totals"] == {
        "runs": 4, "cost": 3.0, "stuck": 1, "asked_you": 1, "merged": 1, "opened": 1,
        "median_hours_to_merge": 8.0, "impl_no_result": 1,
        "pitches_filed": 0, "pitches_approved": 0, "security_findings": 0}
    assert [o["kind"] for o in f["outcomes"]] == ["implement", "triage", "steward"]
    assert f["outcomes"][0] == {
        "kind": "implement", "runs": 2, "results": {"pr": 1, "none (error)": 1}, "cost": 2.0,
        "median_minutes": 2.0, "median_turns": 10}
    assert f["merged"] == [{"repo": "o/a", "number": 5, "title": "Fix it", "url": "https://x/5", "hours_to_merge": 8.0, "rounds": 1}]
    assert [(w["number"], w["kind"]) for w in f["waiting"]] == [(6, "agent_pr"), (7, "issue")]
    assert f["top_runs"][0] == {
        "repo": "o/a", "issue": 5, "kind": "implement", "result": "pr", "url": "", "cost": 1.5, "turns": 10,
        "tools": {"Bash": 3}}
    assert f["skills"] == {"tdd": 1}
    assert (f["tdd_implement_runs"], f["implement_runs"]) == (1, 2)


def test_pitches_and_security_findings_are_counted_per_kind_and_severity() -> None:
    from typing import Any

    from core.models import Event

    def item(kind: str, number: int, labels: list[str], created: datetime, **kw: Any) -> WorkItem:
        return WorkItem.objects.create(kind=kind, repo="o/a", number=number, labels=labels, created_at=created, **kw)

    def event(w: WorkItem, kind: str, detail: str, at: datetime) -> None:
        Event.objects.create(work_item=w, source_id=f"{w.number}-{kind}-{detail}", kind=kind, detail=detail, at=at)

    day = NOW - timedelta(hours=3)
    old = NOW - timedelta(days=30)
    a = item("pitch", 1, ["pitch", "bug"], day)
    event(a, "labeled", "needs-triage", day)
    b = item("pitch", 2, ["pitch", "bug"], day)
    event(b, "labeled", "ready-for-agent", day)
    c = item("pitch", 3, ["pitch", "naming"], day)
    event(c, "labeled", "later", day)
    d = item("pitch", 4, ["pitch", "naming"], day, state="closed")
    event(d, "closed", "not_planned", day)
    e = item("pitch", 5, ["pitch", "bug"], old)   # filed long ago, approved before the window
    event(e, "labeled", "needs-triage", old)
    s1 = item("security", 6, ["security", "severity:high"], day)
    event(s1, "labeled", "incident", day)
    s2 = item("security", 7, ["security", "severity:low"], old, state="closed", closed_at=day)
    item("security", 8, ["security", "severity:high"], day)
    del s2
    today = NOW.date().isoformat()
    f = get(f"?since={today}&until={today}")["factory"]
    assert f["pitches"] == {
        "bug": {"filed": 2, "approved": 2, "parked": 0, "declined": 0},
        "naming": {"filed": 2, "approved": 0, "parked": 1, "declined": 1}}
    assert f["security"] == {
        "high": {"filed": 2, "closed": 0, "to_incident": 1},
        "low": {"filed": 0, "closed": 1, "to_incident": 0}}
    assert (f["totals"]["pitches_filed"], f["totals"]["pitches_approved"], f["totals"]["security_findings"]) == (4, 2, 2)


def test_the_totals_equal_the_metrics_tab() -> None:
    now = seed()
    first = (now - timedelta(days=6)).date()
    body = get(f"?since={first}&until={now.date()}")
    window = numbers.make_window("7d", now.date(), None)
    tab = numbers.factory_numbers(window)
    totals = body["factory"]["totals"]
    assert totals["runs"] == tab.runs.total
    assert totals["stuck"] == sum(tab.runs.stuck)
    assert totals["asked_you"] == sum(tab.runs.asked_you)
    assert totals["merged"] == sum(tab.pr_outcomes.merged)


def test_a_bad_window_is_a_400() -> None:
    for query in ("", "?since=2026-12-01", "?since=x&until=y", "?since=2026-12-09&until=2026-12-01", "?since=2020-01-01&until=2026-12-01"):
        assert Client().get("/api/report" + query, HTTP_HOST=HOST).status_code == 400


def test_only_the_last_six_reports_come_oldest_first() -> None:
    for i in range(8):
        Report.objects.create(week=f"2026-10-{i + 1:02d}")
    body = get("?since=2026-12-01&until=2026-12-02")
    assert [r["week"] for r in body["reports"]] == [f"2026-10-{i:02d}" for i in range(3, 9)]
    assert body["board"] is None and body["collected_at"] is None
