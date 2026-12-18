from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from core import delegation, policy, scheduler, sessions, worker
from core.models import (
    AgentSession,
    AuditEntry,
    CapacityAttempt,
    CapacitySample,
    DisplaySettings,
    SettingsVersion,
    Task,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def started_workers(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    started: list[int] = []

    def start(task: Task) -> str:
        started.append(task.pk)
        return f"{task.pk}:1"

    monkeypatch.setattr(worker, "start", start)
    monkeypatch.setattr(worker, "is_alive", lambda ref: True)
    monkeypatch.setattr(worker, "stop", lambda ref: None)
    attempt = CapacityAttempt.objects.create(provider="claude", at=timezone.now(), ok=True, source="probe", probe=False)
    for window in ("five_hour", "seven_day"):
        CapacitySample.objects.create(attempt=attempt, provider="claude", window=window, observed_at=timezone.now(), remaining=0.9, source="probe")
    return started


def running_parent() -> Task:
    Task.objects.create(repo="jprevc/app", number=1, request_id="issue", title="Issue 1")
    task = scheduler.tick("s")
    assert task is not None
    return task


def session_on(task: Task, name: str = "s1", **kw: str) -> AgentSession:
    return sessions.register(name, provider="claude", repo=task.repo, task_id=task.pk, **kw)[0]


def test_delegating_creates_a_supporting_child_inside_the_parents_authority() -> None:
    parent = running_parent()
    child = delegation.delegate(session_on(parent), role="research", ask="how does the cache expire?")
    assert (child.parent_id, child.requested_by, child.repo, child.status) == (parent.pk, "s1", parent.repo, Task.Status.QUEUED)
    assert set(policy.resolve(child).permissions) <= set(policy.resolve(parent).permissions)
    assert AuditEntry.objects.filter(action="request_child_task", granted=True, task_id=child.pk).exists()


def test_supporting_work_is_always_automatic_even_when_a_layer_says_fixed() -> None:
    parent = running_parent()
    child = delegation.delegate(session_on(parent), role="review", ask="check the diff")
    SettingsVersion.objects.create(scope="task", scope_key=str(child.pk), values={"mode": "fixed"}, actor="owner")
    settings = policy.resolve(child)
    assert (settings.mode, settings.sources["mode"]) == ("automatic", "supporting")
    assert policy.resolve(parent).mode == "automatic"
    SettingsVersion.objects.create(scope="task", scope_key=str(parent.pk), values={"mode": "fixed"}, actor="owner")
    assert policy.resolve(parent).mode == "fixed"


@pytest.mark.parametrize(("role", "why"), [("implementation", "only supporting roles"), ("planning", "only supporting roles"), ("wizard", "unknown role")])
def test_only_supporting_roles_can_be_delegated(role: str, why: str) -> None:
    parent = running_parent()
    with pytest.raises(delegation.Refused, match=why):
        delegation.delegate(session_on(parent), role=role, ask="x")
    assert AuditEntry.objects.filter(action="request_child_task", granted=False).exists()


def test_a_session_without_a_task_and_a_spent_budget_are_refused() -> None:
    parent = running_parent()
    loose = sessions.register("loose", provider="claude", repo="jprevc/app")[0]
    with pytest.raises(delegation.Refused, match="no Task"):
        delegation.delegate(loose, role="research", ask="x")
    session = session_on(parent)
    for _ in range(policy.resolve(parent).budget_runs):
        delegation.delegate(session, role="research", ask="x")
    with pytest.raises(delegation.Refused, match="budget"):
        delegation.delegate(session, role="research", ask="x")


def test_a_child_can_wait_only_on_the_parents_own_children() -> None:
    parent = running_parent()
    other = Task.objects.create(repo="jprevc/app", number=2, request_id="issue")
    with pytest.raises(delegation.Refused, match="other children"):
        delegation.delegate(session_on(parent), role="research", ask="x", needs=[other.pk])


def test_one_slot_is_enough_when_the_waiting_parent_yields_it(started_workers: list[int]) -> None:
    assert DisplaySettings.objects.get_or_create(pk=1)[0].execution_slots == 1
    parent = running_parent()
    child = delegation.delegate(session_on(parent), role="research", ask="look into it")
    assert scheduler.tick("s") is None and Task.objects.get(pk=child.pk).status == Task.Status.QUEUED  # the parent still holds the only slot
    assert delegation.yield_slot(parent.pk)
    started = scheduler.tick("s")
    assert started is not None and started.pk == child.pk and started_workers == [parent.pk, child.pk]
    assert not delegation.reclaim_slot(parent.pk)  # the child holds the slot until it finishes
    scheduler.complete(child.pk, result="the cache expires after 5 minutes")
    assert delegation.reclaim_slot(parent.pk)
    parent.refresh_from_db()
    assert (parent.status, parent.yielded) == (Task.Status.RUNNING, False)
    assert Task.objects.get(pk=child.pk).result == "the cache expires after 5 minutes"


def test_a_parent_with_no_open_child_keeps_its_slot() -> None:
    parent = running_parent()
    assert not delegation.yield_slot(parent.pk)
    assert not Task.objects.get(pk=parent.pk).yielded


def test_a_child_waits_for_its_dependency_and_inherits_its_failure() -> None:
    DisplaySettings.objects.create(execution_slots=3)
    parent = running_parent()
    session = session_on(parent)
    first = delegation.delegate(session, role="research", ask="first")
    second = delegation.delegate(session, role="review", ask="second", needs=[first.pk])
    started = scheduler.tick("s")
    assert started is not None and started.pk == first.pk
    assert scheduler.tick("s") is None  # the second is not offered until the first is done
    scheduler.fail(first.pk, reason="the tests would not run")
    second.refresh_from_db()
    assert second.status == Task.Status.CANCELLED and "did not finish" in second.reason
    results = {t.pk: t.result for t in delegation.collect(session)}
    assert results[first.pk] == "failed: the tests would not run"
    assert results[second.pk].startswith("cancelled:")


def test_a_dependency_that_completes_releases_its_dependent() -> None:
    DisplaySettings.objects.create(execution_slots=3)
    parent = running_parent()
    session = session_on(parent)
    first = delegation.delegate(session, role="research", ask="first")
    second = delegation.delegate(session, role="research", ask="second", needs=[first.pk])
    assert scheduler.tick("s").pk == first.pk  # type: ignore[union-attr]
    scheduler.complete(first.pk, result="done first")
    assert scheduler.tick("s").pk == second.pk  # type: ignore[union-attr]


def test_the_result_reaches_the_successor_once_after_the_requesting_session_closed() -> None:
    DisplaySettings.objects.create(execution_slots=3)
    parent = running_parent()
    old = session_on(parent, "old")
    child = delegation.delegate(old, role="research", ask="find it")
    sessions.end(old)  # the session is closed before the work completes
    assert scheduler.tick("s").pk == child.pk  # type: ignore[union-attr]
    assert delegation.collect(session_on(parent, "stranger")) == []  # nobody else receives it
    scheduler.complete(child.pk, result="found it")
    new = session_on(parent, "new", continues="old")
    assert [t.result for t in delegation.collect(new)] == ["found it"]
    assert delegation.collect(new) == [] and delegation.collect(old) == []
    row = Task.objects.get(pk=child.pk)
    assert (row.delivered_to, row.delivered_at is not None) == ("new", True)


def test_a_cancelled_child_delivers_its_cancellation_and_a_cancelled_parent_cancels_its_children() -> None:
    DisplaySettings.objects.create(execution_slots=3)
    parent = running_parent()
    session = session_on(parent)
    child = delegation.delegate(session, role="research", ask="x")
    other = delegation.delegate(session, role="research", ask="y")
    assert delegation.collect(session) == []  # nothing is delivered while work is open
    scheduler.cancel(child.pk, reason="No longer needed.")
    assert [t.result for t in delegation.collect(session)] == ["cancelled: No longer needed."]
    scheduler.cancel(parent.pk)
    other.refresh_from_db()
    assert other.status == Task.Status.CANCELLED and other.result.startswith("cancelled: ")
    assert [t.pk for t in delegation.collect(session)] == [other.pk]


def test_children_show_status_dependencies_and_delivery() -> None:
    parent = running_parent()
    session = session_on(parent)
    first = delegation.delegate(session, role="research", ask="a")
    second = delegation.delegate(session, role="review", ask="b", needs=[first.pk])
    listed = delegation.children(session)
    assert [(c.id, c.needs, c.delivered) for c in listed] == [(first.pk, (), False), (second.pk, (first.pk,), False)]


def test_work_nobody_delegated_keeps_no_result() -> None:
    parent = running_parent()
    scheduler.complete(parent.pk, note="Done.")
    assert Task.objects.get(pk=parent.pk).result == ""


def test_the_session_command_delegates_lists_and_collects(monkeypatch: pytest.MonkeyPatch) -> None:
    parent = running_parent()
    _, token = sessions.register("cli", provider="claude", repo=parent.repo, task_id=parent.pk)
    monkeypatch.setenv("FACTORY_SESSION_TOKEN", token)
    out = StringIO()
    call_command("session", "delegate", "cli", "research", "what is it?", stdout=out)
    child_id = int(out.getvalue().split()[1])
    with pytest.raises(CommandError, match="supporting"):
        call_command("session", "delegate", "cli", "implementation", "do it", stdout=StringIO())
    listing = StringIO()
    call_command("session", "children", "cli", stdout=listing)
    assert f"{child_id} research queued" in listing.getvalue()
    Task.objects.filter(pk=child_id).update(status=Task.Status.DONE)
    scheduler_result = Task.objects.filter(pk=child_id)
    scheduler_result.update(result="answer")
    got = StringIO()
    call_command("session", "collect", "cli", stdout=got)
    assert "answer" in got.getvalue()
    again = StringIO()
    call_command("session", "collect", "cli", stdout=again)
    assert again.getvalue() == ""


def test_only_a_closed_session_of_the_same_repository_and_task_can_be_continued() -> None:
    parent = running_parent()
    old = session_on(parent, "old")
    with pytest.raises(sessions.Denied):
        session_on(parent, "early", continues="old")  # the predecessor is still active
    sessions.end(old)
    other_task = Task.objects.create(repo="jprevc/app", number=2, request_id="issue", title="Issue 2")
    with pytest.raises(sessions.Denied):
        sessions.register("elsewhere", provider="claude", repo=parent.repo, task_id=other_task.pk, continues="old")
    with pytest.raises(sessions.Denied):
        sessions.register("foreign", provider="claude", repo="jprevc/other", task_id=parent.pk, continues="old")
    with pytest.raises(sessions.Denied):
        sessions.register("nowhere", provider="claude", repo=parent.repo, continues="old")
    with pytest.raises(sessions.Denied):
        sessions.register("ghost", provider="claude", repo=parent.repo, task_id=parent.pk, continues="missing")
    assert session_on(parent, "new", continues="old").continues == "old"


def test_an_unrelated_session_cannot_claim_a_completed_result_but_the_successor_collects_it_once() -> None:
    DisplaySettings.objects.create(execution_slots=3)
    parent = running_parent()
    old = session_on(parent, "old")
    child = delegation.delegate(old, role="research", ask="find it")
    sessions.end(old)
    scheduler.tick("s")
    scheduler.complete(child.pk, result="found it")
    other = Task.objects.create(repo="jprevc/app", number=2, request_id="issue", title="Issue 2")
    AgentSession.objects.create(session_id="thief", provider="claude", repo=parent.repo, task=other, continues="old", token_hash="x", last_activity_at=timezone.now())
    assert delegation.collect(AgentSession.objects.get(session_id="thief")) == []  # a forged chain is not trusted
    assert [t.result for t in delegation.collect(session_on(parent, "new", continues="old"))] == ["found it"]
    assert delegation.collect(AgentSession.objects.get(session_id="new")) == []


def cli(*args: str, token: str) -> str:
    out = StringIO()
    import os

    os.environ["FACTORY_SESSION_TOKEN"] = token
    try:
        call_command("session", *args, stdout=out)
    finally:
        os.environ.pop("FACTORY_SESSION_TOKEN")
    return out.getvalue()


def test_a_waiting_parent_releases_and_reacquires_its_slot_through_the_session_commands(started_workers: list[int]) -> None:
    assert DisplaySettings.objects.get_or_create(pk=1)[0].execution_slots == 1
    parent = running_parent()
    _, token = sessions.register("s1", provider="claude", repo=parent.repo, task_id=parent.pk)
    with pytest.raises(CommandError, match="nothing to wait for"):
        cli("wait", "s1", token=token)
    cli("delegate", "s1", "research", "look into it", token=token)
    child = Task.objects.get(parent=parent)
    assert scheduler.tick("s") is None  # the parent still holds the only slot
    cli("wait", "s1", token=token)
    assert scheduler.tick("s").pk == child.pk  # type: ignore[union-attr]
    with pytest.raises(CommandError, match="no execution slot"):
        cli("resume", "s1", token=token)  # the child holds it; the parent does not run on
    assert Task.objects.filter(status=Task.Status.RUNNING, yielded=False).count() == 1
    scheduler.complete(child.pk, result="five minutes")
    assert "slot held" in cli("resume", "s1", token=token)
    assert Task.objects.filter(status=Task.Status.RUNNING, yielded=False).count() == 1
    assert "five minutes" in cli("collect", "s1", token=token)
    assert started_workers == [parent.pk, child.pk]
