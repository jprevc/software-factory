import json
import re
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.test import Client
from django.utils import timezone

from core.collect import bump_stamp, current_stamp
from core.models import (
    Collection,
    Deploy,
    Event,
    HostState,
    Report,
    Run,
    UsageReading,
    WorkItem,
)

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
                                   **{"created_at": NOW - timedelta(days=1), **fields})


def asked(work_item: WorkItem, label: str, hours: int) -> None:
    Event.objects.create(work_item=work_item, source_id=f"{work_item.number}-{label}", kind="labeled", detail=label, at=NOW - timedelta(hours=hours))


def body(path: str = "/") -> str:
    response = Client().get(path, HTTP_HOST=HOST)
    assert response.status_code == 200
    return response.content.decode()


def kanban(html: str) -> str:
    return html.split('aria-label="Kanban"', 1)[1].split("</section>", 1)[0]


def cards(html: str) -> list[str]:
    return re.findall(r"<article .*?</article>", kanban(html), re.S)


def test_every_card_has_a_kind_badge_and_the_agent_prs_badge_and_number() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    asked(item(2, ["needs-info"], kind="incident", repo="o/board"), "needs-info", 2)
    pr = item(30, [], kind="agent_pr", state="open", ci_state="green", origin_repo=REPO, origin_number=3)
    item(3, ["agent-working"])
    found = cards(body())
    assert len(found) == 3
    assert all('class="kind kind-' in c for c in found)
    with_pr = next(c for c in found if "app#3" in c)
    assert "kind-pr" in with_pr and f'href="{pr.url}">#30<' in with_pr and "CI passed" in with_pr


def test_an_other_pr_is_a_card_with_the_pr_badge_and_its_own_ref_once() -> None:
    pr = item(48, [], kind="other_pr", state="open", ci_state="green", branch="host-autodeploy")
    (card,) = cards(body())
    assert card.count("kind-pr") == 1 and card.count(f'href="{pr.url}"') == 1
    assert "title 48" in card and "waiting for your review" in card and "CI passed" in card


def test_the_four_columns_name_the_stages_they_fold_in() -> None:
    html = body()
    heads = re.findall(r'<h2 class="chd">([^<]+)<span class="sub">([^<]+)<', html)
    assert heads == [("Not started", "pitched · triage · queued"), ("Building", "implementing"),
                     ("On the PR", "PR open · CI · review · steward"), ("Shipped", "merged · deployed")]


def test_cards_land_in_the_column_of_their_stage() -> None:
    item(1, ["needs-triage"])
    item(2, ["agent-working"])
    pr_origin = item(3, ["agent-working"])
    item(30, [], kind="agent_pr", state="open", ci_state="pending", origin_repo=REPO, origin_number=pr_origin.number)
    item(4, ["ready-for-agent"])
    cells = kanban(body()).split('<div class="cell"')[1:]
    assert [re.findall(r"<article [^>]*aria-label=\"app#(\d)", c) for c in cells] == [["4", "1"], ["2"], ["3"], []]
    assert re.findall(r'data-col="([^"]*)" data-count="(\d+)"', kanban(body())) == [
        ("Not started", "2"), ("Building", "1"), ("On the PR", "1"), ("Shipped", "0")]


def test_rows_are_per_app_in_apps_json_order_then_the_board_and_empty_apps_get_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "apps2.json"
    path.write_text(json.dumps({"board": "o/board", "apps": [{"name": "app", "repo": REPO, "deploy": "x"}, {"name": "quiet", "repo": "o/quiet"},
                                                              {"name": "zed", "repo": "o/zed", "repos": ["o/zed-api"]}]}))
    monkeypatch.setenv("FACTORY_APPS_JSON", str(path))
    item(1, ["needs-triage"], repo="o/board", kind="incident")
    item(2, ["needs-triage"], repo="o/zed-api")
    item(3, ["needs-triage"])
    assert re.findall(r'<h3 class="rh">([^<]+)', body()) == ["app", "zed", "Board"]


def test_within_a_cell_needs_you_first_then_the_later_stage_then_the_oldest() -> None:
    item(1, ["needs-triage"])
    item(2, ["ready-for-agent"])
    item(3, ["ready-for-agent"])
    for number, label, minutes in ((3, "ready-for-agent", 20), (2, "ready-for-agent", 10), (1, "needs-triage", 5)):
        Event.objects.create(work_item=WorkItem.objects.get(number=number), source_id=f"{number}-m", kind="labeled", detail=label,
                             at=NOW - timedelta(minutes=minutes))
    item(4, ["needs-triage", "needs-info"])
    asked(WorkItem.objects.get(number=4), "needs-info", 1)
    asked(WorkItem.objects.get(number=4), "needs-triage", 1)
    first = cards(body())
    # 4 needs you; then the queued (later stage) ones, oldest first; then triage.
    assert [re.search(r"app#(\d)", c).group(1) for c in first] == ["4", "3", "2", "1"]  # type: ignore[union-attr]


def test_a_card_that_needs_you_keeps_its_column_and_carries_the_tab_and_the_row_counts() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    asked(item(2, ["needs-info"]), "needs-info", 2)
    item(3, ["agent-working"])
    html = body()
    found = [c for c in cards(html) if "class=\"card you\"" in c]
    assert len(found) == 2 and all("<b>You</b> · Needs your answer" in c for c in found)
    assert "2 need you" in html
    assert re.search(r"<title>[^<]*\(2\)[^<]*</title>", html)
    assert "waiting on you<span class=\"ago\"> · " in found[0]


def test_one_card_needing_you_reads_singular() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    assert "1 needs you" in body()


def test_a_running_card_shows_the_job_behind_the_spinning_arc() -> None:
    o = item(1, ["ready-for-agent"])
    Run.objects.create(repo=REPO, run_id=1, job="implement (1)", kind="implement", work_item=o, status="in_progress", started_at=NOW - timedelta(minutes=4))
    html = body()
    assert 'class="spin"' in html and "implement run · 4 min" in html
    assert "pulse" not in html and "halo" not in html


def test_a_queued_card_names_what_it_waits_on_without_the_arc() -> None:
    item(1, ["ready-for-agent"])
    html = cards(body())[0]
    assert "waiting for the factory<span class=\"ago\"> · " in html and "spin" not in html
    assert re.search(r'<span class="age">\d+ \w+</span>', html)  # the phone row shows the age on line 1


def test_ci_states_each_have_an_icon_and_a_word() -> None:
    for number, state in ((1, "green"), (2, "red"), (3, "pending")):
        item(number, ["agent-working"])
        item(30 + number, [], kind="agent_pr", state="open", ci_state=state, origin_repo=REPO, origin_number=number)
    html = kanban(body())
    assert "CI passed" in html and "CI failed" in html and "CI running" in html
    assert html.count('class="i"') >= 3


def test_the_empty_state_keeps_the_column_headings() -> None:
    html = body()
    assert html.count('class="chd"') == 4 and "Nothing in flight." in html and "<article" not in html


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
    assert html.startswith(">Status</h2>") and "Line status" not in body()
    found = re.findall(r'class="line line-(\w+)">.*?class="name">([^<]+).*?class="state">([^<]+)<', html, re.S)
    rows = {name.strip(): f"{level}:{state}" for level, name, state in found}
    assert rows == {"factory-relay": "good:Healthy", "factory-autodeploy": "down:Down", "app": "part:Impaired",
                    "Push": "down:Down", "Incidents": "down:1 open", "Report": "good:Healthy"}


def test_recovery_drill_line_names_each_failing_check() -> None:
    def line() -> str:
        html = body().split('id="h-lines"', 1)[1]
        row = re.search(r'class="line line-(\w+)">(?:(?!class="line ).)*?class="name">Recovery drill <span class="m">([^<]+)</span>', html, re.S)
        assert row
        return f"{row[1]}:{row[2]}"

    assert "Recovery drill" not in body()
    row = HostState.objects.create(key="drill", value={"ok": True, "at": "2026-12-20T05:00:00+00:00", "checks": [{"name": "replay: x", "ok": True}]}, updated_at=NOW)
    assert line() == "good:all 1 checks PASS, 2026-12-20"
    row.value = {"ok": False, "checks": [{"name": "replay: x", "ok": True}, {"name": "restore: y", "ok": False}]}
    row.save()
    assert line() == "down:FAIL: restore"


@pytest.mark.parametrize("active,state,note", [
    ("active", "Healthy", "receiver up"), ("inactive", "Down", "Cards update every 60 s"),
    ("failed", "Down", "Cards update every 60 s"), ("unknown (OSError)", "Down", "Cards update every 60 s")])
def test_push_row_follows_the_ping_unit(active: str, state: str, note: str) -> None:
    HostState.objects.create(key="push", value={"active": active}, updated_at=NOW)
    html = body().split('id="h-lines"', 1)[1]
    row = re.search(r'class="name">Push <span class="m">([^<]+)</span></span><span class="state">([^<]+)<', html, re.S)
    assert row and (row[2], row[1]) == (state, note)


def test_the_body_partial_is_the_polled_fragment() -> None:
    html = body("/now/body")
    assert "<html" not in html
    assert 'hx-get="/now/body"' in html and "every 1s" in html and "visibilityState" in html


def test_the_staleness_line_ignores_errors_older_than_the_last_success() -> None:
    Collection.objects.create(started_at=NOW - timedelta(days=3), ok=False, errors=1, error="old failure")
    Collection.objects.create(started_at=NOW - timedelta(minutes=9), ok=True)
    html = body()
    assert "Collection is behind" in html and "old failure" not in html


def test_an_open_pr_whose_issue_was_closed_by_hand_stays_on_the_kanban() -> None:
    item(1, [], state="closed")
    item(30, [], kind="agent_pr", state="open", ci_state="green", origin_repo=REPO, origin_number=1)
    assert "<article" in body()


def test_an_origin_closed_today_is_named_under_left_today() -> None:
    item(1, [], state="closed", closed_at=timezone.now())
    html = body()
    assert "Left today" in html and "<article" not in html


def test_other_tabs_carry_the_waiting_count_without_the_kanban() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    html = body("/metrics")
    assert re.search(r"<title>[^<]*\(1\)[^<]*</title>", html) and "Kanban" not in html


def test_an_unchanged_stamp_gets_204_and_a_moved_stamp_gets_the_body_with_the_new_stamp() -> None:
    bump_stamp()
    stamp = current_stamp()
    same = Client().get(f"/now/body?stamp={stamp}", HTTP_HOST=HOST)
    assert same.status_code == 204 and same.content == b""
    bump_stamp()
    moved = Client().get(f"/now/body?stamp={stamp}", HTTP_HOST=HOST)
    assert moved.status_code == 200 and f'"stamp": {stamp + 1}' in moved.content.decode()
    assert f'"stamp": {stamp + 1}' in body("/")  # the full page carries the current stamp too


def test_a_ghost_sits_below_the_live_cards_and_is_not_a_card_or_a_need() -> None:
    o = item(3, ["agent-working"])
    item(30, [], kind="agent_pr", state="open", ci_state="green", origin_repo=REPO, origin_number=o.number,
         created_at=timezone.now() - timedelta(minutes=4))
    item(4, ["agent-working"])
    html = body()
    assert re.search(r'class="ghost">.*app#3 moved on to On the PR · 4 min ago', html, re.S)
    assert len(cards(html)) == 2 and "need" not in kanban(html)


def test_a_long_cell_shows_six_cards_and_a_button_for_the_rest() -> None:
    for n in range(1, 10):
        item(n + 100, [], kind="agent_pr", state="merged", closed_at=NOW - timedelta(hours=n), origin_repo=REPO, origin_number=n)
        item(n, ["x"], state="closed")
    cell = kanban(body()).split('<div class="cell"')[4]
    assert cell.count("<article") == 9 and cell.count(" hidden data-folded") == 3
    assert 'aria-expanded="false" aria-controls="cell-0-3" data-fold="app|Shipped">Show 3 more</button>' in cell
    assert 'id="cell-0-3"' in kanban(body())


def test_a_cell_of_six_has_no_button() -> None:
    for n in range(1, 7):
        item(n, ["needs-triage"])
    html = kanban(body())
    assert "data-fold=" not in html and "data-folded" not in html


def test_a_card_says_what_blocks_it_and_what_it_blocks() -> None:
    item(1, ["ready-for-agent"], blocked_by=2)
    item(2, ["ready-for-agent"], blocking=1)
    item(3, ["ready-for-agent"], blocked_by=2, blocking=1)
    item(4, ["ready-for-agent"])
    by_ref = {n: next(c for c in cards(body()) if f"#{n}" in c) for n in (1, 2, 3, 4)}

    def line(card: str) -> str:
        found = re.search(r'<p class="deps">(.*?)</p>', card, re.S)
        assert found
        return re.sub(r"<[^>]+>", "", found.group(1))

    assert line(by_ref[1]) == "Blocked by 2"
    assert line(by_ref[2]) == "Blocks 1"
    assert line(by_ref[3]) == "Blocked by 2 · Blocks 1"
    assert 'class="deps"' not in by_ref[4]
    assert "blocked by 2, blocks 1" in by_ref[3]
    assert "blocked by" not in by_ref[4] and "blocks" not in by_ref[4]


def needs_list(html: str) -> str:
    return html.split('aria-label="Needs you"', 1)[1].split("</section>", 1)[0]


def test_needs_you_lists_every_waiting_card_oldest_first_and_links_pr_or_issue() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 2)
    asked(item(2, ["needs-info"]), "needs-info", 9)
    item(3, ["agent-working"])
    item(4, ["needs-info"], kind="issue")
    asked(WorkItem.objects.get(number=4), "needs-info", 5)
    item(30, [], kind="agent_pr", state="open", ci_state="green", origin_repo=REPO, origin_number=4)
    entries = re.findall(r'<article class="nd[^"]*"[^>]*>.*?</article>', needs_list(body()), re.S)
    assert "Needs you · 3" in needs_list(body())
    assert [re.findall(r"title (\d+)", e)[0] for e in entries] == ["2", "30", "1"]
    assert 'class="go" href="https://gh/2">Open issue #2' in entries[0]
    assert 'class="go" href="https://gh/30">Open PR #30' in entries[1] and "CI passed" in entries[1]


def test_needs_you_says_so_when_nothing_waits() -> None:
    item(3, ["agent-working"])
    assert "Nothing needs you." in needs_list(body())


def reading(taken_ago: timedelta, **windows: tuple[float, timedelta]) -> None:
    """Store a Usage reading; each window is (utilization, resets in)."""
    UsageReading.objects.create(taken_at=NOW - taken_ago,
                                windows={k: {"utilization": u, "resets_at": (NOW + d).isoformat()} for k, (u, d) in windows.items()})


def band() -> str:
    """Render the usage panel at the same instant used to calculate the reading and reset times."""
    with patch.object(timezone, "now", return_value=NOW):
        html = Client().get("/now/body?stamp=-1", HTTP_HOST=HOST).content.decode()
    return html[html.index('class="usage'):html.index('<ul><li')]


def test_the_usage_block_without_a_reading_has_empty_gauges_and_says_so() -> None:
    html = band()
    assert "no Run has sent a reading yet" in html
    assert html.count("u-g") >= 2 and "Five-hour" in html and "Weekly" in html and "–" in html
    assert "STALE" not in html and "role=\"meter\"" not in html


def test_a_fresh_reading_shows_each_window_and_goes_red_only_from_80_percent() -> None:
    reading(timedelta(minutes=30), five_hour=(0.62, timedelta(hours=2)), seven_day=(0.8, timedelta(days=3)))
    html = band()
    assert "read 30 min ago, when a Run finished" in html and "STALE" not in html
    assert "62 %" in html and "80 %" in html and "in 2 h" in html and "in 3 d 0 h" in html
    assert html.count("u-g u-hot") == 1 and html.index("u-hot") > html.index("62 %")


def test_a_window_that_reset_since_the_reading_says_reset_and_marks_the_reading_stale() -> None:
    reading(timedelta(hours=1), five_hour=(0.9, -timedelta(minutes=5)), seven_day=(0.3, timedelta(days=2)))
    html = band()
    assert "reset since the reading; wait for the next Run" in html and "STALE" in html
    assert "u-g u-reset" in html and "90 %" not in html and "u-hot" not in html.replace(".u-hot", "")


def test_a_reading_over_six_hours_old_is_stale_even_when_no_window_has_reset() -> None:
    reading(timedelta(hours=6, minutes=1), five_hour=(0.5, timedelta(hours=1)))
    assert "STALE" in band()
    Run.objects.all().delete()
    reading(timedelta(hours=5, minutes=59), five_hour=(0.5, timedelta(hours=1)))
    assert "STALE" not in band()


def test_an_extra_window_key_gets_a_humanised_label() -> None:
    reading(timedelta(minutes=5), five_hour=(0.1, timedelta(hours=1)), seven_day_opus=(0.27, timedelta(days=3)))
    assert "Seven day opus" in band()
