import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from core.activity import RUN_COLOUR, Thread, build_threads
from core.models import Deploy, Event, Run, WorkItem

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
REPO = "o/web"
BOARD = "o/board"
APPS = {REPO: "web"}
NOON = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def noon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pins the clock to midday, so Work items placed hours back stay on today's date whenever CI runs."""
    monkeypatch.setattr(timezone, "now", lambda: NOON)


def at(**ago: float) -> datetime:
    return timezone.now() - timedelta(**ago)


def issue(number: int, when: datetime, *, repo: str = REPO, kind: str = "issue", **fields: Any) -> WorkItem:
    return WorkItem.objects.create(kind=kind, repo=repo, number=number, title=f"Issue {number}", url=f"https://x/{repo}/{number}",
                                   created_at=when, **fields)


def agent_pr(number: int, origin: int, opened: datetime, *, repo: str = REPO, state: str = "open", closed: datetime | None = None,
             origin_repo: str | None = None) -> WorkItem:
    return WorkItem.objects.create(kind="agent_pr", repo=repo, number=number, title=f"PR {number}", url=f"https://x/{repo}/pull/{number}",
                                   state=state, created_at=opened, closed_at=closed, branch=f"agent/{origin}",
                                   origin_repo=origin_repo or repo, origin_number=origin)


def run(item: WorkItem, kind: str, started: datetime, *, job: str = "", result: str = "pr", cost: float = 0.5) -> Run:
    return Run.objects.create(repo=item.repo, run_id=Run.objects.count() + 1, job=job or f"{kind} {Run.objects.count()}", kind=kind, work_item=item,
                              status="completed", conclusion="success", started_at=started, finished_at=started + timedelta(minutes=4),
                              result=result, duration_s=240, turns=12, cost_usd=cost)


def threads() -> list[Thread]:
    return build_threads(timezone.now(), APPS)


def journey(origin: int = 1) -> tuple[WorkItem, WorkItem]:
    """An issue triaged and implemented, its PR opened, stewarded twice and merged."""
    item = issue(origin, at(hours=10))
    run(item, "triage", at(hours=9), result="fix")
    run(item, "implement", at(hours=8))
    pr = agent_pr(100 + origin, origin, at(hours=7), state="merged", closed=at(hours=3))
    run(pr, "steward", at(hours=6), job="s1", result="pushed")
    run(pr, "steward", at(hours=5), job="s2", result="pushed")
    return item, pr


def labels(thread: Thread) -> list[str]:
    return [s.label for s in thread.stops]


def test_a_thread_joins_an_origin_and_its_agent_pr() -> None:
    item, pr = journey()
    (thread,) = threads()
    assert (thread.ref, thread.pr, thread.kind) == ("web#1", pr, "issue")
    assert labels(thread) == ["Filed", "Triage", "Implement", "PR opened", "Rounds ×2", "Merged"]
    assert item.pk != pr.pk


def test_a_board_incident_joins_its_pr_in_another_repo() -> None:
    incident = issue(7, at(hours=5), repo=BOARD, kind="incident")
    agent_pr(30, 7, at(hours=4), origin_repo=BOARD)
    (thread,) = threads()
    assert (thread.kind, thread.ref, thread.pr_ref) == ("incident", "board#7", "web#30")
    assert incident.kind == "incident"


def test_an_other_pr_is_a_pr_thread_of_its_own_from_opened_to_deployed() -> None:
    WorkItem.objects.create(kind="other_pr", repo=REPO, number=48, title="By hand", url="https://x/pull/48", state="merged",
                            created_at=at(hours=5), closed_at=at(hours=2), branch="fix")
    Deploy.objects.create(at=at(hours=1), app="web", sha="abc1234", result="deployed")
    WorkItem.objects.create(kind="other_pr", repo=REPO, number=49, title="Open", url="https://x/pull/49", created_at=at(hours=1), branch="y")
    by_ref = {t.ref: t for t in threads()}
    done, live = by_ref["web#48"], by_ref["web#49"]
    assert (done.kind, done.pr, done.state, labels(done)) == ("pr", None, "Deployed", ["PR opened", "Merged", "Deployed"])
    assert (live.kind, live.state, labels(live)) == ("pr", "PR open", ["PR opened"])


def test_threads_are_ordered_by_their_latest_event() -> None:
    issue(1, at(days=3))
    old_but_busy = issue(2, at(days=5))
    run(old_but_busy, "triage", at(hours=1))
    issue(3, at(days=1))
    assert [t.ref for t in threads()] == ["web#2", "web#3", "web#1"]


def test_consecutive_rounds_fold_into_one_stop_with_a_time_range() -> None:
    journey()
    stop = next(s for s in threads()[0].stops if s.rounds)
    assert (stop.label, stop.rounds) == ("Rounds ×2", 2)
    assert stop.until is not None and stop.until > stop.at


def test_a_single_round_keeps_its_name() -> None:
    pr = agent_pr(101, 1, at(hours=3))
    issue(1, at(hours=4))
    run(pr, "steward", at(hours=2))
    assert labels(threads()[0])[-1] == "Round 1"


def test_a_steward_run_on_an_other_pr_is_a_round() -> None:
    pr = WorkItem.objects.create(kind="other_pr", repo=REPO, number=48, title="By hand", url="https://x/pull/48", created_at=at(hours=3), branch="fix")
    run(pr, "steward", at(hours=2))
    assert labels(threads()[0]) == ["PR opened", "Round 1"]


def test_run_stops_never_use_a_kind_colour() -> None:
    journey()
    thread = threads()[0]
    runs = [e for e in thread.entries if e.typ == "run"]
    assert runs and {e.colour for e in runs} == {RUN_COLOUR}
    run_stops = [s for s in thread.stops if s.label in ("Triage", "Implement") or s.rounds]
    assert {s.colour for s in run_stops} == {RUN_COLOUR}
    assert {s.colour for s in thread.stops if s.label in ("Filed", "PR opened", "Merged")} == {"issue", "pr"}


def test_a_run_sits_where_it_started() -> None:
    item = issue(1, at(hours=5))
    started = at(hours=3)
    run(item, "triage", started)
    entry = next(e for e in threads()[0].entries if e.typ == "run")
    assert entry.at == started and entry.detail == "4m 00s · 12 turns · $0.50"


def test_merged_pr_is_deployed_by_the_next_deploy_of_its_app() -> None:
    journey()
    Deploy.objects.create(at=at(hours=2), app="web", sha="abcdef123", result="deployed", subject="x")
    thread = threads()[0]
    assert (labels(thread)[-1], thread.state) == ("Deployed", "Deployed")


def test_a_deploy_with_no_work_item_lands_in_that_days_host_thread() -> None:
    day = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    for hour, result in ((10, "deployed"), (15, "failed")):
        Deploy.objects.create(at=day.replace(hour=hour), app="web", sha="a" * 40, result=result, subject="s")
    Deploy.objects.create(at=day + timedelta(days=1), app="web", sha="b" * 40, result="deployed", subject="s")
    host = sorted((t for t in build_threads(timezone.now(), APPS) if t.kind == "host"), key=lambda t: t.last)
    assert [(t.title, len(t.entries)) for t in host] == [("Deploys not tied to a Work item", 2), ("Deploys not tied to a Work item", 1)]
    assert host[0].key == "host-2026-12-04"


def test_a_deploy_claimed_by_a_pr_is_not_also_a_host_deploy() -> None:
    journey()
    Deploy.objects.create(at=at(hours=2), app="web", sha="abcdef123", result="deployed", subject="x")
    assert [t.kind for t in threads()] == ["issue"]


def test_comments_count_and_are_attributed() -> None:
    item = issue(1, at(hours=5))
    Event.objects.create(work_item=item, source_id="comment:1", kind="comment", at=at(hours=4), actor="o", detail="please", url="https://c/1")
    Event.objects.create(work_item=item, source_id="comment:2", kind="comment", at=at(hours=3), actor="github-actions", detail="done", url="https://c/2")
    thread = threads()[0]
    assert thread.comments == 2
    assert [e.label for e in thread.entries if e.typ == "comment"] == ["You", "Factory"]
    assert "Comment" not in " ".join(labels(thread)) and len(labels(thread)) == 1


def test_waiting_on_you_comes_from_the_label() -> None:
    issue(1, at(hours=5), labels=["needs-info"])
    thread = threads()[0]
    assert (thread.waiting, thread.state) == (True, "Waiting on you")


# -- the page

def page(query: str = "") -> str:
    response = Client().get(f"/activity{query}", HTTP_HOST=HOST)
    assert response.status_code == 200
    return response.content.decode()


def refs(body: str) -> list[str]:
    return re.findall(r'<a class="ref" href="https://x/[^"]*/(?:pull/)?\d+">([^<]+)</a><span class="ti">', body)


def test_the_page_shows_day_headings_threads_and_a_count() -> None:
    journey()
    issue(2, at(seconds=1))
    body = page()
    assert "Today" in body and "Yesterday" not in body and ">2 Work items · " in body
    assert 'class="jl"' in body and "Rounds ×2" in body
    assert 'class="plat' in body


def test_kind_filter_narrows_and_lands_in_the_url() -> None:
    journey()
    issue(7, at(hours=1), repo=BOARD, kind="incident")
    assert refs(page("?kind=incident")) == ["board#7"]
    assert refs(page("?kind=pr")) == ["web#1"]  # a thread matches by any of its Work items
    assert "Clear filters" not in page()
    body = page("?kind=incident&window=14d")
    assert 'href="?window=14d"' in body  # the Incident chip, toggled off, keeps the window
    assert 'href="?kind=incident&amp;window=30d"' in body


def test_repo_filter_matches_the_origin_or_the_pr_repo() -> None:
    issue(1, at(hours=5))
    issue(7, at(hours=4), repo=BOARD, kind="incident")
    agent_pr(30, 7, at(hours=3), origin_repo=BOARD)
    assert sorted(refs(page("?repo=o/web"))) == ["board#7", "web#1"]  # board#7 through its PR
    assert refs(page("?repo=o/board")) == ["board#7"]
    issue(9, at(hours=1), repo="o/other")
    assert refs(page("?repo=o/other")) == ["other#9"]


def test_window_keeps_threads_by_latest_event_and_shows_them_whole() -> None:
    old = issue(1, at(days=20))
    run(old, "triage", at(days=1, minutes=1))  # just outside the 1d window
    issue(2, at(days=10))
    assert refs(page()) == ["web#1"]
    assert "Filed" in page()  # the whole thread, including its old Filed stop
    assert sorted(refs(page("?window=14d"))) == ["web#1", "web#2"]
    assert refs(page("?window=1d")) == []
    assert "No Work item has an Event" in page("?window=1d")


def test_chips_carry_the_filters_and_clear_filters_drops_them() -> None:
    issue(1, at(hours=1))
    body = page("?kind=issue&repo=o/web&window=30d")
    assert 'href="?window=30d"' in body and "Clear filters" in body
    assert 'class="fw on"' in body


def test_paging_returns_the_next_fifteen() -> None:
    for n in range(1, 38):
        issue(n, at(seconds=n))  # seconds, so the test does not straddle midnight
    first = page()
    assert len(refs(first)) == 15
    assert "Show 15 more Work items · 22 older" in first
    second = page("?part=more&offset=15")
    assert len(refs(second)) == 15
    assert refs(second)[0] == "web#16"
    third = page("?part=more&offset=30")
    assert len(refs(third)) == 7 and "more Work items" not in third
    assert "<h2" not in second  # same day: no second heading


def test_polled_body_asks_for_what_is_already_shown_and_stays_open() -> None:
    journey()
    body = page("?part=list&open=web-1")
    assert "<html" not in body and "<details" in body and " open" in body.split("<details", 1)[1].split(">", 1)[0]
    assert "every 60s [document.visibilityState === &#x27;visible&#x27;]" in page()


def test_a_retry_pr_after_a_closed_one_leaves_the_thread_open() -> None:
    issue(5, at(hours=9))
    agent_pr(6, 5, at(hours=8), state="closed", closed=at(hours=7))
    agent_pr(7, 5, at(hours=2))
    assert threads()[0].state == "PR open"


def test_each_deploy_goes_to_one_pr() -> None:
    for n, hours in ((1, 5), (2, 4)):
        issue(n, at(hours=9))
        agent_pr(100 + n, n, at(hours=6), state="merged", closed=at(hours=hours))
    Deploy.objects.create(at=at(hours=3), app="web", sha="a" * 40, result="deployed", subject="x")
    by_ref = {t.ref: t.state for t in threads()}
    assert sorted(by_ref.values()) == ["Deployed", "Merged"]
    assert by_ref["web#1"] == "Deployed"  # the earlier merge


def test_a_run_whose_item_arrived_after_the_read_still_renders(monkeypatch: pytest.MonkeyPatch) -> None:
    item = issue(1, at(hours=5))
    run(item, "triage", at(hours=4))
    real = WorkItem.objects.all
    # The first read, for `items`, misses the item the later queries then find.
    monkeypatch.setattr(WorkItem.objects, "all", lambda: real().exclude(pk=item.pk))
    assert [t.ref for t in threads()] == ["web#1"]


def chips(html: str) -> list[tuple[str, str]]:
    return re.findall(r'<li class="([^"]*)">(.*?)</li>', "".join(re.findall(r'<ol class="jl">(.*?)</ol>', html, re.S)), re.S)


def test_step_chips_show_done_failed_you_and_a_plain_kind_square() -> None:
    item = issue(1, at(hours=10))
    run(item, "triage", at(hours=9), result="fix")  # done
    run(item, "implement", at(hours=8), result="stuck")  # failed
    other = issue(2, at(hours=10))
    run(other, "triage", at(hours=9), result="needs-info")  # waiting on you
    html = page()
    assert any("good" in cls.split() and 'M3 7.5 6 10.5 11 4' in body for cls, body in chips(html))
    assert any("bad" in cls.split() and 'M3.5 3.5l7 7' in body for cls, body in chips(html))
    assert any("wait" in cls.split() and "<circle" in body for cls, body in chips(html))
    filed = [(cls, body) for cls, body in chips(html) if "<b>Filed</b>" in body]
    assert filed and all('class="sq"' in body and "s-issue" in cls and "<svg" not in body for cls, body in filed)


def test_sweep_runs_are_a_thread_under_the_swept_repo_and_not_on_the_kanban() -> None:
    from core.pipeline import pipeline

    for n, kind in enumerate(("sweep", "security-sweep")):
        Run.objects.create(repo=REPO, run_id=900 + n, job=f"{kind} ({REPO})", kind=kind, status="completed", conclusion="success",
                           started_at=at(hours=2 - n), finished_at=at(hours=1), result="none", duration_s=60, turns=3, cost_usd=0.5)
    (thread,) = build_threads(timezone.now(), APPS)
    assert (thread.kind, thread.ref, thread.repos, thread.cost) == ("sweep", "web", {REPO}, 1.0)
    assert [e.label for e in thread.entries] == ["Sweep", "Security sweep"]
    assert pipeline({}, timezone.now()) == []
