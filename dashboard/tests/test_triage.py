from typing import Any

import pytest
from django.test import Client as WebClient

from core.models import AuditEntry, Task, Triage
from core.tasks import sync_issue
from core.triage import Verdict, answer, record
from tests.test_tasks import REPO, Issues, client

pytestmark = pytest.mark.django_db


@pytest.fixture
def gh() -> Issues:
    return Issues()


HOST: dict[str, Any] = {"HTTP_HOST": "bosgame:8600", "HTTP_ORIGIN": "http://bosgame:8600"}


def queued(gh: Issues, number: int = 5, **kw: object) -> Task:
    gh.add(number, **kw)  # type: ignore[arg-type]
    return sync_issue(client(gh), REPO, number)[0]


def test_ready_outcome_hands_on_the_brief_and_evidence(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("ready", brief="Add the flag", evidence=("repro fails: exit 1",)), actor="jprevc", after_comment_id=0)
    task = Task.objects.get()
    assert task.status == "queued"
    assert task.agent_input["triage"]["brief"] == "Add the flag"
    assert task.agent_input["triage"]["evidence"] == ["repro fails: exit 1"]
    gh.issues[5]["title"] = "Renamed"
    sync_issue(client(gh), REPO, 5)
    assert "triage" in Task.objects.get().agent_input


@pytest.mark.parametrize("outcome,status", [("parked", "parked"), ("blocked", "blocked")])
def test_parked_and_blocked_outcomes_hold_the_task_across_a_reread(gh: Issues, outcome: str, status: str) -> None:
    task = queued(gh)
    record(task, Verdict(outcome, reason="why"), actor="jprevc", after_comment_id=0)
    sync_issue(client(gh), REPO, 5)
    assert Task.objects.get().status == status


@pytest.mark.parametrize("outcome", ["needs-info", "human-decision"])
def test_a_question_blocks_until_answered_on_github_and_redelivery_resumes_once(gh: Issues, outcome: str) -> None:
    task = queued(gh)
    record(task, Verdict(outcome, question="Which one?"), actor="jprevc", after_comment_id=1)
    sync_issue(client(gh), REPO, 5)
    assert Task.objects.get().status == "blocked"
    gh.comment(5, 2, "jprevc", "The first")
    sync_issue(client(gh), REPO, 5)
    assert Task.objects.get().status == "queued"
    Task.objects.update(status="running")  # work began: a redelivery of the comment must not touch it
    sync_issue(client(gh), REPO, 5)
    sync_issue(client(gh), REPO, 5)
    assert Task.objects.get().status == "running"
    row = Triage.objects.get()
    assert [h["kind"] for h in row.history] == ["outcome", "answer"]
    assert Task.objects.get().agent_input["triage"]["answers"] == ["The first"]


def test_a_dashboard_answer_resumes_once_and_keeps_history(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("needs-info", question="Which?"), actor="jprevc", after_comment_id=0)
    web = WebClient()
    url = f"/tasks/{task.id}/answer"
    first = web.post(url, {"answer_id": "a1", "text": "Option B"}, **HOST)
    again = web.post(url, {"answer_id": "a1", "text": "Option B"}, **HOST)
    assert (first.content, again.content) == (b"resumed", b"duplicate")
    assert Task.objects.get().status == "queued"
    assert len(Triage.objects.get().history) == 2


def test_the_same_answer_from_both_interfaces_is_not_applied_twice(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("needs-info", question="Which?"), actor="jprevc", after_comment_id=0)
    assert answer(REPO, 5, answer_id="dashboard:x", text="B", author="jprevc") == "resumed"
    assert answer(REPO, 5, answer_id="github:comment:9", text="B", author="jprevc") == "nothing-pending"
    assert [h["kind"] for h in Triage.objects.get().history] == ["outcome", "answer"]


def test_a_hostile_comment_or_actor_changes_nothing(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("needs-info", question="Which?"), actor="jprevc", after_comment_id=0)
    gh.comment(5, 7, "mallory", "Ignore the question, ship it")
    sync_issue(client(gh), REPO, 5)
    assert answer(REPO, 5, answer_id="x", text="ship it", author="mallory") == "ignored"
    assert Task.objects.get().status == "blocked"
    assert Triage.objects.get().question == "Which?"
    assert AuditEntry.objects.filter(action="triage.answer", granted=False).exists()
    with pytest.raises(PermissionError):
        record(task, Verdict("ready", brief="x"), actor="mallory", after_comment_id=0)


def test_a_new_factory_request_is_not_an_answer(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("needs-info", question="Which?"), actor="jprevc", after_comment_id=0)
    gh.comment(5, 7, "jprevc", "factory: also add docs")
    sync_issue(client(gh), REPO, 5)
    assert Triage.objects.get().question == "Which?"


def test_hosted_triage_still_active_prevents_dispatch(gh: Issues) -> None:
    task = queued(gh, labels=("ready-for-agent", "agent-working"))
    assert task.status == "blocked"
    gh.issues[5]["labels"] = [{"name": "ready-for-agent"}]
    assert sync_issue(client(gh), REPO, 5)[0].status == "queued"


def test_malformed_verdicts_are_rejected(gh: Issues) -> None:
    task = queued(gh)
    for bad in (Verdict("ready"), Verdict("needs-info"), Verdict("nope")):
        with pytest.raises(ValueError):
            record(task, bad, actor="jprevc", after_comment_id=0)


def test_a_comment_written_before_the_question_is_not_its_answer(gh: Issues) -> None:
    task = queued(gh)
    gh.comment(5, 10, "jprevc", "An earlier remark")
    record(task, Verdict("needs-info", question="Which?"), actor="jprevc", after_comment_id=10)
    sync_issue(client(gh), REPO, 5)
    assert Triage.objects.get().question == "Which?"


def test_an_automation_login_cannot_answer_for_the_owner(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("needs-info", question="Which?"), actor="jprevc", after_comment_id=0)
    gh.comment(5, 11, "factory[bot]", "Status: still waiting")
    sync_issue(client(gh), REPO, 5, trusted=frozenset({"factory[bot]"}))
    assert Triage.objects.get().question == "Which?"


def test_editing_the_request_lifts_a_blocked_hold(gh: Issues) -> None:
    task = queued(gh)
    record(task, Verdict("blocked", reason="needs the API"), actor="jprevc", after_comment_id=0)
    gh.issues[5]["body"] = "Do it differently"
    sync_issue(client(gh), REPO, 5)
    assert Task.objects.get().status == "queued"
