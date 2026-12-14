import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest
from django.test import Client
from django.utils import timezone

from core.models import WorkItem

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
REPO = "o/app"
NOW = timezone.now()
PR_URL = "https://github.com/o/app/pull/30?x=1&y=2"


@pytest.fixture(autouse=True)
def apps_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "apps.json"
    path.write_text(json.dumps({"board": "o/board", "apps": [{"name": "app", "repo": REPO, "deploy": "x"}]}))
    monkeypatch.setenv("FACTORY_APPS_JSON", str(path))


def get(path: str, cookie: bool) -> str:
    client = Client()
    if cookie:
        client.cookies["worktrees"] = "1"
    response = client.get(path, HTTP_HOST=HOST)
    assert response.status_code == 200
    return response.content.decode()


def seed() -> None:
    kw = dict(repo=REPO, created_at=NOW - timedelta(hours=5))
    WorkItem.objects.create(kind="issue", number=3, title="t3", url="https://gh/3", labels=["agent-working"], **kw)
    WorkItem.objects.create(kind="agent_pr", number=30, title="open", url=PR_URL, state="open", ci_state="green", origin_repo=REPO, origin_number=3, **kw)
    WorkItem.objects.create(kind="issue", number=4, title="t4", url="https://gh/4", labels=["agent-working"], **kw)
    WorkItem.objects.create(kind="agent_pr", number=31, title="merged", url="https://gh/31", state="merged", closed_at=NOW - timedelta(hours=1),
                            origin_repo=REPO, origin_number=4, **kw)


@pytest.mark.parametrize("path", ["/", "/now/body", "/activity", "/activity?part=list"])
def test_without_the_cookie_nothing_renders(path: str) -> None:
    seed()
    html = get(path, cookie=False)
    assert "wt:" not in html and 'class="wtc"' not in html and "<th></th>" not in html


def test_now_cards_carry_a_link_only_for_open_agent_prs() -> None:
    seed()
    html = get("/", cookie=True)
    kanban = html.split('aria-label="Kanban"', 1)[1].split("</section>", 1)[0]
    links = [unquote(h) for h in kanban.split('href="wt:')[1:]]
    assert len(links) == 1 and links[0].startswith(PR_URL)
    assert kanban.count("<article") > 1 and kanban.count('class="wtc"') == 1


def test_activity_threads_link_open_agent_prs_only() -> None:
    seed()
    html = get("/activity", cookie=True)
    assert [unquote(h.split('"', 1)[0]) for h in html.split('href="wt:')[1:]] == [PR_URL]


def test_the_config_switch_sets_and_clears_the_cookie() -> None:
    client = Client()
    on = client.post("/worktrees", {"on": "1", "next": "/activity?window=7d"}, HTTP_HOST=HOST)
    assert on.status_code == 302 and on["Location"] == "/activity?window=7d"
    assert on.cookies["worktrees"].value == "1" and on.cookies["worktrees"]["max-age"] > 86400 * 300
    off = client.post("/worktrees", {"next": "//evil.example"}, HTTP_HOST=HOST)
    assert off["Location"] == "/" and off.cookies["worktrees"]["max-age"] == 0
    off_page, on_page = get("/config", cookie=False), get("/config", cookie=True)
    assert 'name="on" value="1"><button type="submit">Off</button>' in off_page
    assert '<button type="submit">On</button>' in on_page and 'name="on"' not in on_page.split('action="/worktrees"', 1)[1]
    assert 'action="/worktrees"' not in get("/", cookie=True)
