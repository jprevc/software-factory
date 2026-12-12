import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from core.models import Deploy, Run, WorkItem
from core.pipeline import STAGES
from tests.test_now import HOST, NOW, REPO, apps_json, asked, body, item  # noqa: F401

pytestmark = pytest.mark.django_db


def svg(path: str = "/now/body") -> str:
    html = body(path)
    return html.split('<svg class="map"', 1)[1].split("</svg>", 1)[0]


def station(html: str, stage: str) -> str:
    return html.split(f'data-stage="{stage}">', 1)[1].split('<g class="station', 1)[0]


def run(work_item: WorkItem, kind: str = "implement", minutes: int = 4) -> None:
    Run.objects.create(repo=work_item.repo, run_id=work_item.number, job=f"{kind} ({work_item.number})", kind=kind, work_item=work_item,
                       status="in_progress", started_at=NOW - timedelta(minutes=minutes))


def test_one_station_per_stage() -> None:
    html = svg()
    assert re.findall(r'<g class="station[^"]*" data-stage="([^"]+)"', html) == list(STAGES)
    assert html.count('class="tick"') == 9 and 'class="ring"' not in html


def test_a_station_holding_items_shows_a_ring_and_a_count() -> None:
    item(1, ["ready-for-agent"])
    item(2, ["ready-for-agent"])
    part = station(svg(), "queued")
    assert 'class="ring"' in part and ">2</text>" in part


def test_a_waiting_item_makes_the_interchange_ring_and_a_bold_you_label() -> None:
    asked(item(1, ["needs-info"]), "needs-info", 3)
    part = station(svg(), "triage")
    assert 'class="station you held"' in svg()
    assert 'class="lbl b"' in part and "· you" in part and 'train kind-issue you' in part
    assert 'class="station you' not in svg().split('data-stage="queued"')[0].replace('class="station you held" data-stage="triage"', "")


def test_at_most_three_trains_then_a_chip_with_the_right_count() -> None:
    for n in range(1, 7):
        item(n, ["ready-for-agent"])
    part = station(svg(), "queued")
    assert part.count('class="train kind-') - part.count("<g class=\"train kind-issue\">") == 3
    assert part.count('<circle class="dot"') == 3
    assert "+3 more" in part
    assert part.count('class="kb"') == 3  # the list names the three that are not labelled


def test_the_chip_is_reachable_by_keyboard() -> None:
    for n in range(1, 6):
        item(n, ["ready-for-agent"])
    part = station(svg(), "queued")
    assert 'class="more" tabindex="0"' in part
    css = Path("core/static/core/shell.css").read_text()
    assert ".more:focus .list" in css


def test_no_chip_with_three_or_fewer() -> None:
    for n in range(1, 4):
        item(n, ["ready-for-agent"])
    assert "more" not in station(svg(), "queued").replace("2 more", "")
    assert 'class="more"' not in svg()


def test_trains_are_ordered_waiting_first_then_oldest() -> None:
    item(1, ["needs-triage"])
    item(2, ["needs-triage"])
    asked(item(3, ["needs-info"]), "needs-info", 1)
    asked(item(4, ["needs-info"]), "needs-info", 5)
    html = svg()
    assert sorted(re.findall(r'data-item="(\d)"', station(html, "triage"))[:2]) == ["3", "4"]


def test_the_halo_is_only_on_running_items() -> None:
    run(item(1, ["agent-working"]))
    item(2, ["ready-for-agent"])
    html = svg()
    assert html.count('class="halo"') == 1
    assert 'class="halo"' in station(html, "implementing")


def test_a_running_label_shows_the_job_age_and_the_title_tooltip() -> None:
    run(item(1, ["agent-working"]), minutes=7)
    part = station(svg(), "implementing")
    assert "7 min" in part and "<title>title 1 · implement run · 7 min</title>" in part
    assert 'href="https://gh/1"' in part


def test_incidents_before_implementing_sit_on_the_branch() -> None:
    item(7, [], kind="incident", repo="o/board", state="open")
    html = svg()
    branch = html.split('class="station', 1)[0]
    assert ">#7</a>" in branch
    assert 'data-item="7"' not in html.split('class="station', 1)[1]
    assert "1 running" not in body("/now/body")


def test_a_running_incident_sits_at_implementing() -> None:
    run(item(7, [], kind="incident", repo="o/board", state="open"))
    html = svg()
    assert 'data-item="7"' not in html.split('class="station', 1)[0]
    assert 'data-item="7"' in station(html, "implementing")


def test_the_branch_labels_two_then_a_chip() -> None:
    for n in range(1, 6):
        item(n, [], kind="retro", repo="o/board", state="open")
    branch = svg().split('class="station', 1)[0]
    assert branch.count('<circle class="dot"') == 2
    assert "+3 more" in branch


def test_arrivals_show_as_dots_and_the_footer_counts_them() -> None:
    run(item(1, ["agent-working"]))
    for n in range(10, 13):
        item(n + 100, [], kind="agent_pr", state="merged", origin_repo="o/other", origin_number=n, repo="o/other", closed_at=NOW - timedelta(minutes=n))
        item(n, [], repo="o/other", state="closed")
    html = svg()
    assert station(html, "merged").count('class="arrival"') == 3
    assert "1 running · 3 arrived today" in body("/now/body")


def test_deployed_arrivals_overflow_to_a_plus_n() -> None:
    merged = timezone.now() - timedelta(minutes=30)
    Deploy.objects.create(at=timezone.now() - timedelta(minutes=5), app="app", sha="abc", result="deployed")
    for n in range(20, 33):
        item(n, [], state="closed")
        item(n + 100, [], kind="agent_pr", state="merged", origin_repo=REPO, origin_number=n, closed_at=merged)
    part = station(svg(), "deployed")
    assert part.count('class="arrival"') == 11 and ">+2<" in part
