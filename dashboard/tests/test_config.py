from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.test import Client

from core import config
from core.collect import current_stamp
from core.linestatus import stale_error
from core.models import Collection, DisplaySettings, Report, WorkItem
from core.numbers import make_window
from core.pipeline import kanban, pipeline
from tests.test_activity import issue, page, refs
from tests.test_pipeline import (
    CFG,
    NOW,
    ghosts_of,
    into_building,
    plain_cells,
    plain_merge,
)

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
ORIGIN = f"http://{HOST}"
DEFAULTS = {s.name: s.default for s in config.SETTINGS}


def save(**over: object) -> Any:
    return Client().post("/config", DEFAULTS | over, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN)


def test_with_nothing_saved_the_defaults_apply() -> None:
    assert DEFAULTS == {
        "fold_after": 6, "shipped_hours": 24, "not_started_minutes": 30, "ghost_minutes": 5, "stale_minutes": 5,
        "claude_fresh_minutes": 15, "codex_fresh_minutes": 15, "capacity_gap_after": 3,
        "dispatch_reserve_pct": 15, "attempt_cost_pct": 5, "aging_hours": 6, "execution_slots": 1,
        "min_cpu_free_pct": 20, "min_memory_free_pct": 20, "min_disk_free_pct": 15,
        "rollout_clean_runs": 3, "activity_page": 15, "activity_window": "7d", "activity_refresh": 60, "metrics_window": "30d", "ledger_weeks": 8}
    assert not DisplaySettings.objects.exists() and config.current().fold_after == 6


def test_the_tab_is_in_the_nav_and_shows_every_setting_with_its_default() -> None:
    response = Client().get("/config", HTTP_HOST=HOST)
    html = response.content.decode()
    assert response.status_code == 200 and 'href="/config" aria-current="page">Config' in html
    for s in config.SETTINGS:
        assert s.label.replace("“", "&quot;")[:20] in html or s.label[:20] in html
        assert f"Default {s.default_text}" in html
    assert html.count('name="') >= len(config.SETTINGS) + 1


def test_saving_stores_the_values_and_shows_them() -> None:
    assert save(fold_after=3).status_code == 200
    assert config.current().fold_after == 3
    assert 'value="3"' in Client().get("/config", HTTP_HOST=HOST).content.decode()


def test_the_fold_cap_changes_the_kanban_but_waiting_cards_never_fold() -> None:
    for n in range(1, 6):
        plain_merge(n, n)
    save(fold_after=3)
    (k,) = [k for k in kanban(pipeline(CFG, NOW), CFG, NOW) if k.app == "plain"]
    assert k.shown == [3, 3, 3, 3] and len(k.cells[3]) == 5
    for n in range(20, 25):
        WorkItem.objects.create(kind="issue", repo="o/plain", number=n, title="q", url="https://x/q", labels=["ready-for-agent"],
                                created_at=NOW - timedelta(hours=5), updated_at=NOW - timedelta(hours=5))
    (k,) = [k for k in kanban(pipeline(CFG, NOW), CFG, NOW) if k.app == "plain"]
    assert k.shown[0] == 5


def test_shipped_hours_decides_how_long_a_card_stays() -> None:
    plain_merge(1, 10)
    assert len(plain_cells()[3]) == 1
    save(shipped_hours=5)
    assert pipeline(CFG, NOW) == []


def test_not_started_minutes_decides_when_a_queued_item_waits() -> None:
    WorkItem.objects.create(kind="issue", repo="o/plain", number=1, title="q", url="https://x/q", labels=["ready-for-agent"],
                            created_at=NOW - timedelta(minutes=40), updated_at=NOW - timedelta(minutes=40))
    assert [r.waiting for r in pipeline(CFG, NOW)] == ["Not started"]
    save(not_started_minutes=60)
    assert [r.waiting for r in pipeline(CFG, NOW)] == [""]


def test_ghost_minutes_decides_how_long_the_ghost_stays_and_zero_turns_it_off() -> None:
    into_building(4)
    assert ghosts_of(0) == ["t1"]
    save(ghost_minutes=2)
    assert ghosts_of(0) == []
    save(ghost_minutes=10)
    assert ghosts_of(0) == ["t1"]
    save(ghost_minutes=0)
    assert ghosts_of(0) == []


def test_stale_minutes_decides_when_collection_is_behind() -> None:
    Collection.objects.create(started_at=NOW - timedelta(minutes=9), ok=True)
    assert stale_error(NOW) is not None
    save(stale_minutes=15)
    assert stale_error(NOW) is None


def test_activity_page_sets_the_rows_and_the_show_more_count() -> None:
    for n in range(1, 13):
        issue(n, NOW - timedelta(minutes=n))
    save(activity_page=5)
    first = page()
    assert len(refs(first)) == 5 and "Show 5 more Work items" in first
    assert len(refs(page("?part=more&offset=5"))) == 5


def test_activity_default_window_and_refresh() -> None:
    issue(1, NOW - timedelta(days=3))
    assert "Work item" in page() and "No Work item has an Event" not in page()
    save(activity_window="1d", activity_refresh=20)
    html = page()
    assert "No Work item has an Event" in html and "every 20s" in html
    assert "window=" not in page("?part=list").split("hx-get=")[1].split(" ")[0]


def test_metrics_default_window() -> None:
    today = NOW.date()
    assert make_window("", today, None).key == "30d"
    save(metrics_window="7d")
    assert make_window("", today, None).key == "7d" and make_window("90d", today, None).key == "90d"


def test_ledger_weeks_decides_where_older_weeks_start() -> None:
    for i in range(4):
        Report.objects.create(week=f"2026-10-{i + 1:02d}", filed_at=datetime(2026, 10, 8, tzinfo=UTC), factory={}, sessions={},
                              audit={"summary": f"summary {i}"})
    html = Client().get("/report", HTTP_HOST=HOST).content.decode()
    assert "Show older weeks" not in html
    save(ledger_weeks=2)
    assert "Show older weeks" in Client().get("/report", HTTP_HOST=HOST).content.decode()


@pytest.mark.parametrize(("name", "value"), [
    ("fold_after", 0), ("fold_after", 51), ("shipped_hours", 169), ("not_started_minutes", 4), ("ghost_minutes", 61),
    ("stale_minutes", 1), ("activity_page", 4), ("activity_refresh", 601), ("ledger_weeks", 53), ("fold_after", "many"),
    ("activity_window", "9d"), ("metrics_window", "1d")])
def test_invalid_values_are_refused_next_to_the_field_and_nothing_is_saved(name: str, value: object) -> None:
    response = save(**{name: value})
    assert response.status_code == 422 and 'class="cfg-err"' in response.content.decode()
    assert not DisplaySettings.objects.exists()


def test_reset_restores_every_default() -> None:
    save(fold_after=3, ledger_weeks=2, activity_window="1d")
    response = Client().post("/config", {"reset": "1"}, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN)
    assert response.status_code == 200
    assert {s.name: getattr(config.current(), s.name) for s in config.SETTINGS} == DEFAULTS


def test_saving_moves_the_change_stamp_so_now_body_answers_200() -> None:
    client = Client()
    stamp = current_stamp()
    assert client.get("/now/body", {"stamp": stamp}, HTTP_HOST=HOST).status_code == 204
    save(fold_after=4)
    assert client.get("/now/body", {"stamp": stamp}, HTTP_HOST=HOST).status_code == 200
    stamp = current_stamp()
    client.post("/config", {"reset": "1"}, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN)
    assert current_stamp() > stamp


def test_a_failed_save_leaves_the_stamp_alone() -> None:
    stamp = current_stamp()
    save(fold_after=0)
    assert current_stamp() == stamp


@pytest.mark.parametrize("headers", [
    {}, {"HTTP_ORIGIN": "http://evil.example"}, {"HTTP_ORIGIN": "null"}, {"HTTP_ORIGIN": "http://bosgame:8600.evil.example"},
    {"HTTP_REFERER": "http://evil.example/config"}])
def test_a_post_without_a_same_origin_header_gets_403_and_changes_nothing(headers: Any) -> None:
    for body in ({**DEFAULTS, "fold_after": 3}, {"reset": "1"}):
        assert Client().post("/config", body, HTTP_HOST=HOST, **headers).status_code == 403
    assert not DisplaySettings.objects.exists()


def test_the_referer_stands_in_when_there_is_no_origin() -> None:
    response = Client().post("/config", DEFAULTS | {"fold_after": 3}, HTTP_HOST=HOST, HTTP_REFERER=f"{ORIGIN}/config")
    assert response.status_code == 200 and config.current().fold_after == 3


def test_get_only_shows_the_form() -> None:
    assert Client().get("/config?fold_after=3", HTTP_HOST=HOST).status_code == 200
    assert not DisplaySettings.objects.exists()
