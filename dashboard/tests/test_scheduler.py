from datetime import timedelta
from typing import Any

import pytest
from django.core.management import call_command
from django.test import Client as WebClient
from django.utils import timezone

from core import scheduler, worker
from core.models import Task

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fresh_capacity")]


def make_task(number: int, **fields: Any) -> Task:
    return Task.objects.create(repo="jprevc/app", number=number, request_id="issue", title=f"Issue {number}", **fields)


class FakeWorkers:
    """Stands in for the disposable worker processes: which refs are alive, and what was started and stopped."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.alive: dict[str, bool | None] = {}
        self.started: list[int] = []
        self.stopped: list[str] = []
        monkeypatch.setattr(worker, "start", self.start)
        monkeypatch.setattr(worker, "is_alive", lambda ref: self.alive.get(ref))
        monkeypatch.setattr(worker, "stop", self.stopped.append)

    def start(self, task: Task) -> str:
        self.started.append(task.pk)
        ref = f"{1000 + len(self.started)}:1"
        self.alive[ref] = True
        return ref


@pytest.fixture
def workers(monkeypatch: pytest.MonkeyPatch) -> FakeWorkers:
    return FakeWorkers(monkeypatch)


def test_two_schedulers_racing_for_one_task_yield_one_claim() -> None:
    task = make_task(1)
    first = scheduler.claim_next("a")
    second = scheduler.claim_next("b")
    assert first is not None and first.pk == task.pk
    assert second is None
    assert Task.objects.get(pk=task.pk).claimed_by == "a"


def test_a_claim_loses_when_the_task_was_taken_after_it_was_read(monkeypatch: pytest.MonkeyPatch) -> None:
    task = make_task(1)
    original = scheduler.Task.objects.filter

    def rival_claims_after_the_read(*args: Any, **kwargs: Any) -> Any:
        found = original(*args, **kwargs)
        if kwargs.get("status") == Task.Status.QUEUED and "pk" not in kwargs:
            Task.objects.filter(pk=task.pk).update(status=Task.Status.RUNNING, claimed_by="rival")
        return found

    monkeypatch.setattr(scheduler.Task.objects, "filter", rival_claims_after_the_read)
    assert scheduler.claim_next("me") is None
    assert Task.objects.get(pk=task.pk).claimed_by == "rival"


def test_one_slot_holds_back_the_second_task() -> None:
    make_task(1)
    make_task(2)
    assert scheduler.claim_next("a") is not None
    assert scheduler.claim_next("a") is None


def test_highest_priority_goes_first_then_the_oldest() -> None:
    make_task(1)
    urgent = make_task(2, priority=5)
    make_task(3)
    claimed = scheduler.claim_next("a")
    assert claimed is not None and claimed.pk == urgent.pk


def test_pause_survives_a_restart_and_blocks_new_starts(workers: FakeWorkers) -> None:
    make_task(1)
    scheduler.pause(reason="away")
    call_command("scheduler", "run", "--once")  # a fresh process reads the pause from the database
    assert workers.started == []
    assert Task.objects.get().status == Task.Status.QUEUED
    scheduler.resume()
    call_command("scheduler", "run", "--once")
    assert Task.objects.get().status == Task.Status.RUNNING


def test_pause_leaves_running_work_alone(workers: FakeWorkers) -> None:
    make_task(1)
    scheduler.tick("a")
    scheduler.pause()
    assert Task.objects.get().status == Task.Status.RUNNING and workers.stopped == []


def test_cancel_and_reprioritize_do_not_touch_unrelated_running_work(workers: FakeWorkers) -> None:
    running = make_task(1)
    scheduler.tick("a")
    waiting = make_task(2)
    other = make_task(3)
    assert scheduler.reprioritize(other.pk, 9)
    assert scheduler.cancel(waiting.pk)
    assert Task.objects.get(pk=running.pk).status == Task.Status.RUNNING
    assert workers.stopped == []
    assert Task.objects.get(pk=other.pk).priority == 9
    assert Task.objects.get(pk=waiting.pk).status == Task.Status.CANCELLED


def test_cancelling_a_running_task_stops_only_its_worker(workers: FakeWorkers) -> None:
    task = make_task(1)
    started = scheduler.tick("a")
    assert started is not None
    assert scheduler.cancel(task.pk)
    assert workers.stopped == [started.worker_ref]


def test_heartbeat_is_not_progress() -> None:
    task = make_task(1)
    scheduler.claim_next("a")
    scheduler.heartbeat(task.pk)
    shown = scheduler.describe(Task.objects.get(pk=task.pk), now=timezone.now())
    assert "No progress confirmed yet" in shown.evidence and "last heartbeat" in shown.evidence
    scheduler.record_progress(task.pk, "pushed agent/1")
    shown = scheduler.describe(Task.objects.get(pk=task.pk), now=timezone.now())
    assert "Last confirmed: pushed agent/1" in shown.evidence


def test_a_surviving_worker_is_kept_and_never_replayed(workers: FakeWorkers) -> None:
    make_task(1)
    scheduler.tick("a")
    scheduler.begin_recovery()
    assert Task.objects.get().recovery == Task.Recovery.RECOVERING
    scheduler.tick("b")
    task = Task.objects.get()
    assert task.recovery == "" and task.resumes == 0 and workers.started == [task.pk]


def test_a_lost_worker_with_nothing_in_doubt_resumes_exactly_once(workers: FakeWorkers) -> None:
    make_task(1)
    first = scheduler.tick("a")
    assert first is not None
    workers.alive[first.worker_ref] = False
    scheduler.begin_recovery()
    scheduler.pause()
    scheduler.tick("b")
    waiting = Task.objects.get()
    assert waiting.recovery == Task.Recovery.WAITING_TO_RESUME and len(workers.started) == 1
    assert scheduler.describe(waiting, now=timezone.now()).state == "Waiting to resume"
    scheduler.resume()
    scheduler.tick("b")
    resumed = Task.objects.get()
    assert resumed.resumes == 1 and len(workers.started) == 2 and resumed.recovery == ""
    workers.alive[resumed.worker_ref] = False  # lost again
    scheduler.tick("b")
    again = Task.objects.get()
    assert again.recovery == Task.Recovery.OWNER_ACTION and len(workers.started) == 2


def test_an_unconfirmed_remote_write_is_never_replayed(workers: FakeWorkers) -> None:
    task = make_task(1)
    started = scheduler.tick("a")
    assert started is not None
    scheduler.begin_remote_write(task.pk)
    workers.alive[started.worker_ref] = False
    scheduler.begin_recovery()
    scheduler.tick("b")
    held = Task.objects.get()
    assert held.recovery == Task.Recovery.OWNER_ACTION and len(workers.started) == 1
    view = scheduler.describe(held, now=timezone.now())
    assert view.state == "Owner action required" and "never confirmed" in view.evidence


def test_a_confirmed_remote_write_lets_the_task_resume_once(workers: FakeWorkers) -> None:
    task = make_task(1)
    started = scheduler.tick("a")
    assert started is not None
    scheduler.begin_remote_write(task.pk)
    scheduler.confirm_remote_write(task.pk, "opened PR")
    workers.alive[started.worker_ref] = False
    scheduler.tick("b")
    assert Task.objects.get().resumes == 1


def test_an_unreadable_worker_stays_paused_for_the_owner_and_holds_the_slot(workers: FakeWorkers) -> None:
    make_task(1)
    make_task(2)
    started = scheduler.tick("a")
    assert started is not None
    workers.alive[started.worker_ref] = None
    scheduler.begin_recovery()
    scheduler.tick("b")
    assert Task.objects.get(number=1).recovery == Task.Recovery.OWNER_ACTION
    assert Task.objects.get(number=2).status == Task.Status.QUEUED
    scheduler.begin_recovery()  # another restart leaves it for the Owner
    assert Task.objects.get(number=1).recovery == Task.Recovery.OWNER_ACTION


def test_a_task_claimed_but_never_started_resumes_once(workers: FakeWorkers) -> None:
    make_task(1)
    scheduler.claim_next("a")  # the scheduler died before it started the worker
    scheduler.tick("b")
    assert Task.objects.get().resumes == 1 and len(workers.started) == 1


def test_a_worker_that_will_not_start_returns_its_task_to_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    make_task(1)
    monkeypatch.delenv(worker.COMMAND_ENV, raising=False)
    assert scheduler.tick("a") is None
    task = Task.objects.get()
    assert task.status == Task.Status.QUEUED and "would not start" in task.reason


def test_the_real_worker_is_found_again_by_its_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(worker.COMMAND_ENV, "sleep 30")
    task = make_task(1)
    ref = worker.start(task)
    try:
        assert worker.is_alive(ref) is True
        assert worker.is_alive(ref.split(":")[0] + ":0") is False  # a recycled pid is not the worker
        assert worker.is_alive("garbage") is None
    finally:
        worker.stop(ref)


def test_complete_ends_a_task(workers: FakeWorkers) -> None:
    task = make_task(1)
    scheduler.tick("a")
    scheduler.complete(task.pk, note="Opened PR")
    assert Task.objects.get().status == Task.Status.DONE


def test_the_tasks_page_shows_pause_recovery_and_evidence(workers: FakeWorkers) -> None:
    make_task(1)
    scheduler.tick("a")
    scheduler.record_progress(Task.objects.get().pk, "pushed agent/1")
    Task.objects.update(recovery=Task.Recovery.OWNER_ACTION, heartbeat_at=timezone.now() - timedelta(minutes=10))
    scheduler.pause(reason="away")
    page = WebClient().get("/tasks", HTTP_HOST="bosgame:8600").content.decode()
    assert "Owner action required" in page and "Last confirmed: pushed agent/1" in page and "Paused: away" in page


@pytest.mark.parametrize(("fields", "number", "expected"), [
    ({"role": "research"}, 0, "sweep"),
    ({"role": "research", "origin": "discovery"}, 0, "probe"),
    ({"role": "research", "origin": "discovery"}, 7, "probe"),
    ({"role": "implementation", "origin": "discovery"}, 7, "implementation"),
    ({"role": "implementation"}, 7, "task"),
    ({"role": "implementation"}, 0, "task"),  # an incident's Task
    ({"role": "research", "requested_by": "session-1"}, 0, "task"),  # delegated research is not a Sweep
    ({"role": "security"}, 1 << 30, "security-sweep"),
])
def test_the_worker_names_each_task_kind_from_what_the_scheduler_recorded(fields: dict[str, Any], number: int, expected: str) -> None:
    assert worker.kind(make_task(number, **fields)) == expected


def test_the_worker_hands_its_kind_to_the_launcher(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    out = tmp_path / "env"
    monkeypatch.setenv(worker.COMMAND_ENV, f"sh -c 'echo $FACTORY_TASK_KIND $FACTORY_TASK_NUMBER > {out}'")
    process_ref = worker.start(make_task(0, role="research", origin="discovery"))
    for _ in range(100):
        if out.exists() and out.read_text():
            break
        import time
        time.sleep(0.05)
    assert process_ref and out.read_text().split() == ["probe", "0"]
