import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone

from core.collect import bump_stamp, current_stamp
from core.models import Collection, Deploy, Event, HostState, Report, Run, WorkItem

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
REPO = "o/app"
NOW = timezone.now()


@pytest.fixture(autouse=True)
def apps_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "apps.json"
    path.write_text(json.dumps({"board": "o/board", "apps": [{"name": "app", "repo": REPO, "deploy": "x"}]}))
    monkeypatch.setenv("FACTORY_APPS_JSON", str(path))


def item(number: int, labels: list[str], kind: str = "issue", repo: str = REPO, **fields: object) -> WorkItem:
    return WorkItem.objects.create(kind=kind, repo=repo, number=number, title=f"title {number}", url=f"https://gh/{number}", labels=labels,
                                   created_at=NOW - timedelta(days=1), **fields)


def asked(work_item: WorkItem, label: str, hours: int) -> None:
    Event.objects.create(work_item=work_item, source_id=f"{work_item.number}-{label}", kind="labeled", detail=label, at=NOW - timedelta(hours=hours))


def body(path: str = "/") -> str:
    response = Client().get(path, HTTP_HOST=HOST)
    assert response.status_code == 200
    return response.content.decode()


def section(html: str, table: str) -> str:
    return html.split(f'id="{table}"', 1)[1].split("</table>", 1)[0]


def test_every_row_has_a_kind_badge() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    asked(item(2, ["needs-info"], kind="incident", repo="o/board"), "needs-info", 2)
    pr = item(30, [], kind="agent_pr", state="open", ci_state="green", origin_repo=REPO, origin_number=3)
    item(3, ["agent-working"])
    html = body()
    for table, rows in (("waiting", 2), ("flight", 3)):
        part = section(html, table)
        assert part.count("<tr data-stage") == rows
        assert part.count('class="kind kind-') == rows
    assert "kind-pr" in section(html, "flight") and pr.url in section(html, "flight")


def test_waiting_on_you_is_oldest_first_and_counts_in_the_shell() -> None:
    for number, hours in ((1, 2), (2, 30), (3, 10)):
        asked(item(number, ["needs-info"]), "needs-info", hours)
    html = body()
    assert re.findall(r"title (\d)", section(html, "waiting")) == ["2", "3", "1"]
    assert "Waiting on you (3)" in html
    assert re.search(r"<title>[^<]*\(3\)[^<]*</title>", html)
    assert "Needs your answer" in section(html, "waiting")


def test_in_flight_is_in_station_order() -> None:
    item(1, ["ready-for-agent"], repo="o/zeta")
    item(2, ["needs-triage"], repo=REPO)
    item(3, ["agent-working"], repo=REPO)
    html = section(body(), "flight")
    assert re.findall(r'data-stage="([^"]+)"', html) == ["triage", "implementing", "queued"]
    assert re.findall(r'class="plate">([^<]+)<', html) == ["app", "app", "zeta"]


def test_the_job_column_shows_a_running_run() -> None:
    o = item(1, ["ready-for-agent"])
    Run.objects.create(repo=REPO, run_id=1, job="implement (1)", kind="implement", work_item=o, status="in_progress", started_at=NOW - timedelta(minutes=4))
    html = section(body(), "flight")
    assert "implement run · 4 min" in html
    assert 'class="dot pulse"' in html


def test_the_job_column_names_what_a_queued_item_waits_on() -> None:
    item(1, ["ready-for-agent"])
    html = section(body(), "flight")
    assert "waiting for the factory" in html and "pulse" not in html


def test_the_staleness_line_appears_after_five_minutes() -> None:
    Collection.objects.create(started_at=NOW - timedelta(minutes=2), ok=True)
    assert "Collection is behind" not in body()
    Collection.objects.all().delete()
    Collection.objects.create(started_at=NOW - timedelta(minutes=9), ok=True)
    Collection.objects.create(started_at=NOW - timedelta(minutes=1), ok=False, errors=1, error="GET /repos/o/app/pulls: HTTP 502")
    html = body()
    assert "Collection is behind" in html and "HTTP 502" in html


def test_line_status_has_a_row_for_units_apps_incidents_and_the_report() -> None:
    HostState.objects.create(key="unit:factory-relay", value={"result": "success", "timer": "active"}, updated_at=NOW)
    HostState.objects.create(key="unit:factory-autodeploy", value={"result": "exit-code", "timer": "active"}, updated_at=NOW)
    Deploy.objects.create(at=NOW, app="app", sha="abcdef0", result="ci-red")
    item(7, [], kind="incident", repo="o/board", state="open")
    Report.objects.create(week="2026-12-07")
    html = body().split('id="h-lines"', 1)[1]
    found = re.findall(r'class="line line-(\w+)">.*?class="name">([^<]+).*?class="state">([^<]+)<', html, re.S)
    rows = {name.strip(): f"{level}:{state}" for level, name, state in found}
    assert rows == {"factory-relay": "good:Good service", "factory-autodeploy": "down:Down", "app": "part:Part suspended",
                    "Incidents": "down:1 open", "Report": "good:Good service"}


def test_the_body_partial_is_the_polled_fragment() -> None:
    html = body("/now/body")
    assert "<html" not in html
    assert 'hx-get="/now/body"' in html and "every 1s" in html and "visibilityState" in html


def test_the_staleness_line_ignores_errors_older_than_the_last_success() -> None:
    Collection.objects.create(started_at=NOW - timedelta(days=3), ok=False, errors=1, error="old failure")
    Collection.objects.create(started_at=NOW - timedelta(minutes=9), ok=True)
    html = body()
    assert "Collection is behind" in html and "old failure" not in html


def test_an_open_pr_whose_issue_was_closed_by_hand_leaves_the_pipeline() -> None:
    item(1, [], state="closed")
    item(30, [], kind="agent_pr", state="open", ci_state="green", origin_repo=REPO, origin_number=1)
    assert "<tr data-stage" not in body()


def test_other_tabs_carry_the_waiting_count_without_the_now_tables() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    html = body("/metrics")
    assert re.search(r"<title>[^<]*\(1\)[^<]*</title>", html) and 'id="waiting"' not in html


def test_an_unchanged_stamp_gets_204_and_a_moved_stamp_gets_the_body_with_the_new_stamp() -> None:
    bump_stamp()
    stamp = current_stamp()
    same = Client().get(f"/now/body?stamp={stamp}", HTTP_HOST=HOST)
    assert same.status_code == 204 and same.content == b""
    bump_stamp()
    moved = Client().get(f"/now/body?stamp={stamp}", HTTP_HOST=HOST)
    assert moved.status_code == 200 and f'"stamp": {stamp + 1}' in moved.content.decode()
    assert f'"stamp": {stamp + 1}' in body("/")  # the full page carries the current stamp too
