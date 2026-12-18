import random
from collections import Counter
from itertools import product

import pytest
from django.utils import timezone

from core import dispatcher, experiments, policy, resources, scheduler, worker
from core.config import current
from core.models import (
    CapacityAttempt,
    CapacitySample,
    DispatchDecision,
    Experiment,
    ExperimentAssignment,
    Task,
)
from core.policy import Actor

pytestmark = pytest.mark.django_db

OWNER = Actor("owner")
GROUPS = [{"name": "a", "profile": "claude-expert", "weight": 1}, {"name": "b", "profile": "codex-expert", "weight": 1}]
ROLES = ("implementation", "review", "research")
REPOS = ("jprevc/app", "jprevc/api", "jprevc/web")


@pytest.fixture(autouse=True)
def private_repos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACTORY_PRIVATE_REPOS", ",".join(REPOS))


def cohort(n: int, seed: int = 7) -> list[Task]:
    """A repeatable synthetic cohort: roles, repositories and difficulties cycle with a seeded shuffle."""
    rng = random.Random(seed)
    combos = list(product(ROLES, REPOS, experiments.DIFFICULTIES))
    tasks = []
    for number in range(n):
        role, repo, difficulty = rng.choice(combos)
        tasks.append(Task.objects.create(repo=repo, number=number + 1, request_id="issue", role=role, difficulty=difficulty))
    return tasks


def run(tasks: list[Task], seed: int = 1) -> list[ExperimentAssignment]:
    rng = random.Random(seed)
    drawn = []
    for task in tasks:
        made, _ = experiments.assignment_for(task, rng=rng)
        assert made
        drawn.append(made)
    return drawn


def start(groups: list[dict[str, object]] = GROUPS, **kw: object) -> Experiment:
    return experiments.create(OWNER, "e", groups, reason="compare", **kw)  # type: ignore[arg-type]


def test_proportions_hold_on_a_repeatable_cohort() -> None:
    start([{"name": "a", "profile": "claude-expert", "weight": 2}, {"name": "b", "profile": "codex-expert", "weight": 1}, {"name": "c", "profile": "claude-advanced", "weight": 1}])
    counts = Counter(a.group for a in run(cohort(400)))
    assert counts["a"] == pytest.approx(200, abs=8) and counts["b"] == pytest.approx(100, abs=8) and counts["c"] == pytest.approx(100, abs=8)


def test_each_characteristic_is_balanced_without_crossing_them() -> None:
    start()
    drawn = run(cohort(450))
    for factor in experiments.FACTORS:
        for level in {getattr(a, factor) for a in drawn}:
            in_level = Counter(a.group for a in drawn if getattr(a, factor) == level)
            assert abs(in_level["a"] - in_level["b"]) <= 4, (factor, level, in_level)
    cells = Counter((a.role, a.repo, a.difficulty, a.group) for a in drawn)
    for role, repo, difficulty in {(a.role, a.repo, a.difficulty) for a in drawn}:  # no combination is left to one group
        if sum(cells[(role, repo, difficulty, g)] for g in "ab") >= 8:
            assert min(cells[(role, repo, difficulty, g)] for g in "ab") >= 2


def test_the_draw_is_random_not_a_fixed_sequence() -> None:
    start()
    tasks = cohort(60)
    first = [a.group for a in run(tasks, seed=1)]
    ExperimentAssignment.objects.all().delete()
    second = [a.group for a in run(tasks, seed=2)]
    again = [a.group for a in (ExperimentAssignment.objects.all().delete(), run(tasks, seed=1))[1]]
    assert first != second and first == again  # the seed makes a run repeatable; another seed gives another sequence
    assert first != ["a", "b"] * 30 and first != ["b", "a"] * 30


def test_a_draw_never_reads_how_profiles_performed() -> None:
    fields = {f.name for f in ExperimentAssignment._meta.get_fields()} | {f.name for f in Experiment._meta.get_fields()}
    assert not {"winner", "score", "result", "outcome", "success"} & fields


def test_a_task_is_drawn_once_and_never_redrawn() -> None:
    start()
    task = cohort(1)[0]
    first, _ = experiments.assignment_for(task, rng=random.Random(1))
    again, _ = experiments.assignment_for(task, rng=random.Random(2))
    assert first == again and ExperimentAssignment.objects.count() == 1


def test_difficulty_and_an_active_experiment_come_before_the_draw() -> None:
    task = Task.objects.create(repo="jprevc/app", number=1, request_id="issue")
    assert experiments.assignment_for(task)[0] is None  # no difficulty recorded
    Task.objects.filter(pk=task.pk).update(difficulty="easy")
    task.refresh_from_db()
    made, why = experiments.assignment_for(task)
    assert made is None and "active experiment" in why and not ExperimentAssignment.objects.exists()


def test_scope_limits_who_is_eligible() -> None:
    start(roles=["review"], repos=["jprevc/api"], categories=["hard"])
    tasks = cohort(80)
    for task in tasks:
        made, _ = experiments.assignment_for(task, rng=random.Random(1))
        assert (made is not None) == (task.role == "review" and task.repo == "jprevc/api" and task.difficulty == "hard")


def test_pause_resume_end_need_the_owner_and_a_reason() -> None:
    e = start()
    with pytest.raises(PermissionError):
        experiments.pause(Actor("agent", 1), e, "x")
    with pytest.raises(ValueError, match="why"):
        experiments.pause(OWNER, e, " ")
    experiments.pause(OWNER, e, "looking at the first week")
    assert experiments.assignment_for(cohort(1)[0])[0] is None  # paused: no new draw
    experiments.resume(OWNER, e, "looked fine")
    experiments.end(OWNER, e, "enough data")
    with pytest.raises(ValueError):
        experiments.resume(OWNER, e, "again")
    assert [(ev.kind, ev.reason) for ev in e.events.all()] == [
        ("created", "compare"), ("pause", "looking at the first week"), ("resume", "looked fine"), ("end", "enough data")]


def test_it_is_open_ended_by_default_and_limits_are_optional() -> None:
    e = start()
    assert e.max_assignments is None and not e.checkpoints and e.pause_after_overrides is None
    run(cohort(30))
    e.refresh_from_db()
    assert e.status == "active"


def test_a_checkpoint_pauses_and_the_limit_ends_with_a_reason() -> None:
    e = start(checkpoints=[5], max_assignments=8)
    tasks = cohort(12)
    run(tasks[:5])
    e.refresh_from_db()
    assert e.status == "paused" and e.events.last().reason == "checkpoint at 5 draws"  # type: ignore[union-attr]
    experiments.resume(OWNER, e, "carry on")
    run(tasks[5:8])
    e.refresh_from_db()
    assert e.status == "ended" and e.events.last().reason == "limit of 8 draws reached"  # type: ignore[union-attr]


def test_too_many_overrides_pause_it() -> None:
    e = start(pause_after_overrides=2)
    drawn = run(cohort(3))
    experiments.override(OWNER, drawn[0].task, "claude-advanced", "needs a quick one")
    experiments.override(OWNER, drawn[1].task, "claude-advanced", "again")
    e.refresh_from_db()
    assert e.status == "paused" and e.events.last().reason == "2 draws overridden"  # type: ignore[union-attr]


def test_configuring_bumps_the_version_and_keeps_earlier_draws_as_they_were() -> None:
    e = start()
    first = run(cohort(1))[0]
    experiments.configure(OWNER, e, reason="add a third arm", groups=[*GROUPS, {"name": "c", "profile": "claude-advanced", "weight": 1}])
    e.refresh_from_db()
    assert e.config_version == 2 and first.config_version == 1 and e.events.last().kind == "configured"  # type: ignore[union-attr]
    with pytest.raises(ValueError):
        experiments.configure(OWNER, e, reason="x", groups=GROUPS[:1])
    with pytest.raises(ValueError):
        experiments.configure(OWNER, e, reason="x", status="ended")


def test_a_bad_profile_or_category_is_refused() -> None:
    with pytest.raises(ValueError, match="know"):
        start([{"name": "a", "profile": "nope", "weight": 1}, GROUPS[1]])
    with pytest.raises(ValueError, match="category"):
        start(categories=["huge"])


# --- dispatch: waiting without redraw, and keeping the original group ---


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    ran: list[int] = []

    def start_worker(task: Task) -> str:
        ran.append(task.pk)
        return f"{task.pk}:1"

    monkeypatch.setattr(worker, "start", start_worker)
    return ran


def give_capacity(provider: str, remaining: float) -> None:
    now = timezone.now()
    attempt = CapacityAttempt.objects.create(provider=provider, at=now, ok=True, source="probe", probe=False)
    for window in ("five_hour", "seven_day"):
        CapacitySample.objects.create(attempt=attempt, provider=provider, window=window, observed_at=now, remaining=remaining, source="probe")


def experiment_task(number: int = 1) -> Task:
    task = Task.objects.create(repo="jprevc/app", number=number, request_id="issue", difficulty="medium")
    policy.change_overrides(policy.Actor("owner"), "task", str(task.pk), {"mode": "experiment"})
    return task


def test_an_unavailable_group_waits_and_is_not_redrawn(started: list[int]) -> None:
    start([{"name": "a", "profile": "claude-expert", "weight": 1}, {"name": "b", "profile": "claude-expert", "weight": 1}])
    task = experiment_task()
    for _ in range(5):  # claude has no reading at all
        scheduler.tick("s")
    drawn = ExperimentAssignment.objects.get(task=task)
    assert not started and Task.objects.get(pk=task.pk).status == "queued" and ExperimentAssignment.objects.count() == 1
    give_capacity("claude", 0.9)
    scheduler.tick("s")
    again = ExperimentAssignment.objects.get(task=task)
    assert started == [task.pk] and (again.pk, again.group, again.drawn_at) == (drawn.pk, drawn.group, drawn.drawn_at)
    assert again.actual_profile == "claude-expert" and not again.mixed


def test_a_group_policy_forbids_for_the_repo_is_not_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FACTORY_PRIVATE_REPOS")
    start()  # one claude arm, one codex arm; the repo is public, so Codex may not serve it unattended
    task = experiment_task()
    made, why = experiments.assignment_for(task, rng=random.Random(1))
    assert made is None and "fewer than two" in why


def test_the_original_group_is_kept_when_the_owner_overrides(started: list[int]) -> None:
    start([{"name": "a", "profile": "claude-expert", "weight": 1}, {"name": "b", "profile": "claude-expert", "weight": 1}])
    task = experiment_task()
    give_capacity("codex", 0.9)  # only codex has capacity
    scheduler.tick("s")
    assert not started  # its group's profile is claude
    experiments.override(OWNER, task, "codex-advanced", "Owner wants it on codex")
    scheduler.tick("s")
    a = ExperimentAssignment.objects.get(task=task)
    assert started == [task.pk] and ExperimentAssignment.objects.count() == 1
    assert a.profile == "claude-expert" and a.override_profile == "codex-advanced" and a.actual_profile == "codex-advanced"
    assert a.overridden and a.mixed
    assert DispatchDecision.objects.filter(task=task).first().mode == "experiment"  # type: ignore[union-attr]


def test_with_no_experiment_the_task_queues_with_the_reason() -> None:
    task = experiment_task()
    decision = dispatcher.evaluate(task, resources.Headroom(1.0, 1.0, 1.0), current(), timezone.now())
    assert decision.outcome.value == "queued" and "active experiment" in decision.primary.text  # type: ignore[union-attr]


def test_automatic_tasks_are_untouched_by_experiments(started: list[int]) -> None:
    start()
    give_capacity("claude", 0.9)
    plain = Task.objects.create(repo="jprevc/app", number=9, request_id="issue")
    scheduler.tick("s")
    assert started == [plain.pk] and not ExperimentAssignment.objects.exists()
