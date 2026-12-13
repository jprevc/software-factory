import os
import time
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from core.collect import Collector, current_stamp, write
from core.github import Client
from core.models import Collection, EtagCache, Run, WorkItem
from core.pings import drain, parse_name
from tests.fakegithub import APP_REPO, BOARD, FakeGitHub, fixture

pytestmark = pytest.mark.django_db

RUN = 48831315595
REPOS = [APP_REPO, BOARD]


@pytest.fixture
def fake() -> FakeGitHub:
    f = FakeGitHub()
    f.software_factory()
    issues = {i["number"]: i for i in fixture("issues")}
    f.route(f"/repos/{APP_REPO}/issues/29", issues[29])
    f.route(f"/repos/{APP_REPO}/issues/28", issues[28])
    f.route(f"/repos/{APP_REPO}/actions/runs/{RUN}", {"id": RUN, "name": "factory"})
    f.route(f"/repos/{APP_REPO}/actions/runs/{RUN}/artifacts", fixture("artifacts"))
    return f


def spool(tmp_path: Path, *names: str) -> Path:
    q = tmp_path / "queue"
    q.mkdir(exist_ok=True)
    for n in names:
        (q / n).touch()
    return q


def run_drain(fake: FakeGitHub, q: Path, repos: list[str] | None = None) -> tuple[list[str], Client]:
    lines: list[str] = []
    client = Client(fake)
    drain(client, BOARD, repos or REPOS, q, lines.append)
    return lines, client


def calls(fake: FakeGitHub) -> list[str]:
    return [c for c in fake.calls if c != "/rate_limit"]


def test_an_issue_file_fetches_only_that_issue_and_writes_it(fake: FakeGitHub, tmp_path: Path) -> None:
    q = spool(tmp_path, "jprevc__software-factory__issue__29")
    run_drain(fake, q)
    assert calls(fake) == [f"/repos/{APP_REPO}/issues/29", f"/repos/{APP_REPO}/issues/29/events", f"/repos/{APP_REPO}/issues/29/comments"]
    assert WorkItem.objects.get(repo=APP_REPO, number=29).state == "open"
    assert WorkItem.objects.count() == 1


def test_a_number_that_is_a_pr_is_fetched_as_a_pr(fake: FakeGitHub, tmp_path: Path) -> None:
    fake.open_pr(ci="green")
    pr = fixture("pulls")[0]
    pr.update(state="open", merged_at=None, closed_at=None, mergeable_state="clean")
    fake.route(f"/repos/{APP_REPO}/pulls/47", pr)
    fake.route(f"/repos/{APP_REPO}/issues/47", {"number": 47, "pull_request": {}})
    q = spool(tmp_path, "jprevc__software-factory__issue__47")
    run_drain(fake, q)
    assert calls(fake)[1:] == [
        f"/repos/{APP_REPO}/pulls/47", f"/repos/{APP_REPO}/commits/{pr['head']['sha']}/check-runs",
        f"/repos/{APP_REPO}/issues/47/events", f"/repos/{APP_REPO}/issues/47/comments",
    ]
    row = WorkItem.objects.get(repo=APP_REPO, number=47)
    assert (row.kind, row.state, row.ci_state) == ("agent_pr", "open", "green")


def test_a_run_file_maps_to_its_work_item_through_the_job_names(fake: FakeGitHub, tmp_path: Path) -> None:
    run_drain(fake, spool(tmp_path, "jprevc__software-factory__issue__28"))
    calls_before = len(fake.calls)
    run_drain(fake, spool(tmp_path, f"jprevc__software-factory__run__{RUN}"))
    assert fake.calls[calls_before + 1:calls_before + 3] == [f"/repos/{APP_REPO}/actions/runs/{RUN}", f"/repos/{APP_REPO}/actions/runs/{RUN}/jobs"]
    run = Run.objects.get(run_id=RUN, job="factory / implement / implement (28)")
    assert run.work_item == WorkItem.objects.get(repo=APP_REPO, number=28)
    assert run.cost_usd is not None  # the metrics zip was read


def test_an_unfinished_run_fetches_no_artifacts(fake: FakeGitHub, tmp_path: Path) -> None:
    jobs = fixture("jobs_implement")
    for j in jobs["jobs"]:
        j.update(status="in_progress", conclusion=None, completed_at=None)
    fake.route(f"/repos/{APP_REPO}/actions/runs/{RUN}/jobs", jobs)
    run_drain(fake, spool(tmp_path, f"jprevc__software-factory__run__{RUN}"))
    assert calls(fake) == [f"/repos/{APP_REPO}/actions/runs/{RUN}", f"/repos/{APP_REPO}/actions/runs/{RUN}/jobs"]
    assert Run.objects.get(run_id=RUN).status == "in_progress"


def test_a_non_factory_run_an_untracked_issue_and_an_unknown_repo_write_nothing(fake: FakeGitHub, tmp_path: Path) -> None:
    fake.route(f"/repos/{APP_REPO}/actions/runs/7", {"id": 7, "name": "ci"})
    untracked = fixture("issues")[0] | {"number": 30, "labels": []}
    fake.route(f"/repos/{APP_REPO}/issues/30", untracked)
    fake.route(f"/repos/{APP_REPO}/issues/30/events", [])
    fake.route(f"/repos/{APP_REPO}/issues/30/comments", [])
    q = spool(tmp_path, "jprevc__software-factory__run__7", "jprevc__software-factory__issue__30", "x__elsewhere__issue__1", "garbage")
    before = current_stamp()
    lines, _ = run_drain(fake, q)
    assert not any("elsewhere" in c for c in fake.calls)
    assert (WorkItem.objects.count(), Run.objects.count(), current_stamp()) == (0, 0, before)
    assert list(q.iterdir()) == []
    assert len(lines) == 2


def test_a_low_rate_limit_fetches_nothing_and_empties_the_spool(fake: FakeGitHub, tmp_path: Path) -> None:
    fake.remaining = 100
    q = spool(tmp_path, "jprevc__software-factory__issue__29")
    run_drain(fake, q)
    assert fake.calls == ["/rate_limit"]
    assert list(q.iterdir()) == [] and WorkItem.objects.count() == 0


def test_an_older_timer_write_cannot_overwrite_the_ping_runs_row(fake: FakeGitHub, tmp_path: Path) -> None:
    # The timer's collector fetched (stale data) before the Ping run did, and writes after it.
    stale = fixture("issues")[0] | {"title": "stale"}
    fake.route(f"/repos/{APP_REPO}/issues?state=open&sort=updated&direction=desc", [stale])
    collector = Collector(Client(fake), BOARD, REPOS, timezone.now(), None, {})
    collector.issues(APP_REPO)
    run_drain(fake, spool(tmp_path, "jprevc__software-factory__issue__29"))
    write(collector, timezone.now(), 0)
    assert WorkItem.objects.get(repo=APP_REPO, number=29).title != "stale"


def test_the_stamp_moves_only_when_a_row_changed(fake: FakeGitHub, tmp_path: Path) -> None:
    before = current_stamp()
    lines, _ = run_drain(fake, spool(tmp_path, "jprevc__software-factory__issue__29"))
    assert current_stamp() == before + 1 and "row changed" in lines[0]
    lines, _ = run_drain(fake, spool(tmp_path, "jprevc__software-factory__issue__29"))
    assert current_stamp() == before + 1 and "no row changed" in lines[0]


def test_no_collection_row_is_written(fake: FakeGitHub, tmp_path: Path) -> None:
    run_drain(fake, spool(tmp_path, "jprevc__software-factory__issue__29"))
    assert Collection.objects.count() == 0


def test_etags_are_merged_not_replaced(fake: FakeGitHub, tmp_path: Path) -> None:
    EtagCache.objects.create(url="https://api.github.com/other", etag='"x"', body="[]")
    run_drain(fake, spool(tmp_path, "jprevc__software-factory__issue__29"))
    urls = set(EtagCache.objects.values_list("url", flat=True))
    assert "https://api.github.com/other" in urls
    assert f"https://api.github.com/repos/{APP_REPO}/issues/29" in urls


def test_each_file_is_deleted_before_its_fetch_and_the_journal_has_one_line_per_item(fake: FakeGitHub, tmp_path: Path) -> None:
    q = spool(tmp_path, "jprevc__software-factory__issue__29", "jprevc__software-factory__issue__28")
    seen: list[list[str]] = []
    orig = fake.__call__

    def spy(url: str, headers: dict[str, str]) -> Any:
        if url.endswith(("/issues/28", "/issues/29")):
            seen.append(sorted(p.name for p in q.iterdir()))
        return orig(url, headers)

    lines: list[str] = []
    drain(Client(spy), BOARD, REPOS, q, lines.append)
    assert seen == [["jprevc__software-factory__issue__29"], []]  # 28 is fetched first
    assert len(lines) == 2 and all(" ms" in line for line in lines)


def test_a_failed_item_is_logged_and_the_next_one_still_runs(fake: FakeGitHub, tmp_path: Path) -> None:
    fake.statuses[f"/repos/{APP_REPO}/issues/28"] = 500
    q = spool(tmp_path, "jprevc__software-factory__issue__28", "jprevc__software-factory__issue__29")
    lines, _ = run_drain(fake, q)
    assert any("failed" in line for line in lines)
    assert WorkItem.objects.filter(number=29).exists() and not WorkItem.objects.filter(number=28).exists()


def test_the_journal_measures_from_the_files_mtime(fake: FakeGitHub, tmp_path: Path) -> None:
    q = spool(tmp_path, "jprevc__software-factory__issue__29")
    old = time.time() - 5
    os.utime(q / "jprevc__software-factory__issue__29", (old, old))
    lines, _ = run_drain(fake, q)
    assert "fetched 5" in lines[0]


@pytest.mark.parametrize(("name", "parsed"), [
    ("jprevc__software-factory__issue__29", ("jprevc/software-factory", "issue", 29)),
    ("o__my_repo__run__5", ("o/my_repo", "run", 5)),
    ("o__r__pr__5", None),
    ("o__r__issue__x", None),
])
def test_parse_name(name: str, parsed: tuple[str, str, int] | None) -> None:
    assert parse_name(name) == parsed
