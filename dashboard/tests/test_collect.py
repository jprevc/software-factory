import io
import json
import re
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from django.test import Client as WebClient
from django.utils import timezone

from core.collect import origin_of, parse_job, run_collection
from core.github import Client
from core.models import Collection, EtagCache, Event, Run, WorkItem
from tests.fakegithub import APP_REPO, BOARD, FakeGitHub, _normal, fixture

pytestmark = pytest.mark.django_db


def collect(fake: FakeGitHub) -> Collection:
    return run_collection(Client(fake), BOARD, [APP_REPO, BOARD])


@pytest.fixture
def fake() -> FakeGitHub:
    f = FakeGitHub()
    f.software_factory()
    return f


# -- origin linking

@pytest.mark.parametrize(("branch", "origin"), [
    ("agent/28", (APP_REPO, 28)),
    ("agent/incident-7", (BOARD, 7)),
    ("agent/retro-8", (BOARD, 8)),
    ("agent/report-9", (BOARD, 9)),
    ("feature/x", None),
    ("agent/incident-x", None),
])
def test_origin_of_each_branch_form(branch: str, origin: tuple[str, int] | None) -> None:
    assert origin_of(branch, APP_REPO, BOARD) == origin


def test_an_agent_pr_is_linked_to_its_origin_issue(fake: FakeGitHub) -> None:
    collect(fake)
    pr = WorkItem.objects.get(repo=APP_REPO, number=47)
    assert (pr.kind, pr.state, pr.origin_repo, pr.origin_number) == ("agent_pr", "merged", APP_REPO, 28)


def test_a_pr_from_any_other_branch_is_an_other_pr_with_its_ci_and_no_origin(fake: FakeGitHub) -> None:
    fake.open_pr(ci="green")
    pr = fixture("pulls")[0]
    pr.update(number=48, state="open", merged_at=None, closed_at=None, html_url="https://github.com/x/pull/48")
    pr["head"]["ref"] = "host-autodeploy"
    agent = fake.routes[f"/repos/{APP_REPO}/pulls?state=open&sort=updated&direction=desc"][0]
    for state in ("open", "all"):
        fake.route(f"/repos/{APP_REPO}/pulls?state={state}&sort=updated&direction=desc", [agent, pr])
    fake.route(f"/repos/{APP_REPO}/pulls/48", {"number": 48, "mergeable_state": "dirty"})
    fake.route(f"/repos/{APP_REPO}/issues/48/events", [])
    fake.route(f"/repos/{APP_REPO}/issues/48/comments", [])
    collect(fake)
    other = WorkItem.objects.get(repo=APP_REPO, number=48)
    assert (other.kind, other.state, other.branch, other.origin_repo, other.origin_number) == ("other_pr", "open", "host-autodeploy", "", None)
    assert (other.ci_state, other.conflict) == ("green", True)
    assert WorkItem.objects.get(number=47).kind == "agent_pr"


# -- job names

def test_parse_job_for_every_recorded_factory_job() -> None:
    names = [j["name"] for f in ("jobs_implement", "jobs_steward") for j in fixture(f)["jobs"]]
    parsed = {n: parse_job(n) for n in names}
    assert {n: p for n, p in parsed.items() if p} == {
        "factory / implement / implement (28)": ("implement", 28),
        "factory / steward / steward (44, conflict, agent/23)": ("steward", 44),
    }


@pytest.mark.parametrize(("name", "parsed"), [
    ("triage (12)", ("triage", 12)),
    ("factory / triage / triage (12)", ("triage", 12)),
    ("factory / audit / audit (3)", ("audit", 3)),
    ("factory / retro / retro (4)", ("retro", 4)),
    ("steward (5, ci, agent/5)", ("steward", 5)),
    ("factory / steward", None),
    ("factory / steward / gate", None),
    ("factory / implement / route", None),
    ("factory / implement / explain", None),
    ("factory / triage", None),
])
def test_parse_job(name: str, parsed: tuple[str, int] | None) -> None:
    assert parse_job(name) == parsed


# -- runs

def test_a_run_is_filled_in_from_its_artifact(fake: FakeGitHub) -> None:
    collect(fake)
    run = Run.objects.get(job="factory / implement / implement (28)")
    assert (run.kind, run.result, run.turns, run.duration_s, run.tools) == ("implement", "pr", 9, 59.282, {"Bash": 8})
    assert run.work_item == WorkItem.objects.get(repo=APP_REPO, number=28)
    assert not run.is_stuck


def test_a_steward_run_is_a_round_on_its_pr_and_a_broken_artifact_falls_back_to_the_conclusion(fake: FakeGitHub) -> None:
    collect(fake)
    run = Run.objects.get(kind="steward")
    assert run.work_item is None  # PR 44 was not collected in this fixture world
    assert run.result == "success"
    assert not run.is_round


def test_an_artifactless_cancelled_run_is_still_stuck(fake: FakeGitHub) -> None:
    jobs = fixture("jobs_implement")
    for j in jobs["jobs"]:
        if j["name"].endswith("implement (28)"):
            j.update(conclusion="cancelled")
    fake.route(f"/repos/{APP_REPO}/actions/runs/48831315595/jobs", jobs)
    fake.route(f"/repos/{APP_REPO}/actions/artifacts", {"artifacts": []})
    collect(fake)
    run = Run.objects.get(job="factory / implement / implement (28)")
    assert run.result == "cancelled"
    assert run.duration_s is not None
    assert run.is_stuck


def test_an_in_flight_run_is_recorded_and_not_stuck(fake: FakeGitHub) -> None:
    jobs = fixture("jobs_implement")
    for j in jobs["jobs"]:
        if j["name"].endswith("implement (28)"):
            j.update(status="in_progress", conclusion=None, completed_at=None)
    fake.route(f"/repos/{APP_REPO}/actions/runs/48831315595/jobs", jobs)
    fake.route(f"/repos/{APP_REPO}/actions/runs?status=in_progress", {"workflow_runs": fixture("runs")["workflow_runs"][:1]})
    collect(fake)
    run = Run.objects.get(job="factory / implement / implement (28)")
    assert (run.status, run.result, run.is_stuck) == ("in_progress", "", False)


def test_stuck_and_asked_you() -> None:
    def run(result: str = "", conclusion: str = "") -> Run:
        return Run(result=result, conclusion=conclusion)

    assert run("stuck").is_stuck
    assert run("none (no FACTORY_RESULT line)").is_stuck
    for conclusion in ("failure", "timed_out", "cancelled"):
        assert run("pr", conclusion).is_stuck
    assert not run("pr", "success").is_stuck
    assert not run("needs-info").is_stuck
    for result in ("needs-info", "grill", "human", "large", "close"):
        assert run(result).asked_you
    assert not run("pr").asked_you
    assert not run("stuck").asked_you


# -- tracking and events

def test_tracks_labelled_issues_and_stores_only_the_owners_and_factorys_comments(fake: FakeGitHub) -> None:
    collect(fake)
    assert set(WorkItem.objects.values_list("number", flat=True)) == {28, 29, 47}
    assert WorkItem.objects.get(number=29).labels == ["ready-for-agent", "agent-working"]
    comments = Event.objects.filter(work_item__number=28, kind="comment")
    assert [c.detail for c in comments] == ["PR: https://github.com/jprevc/software-factory/pull/47"]  # no 🏭 lines
    assert comments[0].url.startswith("https://github.com/")
    kinds = list(Event.objects.filter(work_item__number=28).exclude(kind="comment").values_list("kind", flat=True))
    assert sorted(kinds) == ["closed", "labeled", "labeled", "labeled", "unlabeled", "unlabeled", "unlabeled"]


def test_an_issue_that_never_carried_a_factory_label_is_not_tracked(fake: FakeGitHub) -> None:
    issues = fixture("issues")
    issues.append({**issues[0], "number": 99, "labels": [{"name": "bug"}]})
    fake.route(f"/repos/{APP_REPO}/issues?state=open&sort=updated&direction=desc", [i for i in issues if i["state"] == "open"])
    fake.route(f"/repos/{APP_REPO}/issues?state=all&sort=updated&direction=desc", issues)
    fake.route(f"/repos/{APP_REPO}/issues/99/events", [])
    fake.route(f"/repos/{APP_REPO}/issues/99/comments", [])
    collect(fake)
    assert not WorkItem.objects.filter(number=99).exists()


def test_an_issue_that_once_carried_a_factory_label_is_tracked(fake: FakeGitHub) -> None:
    issues = fixture("issues")
    issues.append({**issues[0], "number": 99, "state": "open", "labels": []})
    fake.route(f"/repos/{APP_REPO}/issues?state=open&sort=updated&direction=desc", [i for i in issues if i["state"] == "open"])
    fake.route(f"/repos/{APP_REPO}/issues?state=all&sort=updated&direction=desc", issues)
    fake.route(f"/repos/{APP_REPO}/issues/99/events", fixture("events_28"))
    fake.route(f"/repos/{APP_REPO}/issues/99/comments", [])
    collect(fake)
    assert WorkItem.objects.filter(number=99).exists()


def test_board_issues_take_their_kind_from_their_label(fake: FakeGitHub) -> None:
    issue = {**fixture("issues")[0], "number": 5, "labels": [{"name": "incident"}]}
    fake.route(f"/repos/{BOARD}/issues?state=open&sort=updated&direction=desc", [issue])
    fake.route(f"/repos/{BOARD}/issues?state=all&sort=updated&direction=desc", [issue])
    fake.route(f"/repos/{BOARD}/issues/5/events", [])
    fake.route(f"/repos/{BOARD}/issues/5/comments", [])
    collect(fake)
    assert WorkItem.objects.get(repo=BOARD, number=5).kind == "incident"


def test_a_security_label_wins_over_incident_whatever_the_label_order(fake: FakeGitHub) -> None:
    issue = {**fixture("issues")[0], "number": 5, "labels": [{"name": "incident"}, {"name": "severity:high"}, {"name": "security"}]}
    fake.route(f"/repos/{BOARD}/issues?state=open&sort=updated&direction=desc", [issue])
    fake.route(f"/repos/{BOARD}/issues?state=all&sort=updated&direction=desc", [issue])
    fake.route(f"/repos/{BOARD}/issues/5/events", [])
    fake.route(f"/repos/{BOARD}/issues/5/comments", [])
    collect(fake)
    assert WorkItem.objects.get(repo=BOARD, number=5).kind == "security"


def test_a_tracked_board_issue_stripped_of_its_labels_still_updates(fake: FakeGitHub) -> None:
    issue = {**fixture("issues")[0], "number": 5, "labels": [{"name": "incident"}, {"name": "ready-for-human"}]}
    fake.route(f"/repos/{BOARD}/issues?state=open&sort=updated&direction=desc", [issue])
    fake.route(f"/repos/{BOARD}/issues?state=all&sort=updated&direction=desc", [issue])
    fake.route(f"/repos/{BOARD}/issues/5/events", [])
    fake.route(f"/repos/{BOARD}/issues/5/comments", [])
    collect(fake)
    closed = {**issue, "state": "closed", "labels": [], "updated_at": timezone.now().isoformat(), "closed_at": timezone.now().isoformat()}
    fake.route(f"/repos/{BOARD}/issues?state=open&sort=updated&direction=desc", [])
    fake.route(f"/repos/{BOARD}/issues?state=all&sort=updated&direction=desc", [closed])
    collect(fake)
    item = WorkItem.objects.get(repo=BOARD, number=5)
    assert (item.kind, item.state, item.labels) == ("incident", "closed", [])


def test_running_collect_twice_appends_no_duplicate_events(fake: FakeGitHub) -> None:
    collect(fake)
    first = Event.objects.count()
    assert first > 0
    collect(fake)  # nothing changed since: events are not even re-read
    Collection.objects.all().delete()
    collect(fake)  # a full re-read hits every source id again
    assert Event.objects.count() == first
    assert WorkItem.objects.count() == 3


# -- CI state and conflict

def test_ci_state_ci_started_at_and_conflict_are_overwritten(fake: FakeGitHub) -> None:
    fake.open_pr(ci="pending", dirty=True)
    collect(fake)
    pr = WorkItem.objects.get(number=47)
    assert (pr.state, pr.ci_state, pr.conflict) == ("open", "pending", True)
    assert pr.ci_started_at is not None and pr.ci_started_at.isoformat().startswith("2026-12-11T17:02:03")  # not the factory jobs'

    fake.open_pr(ci="green", dirty=False)
    collect(fake)
    pr.refresh_from_db()
    assert (pr.ci_state, pr.conflict) == ("green", False)

    fake.open_pr(ci="red")
    collect(fake)
    pr.refresh_from_db()
    assert pr.ci_state == "red"


def test_ci_ignores_factory_jobs(fake: FakeGitHub) -> None:
    fake.open_pr(ci="green")
    collect(fake)
    # Every `factory / …` check is skipped or would be pending; only `check` counts.
    assert WorkItem.objects.get(number=47).ci_state == "green"


# -- the client

def test_a_304_reuses_the_cached_body_and_counts_as_free(fake: FakeGitHub) -> None:
    first = collect(fake)
    assert first.not_modified == 0
    assert EtagCache.objects.count() > 0
    second = collect(fake)
    assert second.not_modified > 0
    assert second.api_calls < first.api_calls
    assert second.errors == 0
    assert WorkItem.objects.count() == 3


def test_the_etag_cache_drops_urls_not_requested_in_the_run(fake: FakeGitHub) -> None:
    EtagCache.objects.create(url="https://api.github.com/stale", etag='"x"', body="{}")
    collect(fake)
    assert not EtagCache.objects.filter(url="https://api.github.com/stale").exists()
    assert EtagCache.objects.filter(url__contains="/pulls").exists()


def test_artifact_download_does_not_send_the_token_to_blob_storage(fake: FakeGitHub) -> None:
    run_collection(Client(fake, token="secret"), BOARD, [APP_REPO, BOARD])
    assert fake.blob_headers
    assert all("Authorization" not in h for h in fake.blob_headers)


def test_a_failing_repo_is_counted_and_the_rest_still_lands(fake: FakeGitHub) -> None:
    fake.statuses[f"/repos/{BOARD}/issues?state=open&sort=updated&direction=desc"] = 500
    collection = collect(fake)
    assert collection.errors == 1
    assert not collection.ok
    assert WorkItem.objects.filter(repo=APP_REPO).count() == 3


# -- the rate-limit guard

def test_the_rate_limit_guard_skips_the_history_work(fake: FakeGitHub) -> None:
    fake.open_pr(ci="green")
    fake.remaining, fake.limit = 900, 5000  # 18%
    collection = collect(fake)
    assert collection.low_rate_limit
    assert [p for p in fake.calls if "status=completed" in p or "artifacts" in p or "state=all" in p or "/events" in p] == []
    assert not Run.objects.exists()
    assert WorkItem.objects.get(number=47).ci_state == "green"  # open PRs still refresh
    assert WorkItem.objects.get(number=29).state == "open"  # so do open issues
    assert not Event.objects.exists()


def test_the_guard_still_records_in_flight_runs(fake: FakeGitHub) -> None:
    jobs = fixture("jobs_implement")
    for j in jobs["jobs"]:
        if j["name"].endswith("implement (28)"):
            j.update(status="queued", conclusion=None, started_at=None, completed_at=None)
    fake.route(f"/repos/{APP_REPO}/actions/runs/48831315595/jobs", jobs)
    fake.route(f"/repos/{APP_REPO}/actions/runs?status=queued", {"workflow_runs": fixture("runs")["workflow_runs"][:1]})
    fake.remaining, fake.limit = 100, 5000
    collect(fake)
    assert Run.objects.get().status == "queued"


def test_plenty_of_rate_limit_collects_the_history(fake: FakeGitHub) -> None:
    fake.remaining = 1000  # 20%: not below it
    assert not collect(fake).low_rate_limit
    assert Run.objects.count() == 2


# -- the placeholder page

def test_the_placeholder_page_shows_how_long_ago_collection_ran(fake: FakeGitHub) -> None:
    collection = collect(fake)
    Collection.objects.filter(pk=collection.pk).update(started_at=timezone.now() - timedelta(seconds=42))
    page = WebClient().get("/", HTTP_HOST="bosgame:8600").content.decode()
    assert re.search(r"collected 4\d s ago", page)
    assert "1 repo + board" in page


def test_the_placeholder_page_without_a_collection(client: WebClient) -> None:
    assert "no data collected yet" in client.get("/", HTTP_HOST="bosgame:8600").content.decode()


def test_a_gone_artifact_is_not_an_error_and_a_failing_phase_does_not_stop_the_others(fake: FakeGitHub) -> None:
    fake.statuses["/repos/jprevc/software-factory/actions/artifacts/16548040183/zip"] = 410
    fake.statuses[f"/repos/{APP_REPO}/pulls?state=open&sort=updated&direction=desc"] = 502
    collection = collect(fake)
    assert collection.errors == 1  # only the 502
    assert Run.objects.get(job="factory / implement / implement (28)").result == "success"
    assert WorkItem.objects.filter(kind="issue").count() == 2  # issues landed before the pulls failed
    assert Run.objects.count() == 2  # and the runs after it


def test_a_bad_rate_limit_call_does_not_abort_the_collection(fake: FakeGitHub) -> None:
    fake.statuses["/rate_limit"] = 401
    collection = collect(fake)
    assert collection.errors == 1
    assert WorkItem.objects.count() == 3


def test_a_low_rate_limit_collection_is_not_the_since_anchor(fake: FakeGitHub) -> None:
    fake.remaining, fake.limit = 100, 5000
    collect(fake)
    fake.remaining = 5000
    collect(fake)  # starts from scratch, so it reads the history the first skipped
    assert Run.objects.count() == 2
    assert Event.objects.exists()


def test_a_backfill_anchors_on_the_given_date_whatever_the_last_collection(fake: FakeGitHub) -> None:
    collect(fake)
    run_collection(Client(fake), BOARD, [APP_REPO, BOARD], backfill_since=timezone.now() - timedelta(days=3650))
    assert Collection.objects.count() == 2
    assert WorkItem.objects.filter(repo=APP_REPO).count() == 3


def test_the_full_collect_moves_the_stamp_last_after_host_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from django.core.management import call_command

    from core.collect import current_stamp
    from core.management.commands import collect as cmd

    seen: list[int] = []
    monkeypatch.setenv("FACTORY_APPS_JSON", str(tmp_path / "apps.json"))
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "t")
    (tmp_path / "apps.json").write_text(json.dumps({"board": "o/board", "apps": [{"repo": "o/app"}]}))
    monkeypatch.setattr(cmd, "run_collection", lambda *a, **k: Collection.objects.create(started_at=timezone.now()))

    def local(*a: object, **k: object) -> dict[str, int]:
        seen.append(current_stamp())
        return {}

    monkeypatch.setattr(cmd, "collect_local", local)
    before = current_stamp()
    call_command("collect")
    assert seen == [before] and current_stamp() == before + 1



# -- fetched_at guard

def test_a_full_collection_fills_fetched_at_on_every_row(fake: FakeGitHub) -> None:
    collect(fake)
    assert WorkItem.objects.exists() and Run.objects.exists()
    assert not WorkItem.objects.filter(fetched_at=None).exists()
    assert not Run.objects.filter(fetched_at=None).exists()


def test_an_earlier_fetch_never_replaces_a_later_one_but_a_later_fetch_does(fake: FakeGitHub) -> None:
    from core.collect import store
    now = timezone.now()
    lookup = {"repo": APP_REPO, "number": 900}
    store(WorkItem, lookup, {"kind": "issue", "title": "new"}, now)
    store(WorkItem, lookup, {"kind": "issue", "title": "stale"}, now - timedelta(seconds=5))
    assert WorkItem.objects.get(**lookup).title == "new"
    store(WorkItem, lookup, {"kind": "issue", "title": "newer"}, now + timedelta(seconds=5))
    assert WorkItem.objects.get(**lookup).title == "newer"


def test_a_row_without_fetched_at_is_always_written_and_a_run_is_guarded_too(fake: FakeGitHub) -> None:
    from core.collect import store
    now = timezone.now()
    WorkItem.objects.create(kind="issue", repo=APP_REPO, number=901, title="old")
    store(WorkItem, {"repo": APP_REPO, "number": 901}, {"kind": "issue", "title": "filled"}, now - timedelta(days=1))
    assert WorkItem.objects.get(repo=APP_REPO, number=901).title == "filled"
    lookup = {"run_id": 1, "job": "implement (1)"}
    store(Run, lookup, {"repo": APP_REPO, "kind": "implement", "status": "completed"}, now)
    store(Run, lookup, {"repo": APP_REPO, "kind": "implement", "status": "in_progress"}, now - timedelta(seconds=1))
    assert Run.objects.get(**lookup).status == "completed"


# -- issue dependencies

def with_deps(fake: FakeGitHub, number: int, blocked_by: int, blocking: int) -> None:
    for state in ("open", "all"):
        path = f"/repos/{APP_REPO}/issues?state={state}&sort=updated&direction=desc"
        issues = fake.routes[_normal(path)]
        for i in issues:
            if i["number"] == number:
                i["issue_dependencies_summary"] = {"blocked_by": blocked_by, "blocking": blocking, "total_blocked_by": blocked_by + 5, "total_blocking": blocking + 5}


def test_an_issues_open_dependency_counts_are_stored_and_one_without_stores_zero(fake: FakeGitHub) -> None:
    with_deps(fake, 29, 2, 1)
    collect(fake)
    assert WorkItem.objects.filter(number=29).values_list("blocked_by", "blocking").get() == (2, 1)  # open counts, not total_*
    assert WorkItem.objects.filter(number=28).values_list("blocked_by", "blocking").get() == (0, 0)


def test_a_count_drops_when_a_blocker_closes_even_though_the_issue_did_not_change(fake: FakeGitHub) -> None:
    with_deps(fake, 29, 2, 0)
    collect(fake)
    with_deps(fake, 29, 1, 0)  # same updated_at
    collect(fake)
    assert WorkItem.objects.get(number=29).blocked_by == 1


def test_a_runs_usage_is_stored_from_its_metrics_and_absent_when_it_has_none() -> None:
    from core.collect import RunData, _run_fields

    usage = {"windows": {"five_hour": {"utilization": 0.4}}, "taken_at": "2026-12-11T10:00:00+00:00"}
    base = {"status": "completed"}
    with_usage = RunData("o/a", 1, "j", "implement", 1, base, {"usage": usage})
    without = RunData("o/a", 2, "j", "implement", 1, base, {"turns": 1})
    assert _run_fields(with_usage, None)["usage"] == usage
    assert _run_fields(without, None)["usage"] is None


# -- sweeps

SWEPT = "jprevc/listing-watch"


@pytest.mark.parametrize(("name", "parsed"), [
    ("sweep (jprevc/listing-watch)", ("sweep", SWEPT)),
    ("factory / sweep / sweep (jprevc/listing-watch)", ("sweep", SWEPT)),
    ("factory / security-sweep / security-sweep (jprevc/listing-watch)", ("security-sweep", SWEPT)),
    ("factory / sweep / route", None),
    ("sweep (12)", None),
])
def test_parse_job_reads_a_sweeps_swept_repo(name: str, parsed: tuple[str, str] | None) -> None:
    assert parse_job(name) == parsed


@pytest.mark.parametrize(("workflow_repo", "kind"), [(APP_REPO, "sweep"), (BOARD, "security-sweep")])
def test_a_sweep_run_is_credited_to_the_swept_repo_with_its_artifact(fake: FakeGitHub, workflow_repo: str, kind: str) -> None:
    run_id, artifact_id = 7001, 7002
    job = {"name": f"factory / {kind} / {kind} ({SWEPT})", "status": "completed", "conclusion": "success",
           "html_url": f"https://github.com/{workflow_repo}/actions/runs/{run_id}/job/1",
           "started_at": "2026-12-11T17:00:00Z", "completed_at": "2026-12-11T17:05:00Z"}
    fake.route(f"/repos/{workflow_repo}/actions/runs?status=completed", {"workflow_runs": [{"id": run_id, "name": "factory", "updated_at": "2026-12-11T17:05:00Z"}]})
    fake.route(f"/repos/{workflow_repo}/actions/runs/{run_id}/jobs", {"jobs": [job]})
    fake.route(f"/repos/{workflow_repo}/actions/artifacts", {"artifacts": [
        {"id": artifact_id, "name": f"factory-metrics-{kind}-listing-watch", "expired": False, "workflow_run": {"id": run_id}}]})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("factory-metrics.json", json.dumps({"result": "pitched" if kind == "sweep" else "filed", "turns": 7, "duration_ms": 300000, "cost_estimate_usd": 1.25}))
    fake.zips[f"/repos/{workflow_repo}/actions/artifacts/{artifact_id}/zip"] = buf.getvalue()
    collect(fake)
    swept = Run.objects.get(run_id=run_id)
    assert (swept.repo, swept.kind, swept.work_item, swept.cost_usd, swept.turns) == (SWEPT, kind, None, 1.25, 7)
    assert swept.result == ("pitched" if kind == "sweep" else "filed")
