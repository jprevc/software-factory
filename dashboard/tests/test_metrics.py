import json
import re
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from core.models import Collection, Run, WorkItem

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"


def get(query: str = "") -> str:
    response = Client().get("/metrics" + query, HTTP_HOST=HOST)
    assert response.status_code == 200
    return response.content.decode()


def seed() -> None:
    now = timezone.now()
    for i, (repo, kind, result) in enumerate(
        [("o/a", "triage", "ready"), ("o/a", "implement", "stuck"), ("o/b", "steward", "needs-info")]
    ):
        Run.objects.create(repo=repo, run_id=i, job=f"j{i}", kind=kind, status="completed", finished_at=now, result=result)
    WorkItem.objects.create(kind="agent_pr", repo="o/a", number=1, state="merged", closed_at=now)
    WorkItem.objects.create(kind="agent_pr", repo="o/a", number=2, state="open")


def charts(body: str) -> list[str]:
    return re.findall(r"<svg class=\"ch\".*?</svg>", body, re.S)


def test_the_headlines_say_the_counts() -> None:
    seed()
    body = get()
    assert "3 Runs · 1 stuck · 1 asked you" in body
    assert "1 merged · 0 closed unmerged · 1 open" in body


def test_every_chart_has_a_label_and_one_column_per_bin() -> None:
    seed()
    for query, bins in (("", 30), ("?window=7d", 7), ("?window=90d", 13)):
        body = get(query)
        found = charts(body)
        assert len(found) == 2
        for svg in found:
            assert 'role="img"' in svg and re.search(r'aria-label="[^"]+"', svg)
            assert svg.count('class="col"') == bins


def test_every_mark_carries_a_data_tip() -> None:
    seed()
    for svg in charts(get()):
        groups = re.findall(r'<g class="col"[^>]*>', svg)
        assert groups and all('data-tip="' in g for g in groups)
        for tip in re.findall(r'data-tip="([^"]*)"', svg):
            data = json.loads(tip.replace("&quot;", '"'))
            assert data["t"] and isinstance(data["r"], list)


def test_axis_labels_match_the_scale() -> None:
    seed()
    svg = charts(get("?window=7d"))[0]
    # Three Runs on one day: the top tick covers 3.
    labels = re.findall(r'<text class="ax" x="[\d.]+" y="[\d.]+" text-anchor="end">([^<]+)</text>', svg)
    assert labels[:4] == ["0", "1", "2", "3"]
    today = timezone.now()
    assert f"{today:%a %-d}" in svg


def test_the_table_twin_carries_the_numbers_of_the_bars() -> None:
    seed()
    body = get("?window=7d")
    first_table = re.findall(r"<details class=\"tbl\">.*?</details>", body, re.S)[0]
    today_row = re.findall(r"<tr><th scope=\"row\">[^<]*</th>(.*?)</tr>", first_table, re.S)[-1]
    cells = re.findall(r"<td>(\d+)</td>", today_row)
    assert cells == ["1", "1", "1", "0", "1", "1"]  # triage, implement, steward, audit; stuck; asked you
    tips = [json.loads(t.replace("&quot;", '"')) for t in re.findall(r'data-tip="([^"]*)"', charts(body)[0])]
    assert [r[0] for r in tips[-1]["r"]][:4] == cells[:4]


def test_filters_live_in_the_url() -> None:
    seed()
    body = get("?window=7d&repo=a")
    assert "1 merged" in body and "2 Runs" in body
    assert 'href="/metrics?window=7d"' in body  # the repo chip toggles off, and Clear filters
    assert "Clear filters" in body
    assert "Clear filters" not in get("?window=7d")
    assert 'href="/metrics?repo=a"' in get()  # the default window leaves the URL


def test_the_range_and_the_collection_age() -> None:
    Collection.objects.create(started_at=timezone.now() - timedelta(minutes=12), duration_s=60, repos=2)
    body = get()
    today = timezone.now()
    assert f"{today - timedelta(days=29):%-d %b} – {today:%-d %b} · by day" in body
    assert "collected 11 min ago" in body
    assert "· by week" in get("?window=90d")


def test_a_hit_with_no_data_still_draws_empty_charts() -> None:
    assert len(charts(get("?window=all"))) == 2
