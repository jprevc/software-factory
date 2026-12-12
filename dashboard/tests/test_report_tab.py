import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.test import Client
from pytest_django.fixtures import Settings

from core.models import Report, Run, WorkItem

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"


def get(query: str = "", path: str = "/report") -> str:
    response = Client().get(path + query, HTTP_HOST=HOST)
    assert response.status_code == 200
    return response.content.decode()


def week(i: int) -> str:
    return (datetime(2026, 10, 1) + timedelta(days=7 * i)).date().isoformat()


def file(i: int, audit: dict | None = None, markdown: str = "", **factory: float) -> Report:
    return Report.objects.create(
        week=week(i), filed_at=datetime(2026, 10, 8, tzinfo=UTC) + timedelta(days=7 * i),
        factory={"runs": 10, "cost": 5, **factory}, sessions={"sessions": 4, "input_tokens": 3_000_000, "big_results": 2},
        audit=audit, audit_markdown=markdown, audit_url="https://x/c" if markdown else "")


def test_a_nothing_row_holds_the_summary() -> None:
    file(0, {"summary": "Thin data, no change."})
    body = get()
    assert "Nothing</span>" in body and "Thin data, no change." in body


def test_an_unblocked_report_gets_an_answer_row_and_its_markdown_under_unexplained() -> None:
    file(0, None, "First line of the answer\nsecond line")
    body = get()
    assert "Answer</span>" in body and 'href="https://x/c"' in body
    assert body.count("First line of the answer") == 2  # the row, and the full markdown under Still unexplained
    assert "second line" in body


def test_changes_suggestions_and_verdicts_read_the_next_report() -> None:
    WorkItem.objects.create(kind="agent_pr", repo="o/app", number=7, state="merged")
    file(0, {"summary": "s", "changed": [{"what": "Trim reads", "why": "y", "metric": "cost", "from": 5, "to": 3,
                                          "pr": "https://github.com/o/app/pull/7"}],
             "suggestions": [{"what": "Compact sooner", "detail": "d", "metric": "compactions", "from": 3, "to": 1}],
             "unexplained": [{"lead": "Odd spike", "would_explain": "the run log"}]})
    file(1, {"summary": "none"}, cost=4)
    body = get("?week=" + week(0))
    assert "Moved" in body and "$5.00 → $4.00 · target $3.00" in body
    assert "Judged in the next Report" in body  # the suggestion: week 1 holds no compactions number
    assert "app#7" in body and "merged" in body and "Odd spike" in body and "the run log" in body
    assert re.search(r'<tr class="sel wk">', body)


def test_the_ledger_shows_eight_weeks_then_appends_the_rest() -> None:
    for i in range(10):
        file(i, {"summary": f"summary {i}"})
    body = get()
    assert [f"summary {i}" in body for i in (9, 2, 1, 0)] == [True, True, False, False]
    assert "Show older weeks" in body
    link = re.search(r'hx-get="([^"]+)"', body)
    assert link
    rows = get(path=link.group(1).split("?")[0], query="?" + link.group(1).split("?")[1])
    assert "summary 1" in rows and "summary 0" in rows and "summary 2" not in rows
    assert "<html" not in rows


def test_eight_weeks_or_fewer_have_no_append() -> None:
    for i in range(8):
        file(i, {"summary": "s"})
    assert "Show older weeks" not in get()


def test_week_bars_wait_for_a_second_week() -> None:
    file(0, {"summary": "s"})
    assert "wk-bars" not in get()
    file(1, {"summary": "s"}, cost=6)
    body = get()
    assert "<title>Week from 8 Oct: $6.00</title>" in body
    assert 'class="on"' in body


def test_so_far_shows_the_factory_only_with_no_sessions_or_audit() -> None:
    file(0, {"summary": "s", "unexplained": [{"lead": "Lead", "would_explain": "x"}]})
    Run.objects.create(repo="o/a", run_id=1, job="implement (1)", kind="implement", status="completed",
                       finished_at=datetime.now(UTC), result="pr", cost_usd=1.25)
    body = get("?week=now")
    assert "This week so far" in body and "come with monday" in body.lower()
    assert "Your sessions" in body and "input tokens" not in body and "Still unexplained" not in body
    assert "Lead" not in body


def test_labels_come_from_the_metrics_config(settings: Settings, tmp_path: Path) -> None:
    config = tmp_path / "m.json"
    config.write_text(json.dumps({"metrics": [{"key": "cost", "label": "Spend, relabelled", "unit": "USD", "better": "lower"}]}))
    settings.REPORT_METRICS = config
    file(0, {"summary": "s", "changed": [{"what": "w", "why": "y", "metric": "cost", "from": 5, "to": 3}]}, cost=5)
    assert get().count("Spend, relabelled") >= 2  # the ledger's Number column and the board


def test_the_board_names_the_report_and_the_week_picker_links() -> None:
    item = WorkItem.objects.create(kind="report", repo="o/factory-board", number=12, url="https://github.com/o/factory-board/issues/12")
    r = file(0, {"summary": "s"})
    r.work_item = item
    r.save()
    file(1, {"summary": "s"})
    body = get("?week=" + week(0))
    assert "factory-board#12" in body and "filed 8 Oct" in body
    assert f'href="/report?week={week(1)}"' in body and "Later →</a>" in body
    assert 'href="/report?week=now"' in body


def test_an_empty_dashboard_still_renders() -> None:
    assert "No Report filed yet" in get()
    assert "This week so far" in get("?week=now")
