from datetime import datetime, timedelta
from typing import Any

import pytest
from django.utils import timezone

from core.models import Deploy, Event, Run, WorkItem
from core.pipeline import (
    COLUMNS,
    STAGES,
    Row,
    column_of,
    derive,
    kanban,
    left_today,
    pipeline,
)

pytestmark = pytest.mark.django_db
REPO = "o/app"
BOARD = "o/factory-board"
NOW = timezone.now()
CFG: dict[str, Any] = {"board": BOARD, "apps": [{"name": "app", "repo": REPO, "deploy": "x"}, {"name": "plain", "repo": "o/plain"}]}
DEPLOYED = {REPO: "app"}


def origin(number: int = 1, labels: list[str] | None = None, kind: str = "issue", repo: str = REPO, state: str = "open",
           closed_at: datetime | None = None) -> WorkItem:
    return WorkItem.objects.create(closed_at=closed_at, kind=kind, repo=repo, number=number, title=f"t{number}", url=f"https://x/{number}",
                                   labels=labels or [], state=state, created_at=NOW - timedelta(hours=5), updated_at=NOW - timedelta(hours=4))


def agent_pr(of: WorkItem, number: int = 100, **fields: Any) -> WorkItem:
    return WorkItem.objects.create(kind="agent_pr", repo=REPO, number=number, title="pr", url="https://x/pr", origin_repo=of.repo,
                                   origin_number=of.number, **{"state": "open", "created_at": NOW - timedelta(hours=2), **fields})


def run(item: WorkItem, kind: str, status: str = "in_progress", minutes: int = 4, job: str = "") -> Run:
    return Run.objects.create(repo=item.repo, run_id=item.number * 1000 + minutes, job=job or f"{kind} ({item.number})", kind=kind,
                              work_item=item, status=status, started_at=NOW - timedelta(minutes=minutes))


def stage(o: WorkItem, pr: WorkItem | None = None, runs: list[Run] | None = None, events: list[Event] | None = None) -> Row:
    row = derive(o, pr, runs or [], events or [], DEPLOYED, NOW)
    assert row is not None
    return row


@pytest.mark.parametrize(("labels", "want"), [
    (["needs-triage"], "triage"),
    (["ready-for-agent"], "queued"),
    (["agent-working"], "implementing"),
])
def test_an_issue_without_a_pr_is_at_the_stage_its_label_names(labels: list[str], want: str) -> None:
    assert stage(origin(labels=labels)).stage == want


def test_a_triage_run_in_flight_is_triage_even_when_ready() -> None:
    o = origin(labels=["ready-for-agent"])
    row = stage(o, runs=[run(o, "triage")])
    assert (row.stage, row.running, row.job) == ("triage", True, "triage run · 4 min")


def test_an_implement_run_in_flight_is_implementing_though_queued() -> None:
    o = origin(labels=["ready-for-agent"])
    row = stage(o, runs=[run(o, "implement")])
    assert (row.stage, row.running, row.job) == ("implementing", True, "implement run · 4 min")


def test_a_finished_run_does_not_count_as_in_flight() -> None:
    o = origin(labels=["ready-for-agent"])
    assert stage(o, runs=[run(o, "implement", status="completed")]).stage == "queued"


@pytest.mark.parametrize(("fields", "want"), [
    ({"ci_state": ""}, "PR open"),
    ({"ci_state": "pending"}, "CI"),
    ({"ci_state": "red"}, "CI"),
    ({"ci_state": "green"}, "review"),
])
def test_an_open_pr_is_at_the_stage_its_ci_names(fields: dict[str, Any], want: str) -> None:
    o = origin(labels=["agent-working"])
    assert stage(o, agent_pr(o, **fields)).stage == want


def test_a_steward_run_in_flight_is_steward_with_its_round() -> None:
    o = origin()
    pr = agent_pr(o, ci_state="red")
    done = run(pr, "steward", status="completed", minutes=60, job="steward (100, ci, b)")
    now = run(pr, "steward", minutes=3, job="steward (100, x, b)")
    row = stage(o, pr, runs=[done, now])
    assert (row.stage, row.job, row.running) == ("steward", "steward round 2 · 3 min", True)


def test_time_at_a_stage_comes_from_where_the_stage_started() -> None:
    o = origin(labels=["ready-for-agent"])
    queued = Event(kind="labeled", detail="ready-for-agent", at=NOW - timedelta(minutes=10))
    assert stage(o, events=[queued]).since == queued.at
    started, completed = NOW - timedelta(minutes=50), NOW - timedelta(minutes=20)
    assert stage(o, agent_pr(o, ci_state="pending", ci_started_at=started)).since == started
    assert stage(o, agent_pr(o, number=101, ci_state="green", ci_started_at=started, ci_completed_at=completed)).since == completed


def test_a_merged_pr_is_merged_then_deployed() -> None:
    o = origin(state="closed")
    pr = agent_pr(o, state="merged", closed_at=NOW - timedelta(hours=1))
    assert stage(o, pr).stage == "merged"
    at = NOW - timedelta(minutes=5)
    Deploy.objects.create(at=at, app="app", sha="abc", result="deployed")
    row = stage(o, pr)
    assert (row.stage, row.since) == ("deployed", at)


def test_a_repo_without_autodeploy_ends_at_merged() -> None:
    o = origin(repo="o/plain", state="closed")
    pr = WorkItem.objects.create(kind="agent_pr", repo="o/plain", number=5, state="merged", origin_repo="o/plain", origin_number=1,
                                 closed_at=NOW - timedelta(hours=1))
    Deploy.objects.create(at=NOW, app="plain", sha="abc", result="deployed")
    assert stage(o, pr).stage == "merged"


@pytest.mark.parametrize("kind", ["incident", "retro"])
def test_incidents_and_retros_start_at_implementing(kind: str) -> None:
    assert stage(origin(kind=kind, repo=BOARD)).stage == "implementing"


def test_a_report_shows_as_implementing_only_while_its_audit_runs() -> None:
    report = origin(kind="report", repo=BOARD)
    assert derive(report, None, [], [], DEPLOYED, NOW) is None
    assert stage(report, runs=[run(report, "audit")]).stage == "implementing"


def test_later_takes_the_item_off_the_pipeline() -> None:
    o = origin(labels=["ready-for-agent", "later"])
    assert derive(o, None, [], [], DEPLOYED, NOW) is None
    assert derive(o, agent_pr(o), [], [], DEPLOYED, NOW) is None


def test_a_closed_origin_with_no_pr_is_off_the_pipeline() -> None:
    assert derive(origin(labels=["ready-for-agent"], state="closed"), None, [], [], DEPLOYED, NOW) is None


@pytest.mark.parametrize(("label", "why"), [
    ("needs-info", "Needs your answer"),
    ("needs-grilling", "Needs grilling"),
    ("ready-for-human", "Yours to build"),
])
def test_a_label_that_asks_the_owner_flags_the_current_stage(label: str, why: str) -> None:
    asked = Event(kind="labeled", detail=label, at=NOW - timedelta(hours=3))
    row = stage(origin(labels=["needs-triage", label]), events=[asked])
    assert (row.stage, row.waiting, row.waiting_since) == ("triage", why, asked.at)


def test_an_issue_that_only_asks_for_info_stays_at_triage() -> None:
    row = stage(origin(labels=["needs-info"]))
    assert (row.stage, row.waiting) == ("triage", "Needs your answer")


def test_a_conflict_is_the_stewards_not_yours() -> None:
    o = origin()
    row = stage(o, agent_pr(o, ci_state="green", conflict=True))
    assert (row.stage, row.waiting, row.job) == ("review", "", "merge conflict, waiting for a steward round")


def test_a_conflict_the_steward_gave_up_on_is_yours() -> None:
    o = origin()
    row = stage(o, agent_pr(o, ci_state="green", conflict=True, labels=["ready-for-human"]))
    assert row.waiting == "Yours to build"


def test_a_queued_item_the_factory_has_not_started_waits_on_you() -> None:
    o = origin(labels=["ready-for-agent"])
    fresh = Event(kind="labeled", detail="ready-for-agent", at=NOW - timedelta(minutes=5))
    old = Event(kind="labeled", detail="ready-for-agent", at=NOW - timedelta(hours=2))
    assert stage(o, events=[fresh]).waiting == ""
    assert stage(o, events=[old]).waiting == "Not started"


def test_pipeline_lists_open_origins_with_their_pr_and_leaves_out_parked_and_done() -> None:
    a = origin(1, ["agent-working"])
    agent_pr(a, ci_state="green")
    origin(2, ["ready-for-agent", "later"])
    done = origin(3, state="closed")
    agent_pr(done, number=103, state="merged", closed_at=NOW)
    origin(4, repo="o/plain", labels=["ready-for-agent"])
    merged = origin(5, repo="o/plain", state="closed")
    WorkItem.objects.create(kind="agent_pr", repo="o/plain", number=6, state="merged", origin_repo="o/plain", origin_number=merged.number)
    rows = pipeline(CFG, NOW)
    assert [(r.origin.number, r.stage, r.app) for r in rows] == [(1, "review", "app"), (3, "merged", "app"), (4, "queued", "plain"), (5, "merged", "plain")]


def test_every_stage_maps_to_one_column() -> None:
    assert [column_of(st) for st in STAGES] == [0, 0, 0, 1, 2, 2, 2, 2, 3, 3]
    assert [name for name, _ in COLUMNS] == ["Not started", "Building", "On the PR", "Shipped"]


def other_pr(number: int = 200, repo: str = REPO, **fields: Any) -> WorkItem:
    return WorkItem.objects.create(kind="other_pr", repo=repo, number=number, title="hand-made", url=f"https://x/pull/{number}", branch="fix",
                                   **{"state": "open", "created_at": NOW - timedelta(hours=1), **fields})


@pytest.mark.parametrize(("fields", "stage", "job"), [
    ({}, "PR open", "waiting for CI to report"),
    ({"ci_state": "pending"}, "CI", "CI running"),
    ({"ci_state": "red"}, "CI", "CI red"),
    ({"ci_state": "green"}, "review", "waiting for your review"),
])
def test_an_other_pr_is_a_card_of_its_own_at_its_prs_stage(fields: dict[str, Any], stage: str, job: str) -> None:
    other_pr(**fields)
    (row,) = pipeline(CFG, NOW)
    assert (row.other, row.origin.number, row.pr and row.pr.number, row.stage, row.job, row.app) == (True, 200, 200, stage, job, "app")
    assert row.entered is None  # it was never in Building, so it leaves no ghost there


def test_an_other_pr_is_shipped_for_24_h_after_its_end_stage_and_a_closed_one_is_gone() -> None:
    other_pr(201, state="merged", closed_at=NOW - timedelta(hours=3))
    other_pr(202, repo="o/plain", state="merged", closed_at=NOW - timedelta(hours=30))
    Deploy.objects.create(at=NOW - timedelta(hours=2), app="app", sha="s", result="deployed")
    other_pr(203, state="closed", closed_at=NOW - timedelta(hours=1))
    assert [(r.origin.number, r.stage) for r in pipeline(CFG, NOW)] == [(201, "deployed")]


def test_kanban_counts_the_cards_that_need_you_per_app() -> None:
    for number, hours in ((1, 1), (2, 9)):
        o = origin(number, ["needs-info"])
        Event.objects.create(work_item=o, source_id=f"e{number}", kind="labeled", detail="needs-info", at=NOW - timedelta(hours=hours))
    origin(3, ["agent-working"])
    (k,) = kanban(pipeline(CFG, NOW), CFG, NOW)
    assert k.app == "app" and k.needs_you == 2 and [len(c) for c in k.cells] == [2, 1, 0, 0]


def test_in_flight_runs_come_from_the_origin_and_its_pr() -> None:
    o = origin(labels=["agent-working"])
    pr = agent_pr(o, ci_state="green")
    run(pr, "steward")
    row = pipeline(CFG, NOW)[0]
    assert row.stage == "steward"
    assert isinstance(row.since, datetime)


def plain_merge(number: int, hours: float) -> WorkItem:
    o = origin(number, repo="o/plain", state="closed")
    WorkItem.objects.create(kind="agent_pr", repo="o/plain", number=number + 100, state="merged", origin_repo="o/plain", origin_number=number,
                            closed_at=NOW - timedelta(hours=hours))
    return o


def test_a_merged_card_with_no_autodeploy_is_shown_at_23_h_and_gone_at_25_h() -> None:
    plain_merge(1, 23)
    plain_merge(2, 25)
    assert [(r.origin.number, r.stage) for r in pipeline(CFG, NOW)] == [(1, "merged")]


def test_a_deployed_card_is_shown_at_23_h_and_gone_at_25_h() -> None:
    for number, hours in ((1, 23), (2, 25)):
        o = origin(number, state="closed")
        agent_pr(o, number=100 + number, state="merged", closed_at=NOW - timedelta(hours=hours + 1))
        Deploy.objects.create(at=NOW - timedelta(hours=hours), app="app", sha=f"s{number}", result="deployed")
    rows = pipeline(CFG, NOW)
    assert [(r.origin.number, r.stage) for r in rows] == [(1, "deployed")]
    assert rows[0].job == ""
    assert rows[0].leaves is not None


def test_a_merge_waiting_for_autodeploy_stays_after_48_h() -> None:
    o = origin(state="closed")
    agent_pr(o, state="merged", closed_at=NOW - timedelta(hours=60))
    (row,) = pipeline(CFG, NOW)
    assert (row.stage, row.job, row.done) == ("merged", "waiting for autodeploy", False)


def test_left_today_names_origins_closed_since_midnight_with_no_merged_pr() -> None:
    midnight = timezone.localtime(NOW).replace(hour=0, minute=0, second=0, microsecond=0)
    bare = origin(1, state="closed", closed_at=midnight + timedelta(seconds=1))
    unmerged = origin(2, state="closed", closed_at=midnight + timedelta(seconds=1))
    agent_pr(unmerged, number=102, state="closed")
    origin(3, state="closed", closed_at=midnight - timedelta(seconds=1))
    merged = origin(4, state="closed", closed_at=midnight + timedelta(seconds=1))
    agent_pr(merged, number=104, state="merged", closed_at=midnight + timedelta(seconds=1))
    held = origin(5, state="closed", closed_at=midnight + timedelta(seconds=1))
    agent_pr(held, number=105)
    origin(6, closed_at=None)
    assert sorted(i.number for i in left_today(NOW)) == [bare.number, unmerged.number]


def test_an_origin_closed_by_hand_with_an_open_pr_is_still_a_card() -> None:
    o = origin(state="closed")
    agent_pr(o, ci_state="green")
    (row,) = pipeline(CFG, NOW)
    assert (row.origin.number, row.stage) == (1, "review")


def ghosts_of(cell: int) -> list[str]:
    return [g.row.origin.title for k in kanban(pipeline(CFG, NOW), CFG, NOW) for g in k.ghosts[cell]]


def into_building(minutes: int) -> None:
    run(origin(1, ["agent-working"]), "implement", minutes=minutes)


def into_pr(minutes: int) -> None:
    agent_pr(origin(1, ["agent-working"]), ci_state="green", created_at=NOW - timedelta(minutes=minutes))


def into_shipped(minutes: int) -> None:
    o = origin(1, repo="o/plain", state="closed")
    WorkItem.objects.create(kind="agent_pr", repo="o/plain", number=101, state="merged", origin_repo=o.repo, origin_number=1,
                            closed_at=NOW - timedelta(minutes=minutes))


@pytest.mark.parametrize(("move", "cell"), [(into_building, 0), (into_pr, 1), (into_shipped, 2)])
def test_a_forward_move_leaves_a_ghost_for_5_min(move: Any, cell: int) -> None:
    move(4)
    assert ghosts_of(cell) == ["t1"]


@pytest.mark.parametrize(("move", "cell"), [(into_building, 0), (into_pr, 1), (into_shipped, 2)])
def test_the_ghost_is_gone_at_6_min(move: Any, cell: int) -> None:
    move(6)
    assert ghosts_of(cell) == []


def test_a_card_that_asked_the_owner_leaves_no_ghost() -> None:
    o = origin(1, ["needs-info"])
    run(o, "implement", status="completed", minutes=2)
    assert [g for k in kanban(pipeline(CFG, NOW), CFG, NOW) for c in k.ghosts for g in c] == []


def test_a_pr_closed_unmerged_leaves_no_ghost_in_the_column_it_returns_to() -> None:
    o = origin(1, ["agent-working"])
    agent_pr(o, state="closed", closed_at=NOW - timedelta(minutes=3))
    run(o, "implement", minutes=1)
    assert [g for k in kanban(pipeline(CFG, NOW), CFG, NOW) for c in k.ghosts for g in c] == []


def test_an_incident_that_starts_in_building_leaves_no_ghost() -> None:
    run(origin(1, ["agent-working"], kind="incident"), "implement", minutes=1)
    assert ghosts_of(0) == []


def test_a_stage_change_within_on_the_pr_leaves_no_ghost() -> None:
    o = origin(1, ["agent-working"])
    pr = agent_pr(o, ci_state="green", created_at=NOW - timedelta(hours=1))
    run(pr, "steward", minutes=1)
    assert [g for k in kanban(pipeline(CFG, NOW), CFG, NOW) for c in k.ghosts for g in c] == []


def test_a_move_whose_moment_is_unknown_leaves_no_ghost() -> None:
    o = origin(1, ["agent-working"])
    agent_pr(o, ci_state="green", created_at=None)
    assert ghosts_of(1) == []


def test_a_two_column_jump_leaves_one_ghost_in_the_previous_column() -> None:
    o = origin(1, state="closed")
    agent_pr(o, state="merged", closed_at=NOW - timedelta(minutes=2), created_at=NOW - timedelta(minutes=3))
    run(o, "implement", status="completed", minutes=3)
    assert [ghosts_of(c) for c in range(3)] == [[], [], ["t1"]]


def plain_cells() -> list[list[WorkItem]]:
    (k,) = [k for k in kanban(pipeline(CFG, NOW), CFG, NOW) if k.app == "plain"]
    return [[r.origin for r in c] for c in k.cells]


def test_shipped_lists_the_card_that_reached_its_end_stage_last_first() -> None:
    for number, hours in [(1, 10), (2, 2), (3, 20)]:
        plain_merge(number, hours)
    assert [o.number for o in plain_cells()[3]] == [2, 1, 3]


def test_a_cell_folds_after_six_cards_and_waiting_cards_never_fold() -> None:
    for number in range(1, 9):
        plain_merge(number, number)
    (k,) = kanban(pipeline(CFG, NOW), CFG, NOW)
    assert k.shown == [6, 6, 6, 6] and len(k.cells[3]) == 8

    for number in range(20, 29):  # nine items queued long enough to need the Owner
        WorkItem.objects.create(kind="issue", repo="o/plain", number=number, title="q", url="https://x/q", labels=["ready-for-agent"],
                                created_at=NOW - timedelta(hours=5), updated_at=NOW - timedelta(hours=5))
    (k,) = kanban(pipeline(CFG, NOW), CFG, NOW)
    assert k.shown[0] == 9 and len(k.cells[0]) == 9


# -- Security findings


SEC_CFG: dict[str, Any] = {**CFG, "apps": [*CFG["apps"], {"name": "listing-watch", "repo": "o/listing-watch"}]}


def finding(number: int = 7, labels: list[str] | None = None, state: str = "open") -> WorkItem:
    return origin(number, labels or ["security", "app:listing-watch", "severity:high"], kind="security", repo=BOARD, state=state)


def test_a_security_finding_waits_in_not_started_for_the_owner_under_its_app() -> None:
    finding()
    [row] = pipeline(SEC_CFG, NOW)
    assert (row.app, row.kind, row.severity, row.waiting, column_of(row.stage)) == ("listing-watch", "security", "high", "Needs your decision", 0)
    [krow] = kanban([row], SEC_CFG, NOW)
    assert (krow.app, krow.needs_you, len(krow.cells[0])) == ("listing-watch", 1, 1)


def test_a_security_finding_with_incident_added_still_waits_for_the_owner() -> None:
    f = finding(labels=["security", "incident", "app:listing-watch"])
    assert stage(f).waiting == "Needs your decision"


def test_a_security_finding_with_an_agent_pr_moves_on_like_an_incident() -> None:
    finding()
    WorkItem.objects.create(kind="agent_pr", repo="o/listing-watch", number=9, url="https://x/9", state="open", origin_repo=BOARD,
                            origin_number=7, ci_state="green", created_at=NOW - timedelta(hours=1), branch="agent/incident-7")
    [row] = pipeline(SEC_CFG, NOW)
    assert row.pr is not None
    assert (row.app, row.stage, row.pr.number, row.waiting) == ("listing-watch", "review", 9, "")


def test_a_closed_security_finding_leaves_the_kanban() -> None:
    finding(state="closed")
    assert pipeline(SEC_CFG, NOW) == []


def test_an_unconfigured_app_label_still_gets_its_own_row() -> None:
    finding(labels=["security", "app:elsewhere"])
    [krow] = kanban(pipeline(SEC_CFG, NOW), SEC_CFG, NOW)
    assert krow.app == "elsewhere"


def test_an_undecided_pitch_is_a_card_that_needs_the_owner() -> None:
    row = derive(origin(kind="pitch", labels=["pitch", "naming"]), None, [], [], DEPLOYED, NOW)
    assert row is not None
    assert (row.stage, row.waiting, row.pitch_kind) == ("pitched", "Needs your decision", "naming")
    assert column_of(row.stage) == 0


@pytest.mark.parametrize(("label", "want"), [("needs-triage", "triage"), ("ready-for-agent", "queued")])
def test_a_decided_pitch_moves_on_and_keeps_its_badge(label: str, want: str) -> None:
    row = derive(origin(kind="pitch", labels=["pitch", "naming", label]), None, [], [], DEPLOYED, NOW)
    assert row is not None
    assert (row.stage, row.pitch_kind) == (want, "naming")


def test_a_parked_or_closed_pitch_leaves_the_kanban() -> None:
    assert derive(origin(kind="pitch", labels=["pitch", "later"]), None, [], [], DEPLOYED, NOW) is None
    assert derive(origin(2, kind="pitch", labels=["pitch"], state="closed"), None, [], [], DEPLOYED, NOW) is None
