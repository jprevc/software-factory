import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone

from core.models import Collection, Deploy, Run, WorkItem
from core.numbers import make_window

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
    # 90 days fall in 13 or 14 Monday-aligned weeks, depending on today's weekday.
    weeks = len(make_window("90d", timezone.now().date(), None).bins)
    for query, bins in (("", 30), ("?window=7d", 7), ("?window=90d", weeks)):
        body = get(query)
        found = charts(body)
        assert len(found) == 6
        # Runs, outcomes, lead time (dots, none here), cost, Rounds (six buckets) and Deploys.
        for svg, columns in zip(found, (bins, bins, 0, bins, 6, bins), strict=True):
            assert 'role="img"' in svg and re.search(r'aria-label="[^"]+"', svg)
            assert svg.count('class="col"') == columns


def test_every_mark_carries_a_data_tip() -> None:
    seed()
    for svg in charts(get()):
        groups = re.findall(r'<g class="col[ "][^>]*>', svg)
        assert groups or "Lead time per Agent PR" in svg  # the lead time chart has no dots until something deploys
        assert all('data-tip="' in g for g in groups)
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
    assert len(charts(get("?window=all"))) == 6


def test_lead_time_rounds_cost_and_deploy_headlines(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    apps = tmp_path / "apps.json"
    apps.write_text(json.dumps({"apps": [{"name": "web", "repo": "o/web", "deploy": "x"}]}))
    monkeypatch.setenv("FACTORY_APPS_JSON", str(apps))
    now = timezone.now()
    WorkItem.objects.create(kind="agent_pr", repo="o/web", number=1, state="merged", created_at=now - timedelta(hours=3), closed_at=now - timedelta(hours=2))
    WorkItem.objects.create(kind="agent_pr", repo="o/plain", number=2, state="merged", created_at=now - timedelta(hours=1), closed_at=now - timedelta(minutes=30))
    Deploy.objects.create(at=now - timedelta(hours=1), app="web", sha="a", result="deployed")
    Deploy.objects.create(at=now, app="web", sha="b", result="failed")
    WorkItem.objects.create(kind="incident", repo="o/board", number=1, created_at=now)
    Run.objects.create(repo="o/web", run_id=1, job="j", kind="implement", status="completed", finished_at=now, cost_usd=1.0)
    body = get()
    assert "median 1 h 15 · 90% within 2 h 00 · 2 Agent PRs" in body
    assert "$1.00 estimated · $0.50 per merged Agent PR" in body
    assert "0.0 Rounds per Agent PR · 0 past the limit of 2" in body
    assert "1 deployed · 1 failed or skipped · 1 Incident" in body
    assert "steward stops after 2 (ADR 0011)" in body
    assert len(charts(body)) == 6


def test_the_lead_time_table_has_a_row_per_dot_and_says_where_each_ends(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FACTORY_APPS_JSON", str(tmp_path / "none.json"))  # no autodeploy: every repo ends at merged
    now = timezone.now()
    for n in (1, 2):
        WorkItem.objects.create(kind="agent_pr", repo="o/a", number=n, state="merged", created_at=now - timedelta(hours=2), closed_at=now)
    svg = next(c for c in charts(get()) if "Lead time" in c or "lead time" in c)
    assert svg.count('class="col dot"') == 2
    section = re.search(r'<section class="panel">\s*<h2>Lead time.*?</section>', get(), re.S)
    assert section
    rows = re.findall(r"<tbody>(.*?)</tbody>", section.group(0), re.S)[0].split("</tr>")[:-1]
    assert len(rows) == 2 and all("<td>merged</td>" in r and "<td>2 h 00</td>" in r for r in rows)
    assert "Ends at" in section.group(0)
