"""Randomized comparisons the Owner runs: who may be drawn, which group a Task gets, and what is kept about it.

An experiment draws once per Task, after its role, repository and anticipated difficulty are recorded. The draw balances each of
those characteristics on its own (minimization) instead of crossing them, so no combination of the three is left holding a handful
of Tasks. A group that is unavailable makes its Task wait: the draw is never repeated. The original group, the profile that actually
ran and any Owner override are kept side by side. Nothing here reads how a profile performed, and nothing declares a winner.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from django.db import transaction
from django.db.models import F

from . import capacity, capacity_store
from .capacity import Mode, Provider
from .dispatch import PROFILES
from .models import Experiment, ExperimentAssignment, ExperimentEvent, Task
from .policy import OWNER, ROLE_TIERS, TIERS, Actor, resolve

DIFFICULTIES = ("easy", "medium", "hard")
FACTORS = ("role", "repo", "difficulty")
BEST_SHARE = 0.8  # how often the least imbalanced group is taken; otherwise the draw follows the proportions alone
KNOWN_PROFILES = frozenset(p.name for p in PROFILES)


@dataclass(frozen=True)
class Group:
    """One arm of an experiment: a name, the profile it runs on and its share (a weight, not a percentage)."""

    name: str
    profile: str
    weight: float


def parse_groups(raw: Sequence[Mapping[str, object]]) -> list[Group]:
    """Returns the groups from their stored form; raises ValueError saying what is wrong."""
    groups = []
    for item in raw:
        name, profile, weight = str(item.get("name", "")).strip(), str(item.get("profile", "")), item.get("weight", 1)
        if not name or not isinstance(weight, int | float) or isinstance(weight, bool) or weight <= 0:
            raise ValueError("each group needs a name and a weight above zero")
        if profile not in KNOWN_PROFILES:
            raise ValueError(f"profile {profile!r} is not one this factory knows")
        groups.append(Group(name, profile, float(weight)))
    if len(groups) < 2 or len({g.name for g in groups}) != len(groups):
        raise ValueError("an experiment compares at least two groups with different names")
    return groups


def choose_group(groups: Sequence[Group], prior: Sequence[tuple[str, Mapping[str, str]]], traits: Mapping[str, str], rng: random.Random) -> Group:
    """Returns the group to draw for a Task with `traits`, given the (group name, traits) of every earlier draw.

    Each candidate is scored by how uneven the weight-adjusted counts would be among the Tasks sharing each trait (and among all
    Tasks), summed. The least uneven group is taken most of the time and ties break at random; otherwise the draw follows the
    weights, so the next group can't be predicted.
    """
    def uneven(candidate: Group, level: Mapping[str, str] | None) -> float:
        counts = dict.fromkeys((g.name for g in groups), 0)
        for name, seen in prior:
            if level is None or all(seen.get(k) == v for k, v in level.items()):
                counts[name] += 1
        counts[candidate.name] += 1
        shares = [counts[g.name] / g.weight for g in groups]
        return max(shares) - min(shares)

    scores = {g.name: uneven(g, None) + sum(uneven(g, {k: traits[k]}) for k in FACTORS) for g in groups}
    if rng.random() < BEST_SHARE:
        best = min(scores.values())
        return rng.choice([g for g in groups if scores[g.name] <= best + 1e-9])
    return rng.choices(list(groups), weights=[g.weight for g in groups])[0]


def _owner_only(actor: Actor) -> None:
    if actor.name != OWNER:
        raise PermissionError("only the Owner configures experiments")


def _event(experiment: Experiment, kind: str, reason: str) -> None:
    ExperimentEvent.objects.create(experiment=experiment, kind=kind, reason=reason[:300], config_version=experiment.config_version)


def _settings(groups: Sequence[Mapping[str, object]], roles: Sequence[str], categories: Sequence[str], checkpoints: Sequence[int]) -> list[Group]:
    if bad := [r for r in roles if r not in ROLE_TIERS]:
        raise ValueError("unknown role: " + ", ".join(bad))
    if bad := [c for c in categories if c not in DIFFICULTIES]:
        raise ValueError("unknown category: " + ", ".join(bad))
    if any(not isinstance(c, int) or c < 1 for c in checkpoints):
        raise ValueError("a checkpoint is a whole number of draws from 1")
    return parse_groups(groups)


def create(
    actor: Actor,
    name: str,
    groups: Sequence[Mapping[str, object]],
    *,
    reason: str,
    roles: Sequence[str] = (),
    repos: Sequence[str] = (),
    categories: Sequence[str] = (),
    checkpoints: Sequence[int] = (),
    max_assignments: int | None = None,
    pause_after_overrides: int | None = None,
) -> Experiment:
    """Starts an experiment, open-ended unless a limit is given. Only the Owner may."""
    _owner_only(actor)
    _settings(groups, roles, categories, checkpoints)
    experiment = Experiment.objects.create(
        name=name, groups=list(groups), roles=list(roles), repos=list(repos), categories=list(categories), checkpoints=sorted(set(checkpoints)),
        max_assignments=max_assignments, pause_after_overrides=pause_after_overrides,
    )
    _event(experiment, "created", reason)
    return experiment


def configure(actor: Actor, experiment: Experiment, *, reason: str, **changes: object) -> Experiment:
    """Changes an experiment's scope, groups, checkpoints or limits and bumps its configuration version. Earlier draws keep theirs."""
    _owner_only(actor)
    allowed = {"groups", "roles", "repos", "categories", "checkpoints", "max_assignments", "pause_after_overrides"}
    if bad := set(changes) - allowed:
        raise ValueError("cannot change " + ", ".join(sorted(bad)))
    merged = {k: changes.get(k, getattr(experiment, k)) for k in ("groups", "roles", "categories", "checkpoints")}
    _settings(merged["groups"], merged["roles"], merged["categories"], merged["checkpoints"])  # type: ignore[arg-type]
    if "checkpoints" in changes:
        changes["checkpoints"] = sorted(set(changes["checkpoints"]))  # type: ignore[call-overload]
    for key, value in changes.items():
        setattr(experiment, key, value)
    experiment.config_version += 1
    experiment.save()
    _event(experiment, "configured", reason)
    return experiment


def _move(actor: Actor, experiment: Experiment, kind: str, to: str, reason: str, *, only_from: tuple[str, ...]) -> Experiment:
    _owner_only(actor)
    if experiment.status not in only_from:
        raise ValueError(f"cannot {kind} an experiment that is {experiment.status}")
    if not reason.strip():
        raise ValueError(f"say why you {kind} it")
    experiment.status = to
    experiment.save(update_fields=["status"])
    _event(experiment, kind, reason)
    return experiment


def pause(actor: Actor, experiment: Experiment, reason: str) -> Experiment:
    """Stops new draws; Tasks already drawn go on."""
    return _move(actor, experiment, "pause", Experiment.Status.PAUSED, reason, only_from=("active",))


def resume(actor: Actor, experiment: Experiment, reason: str) -> Experiment:
    """Allows draws again."""
    return _move(actor, experiment, "resume", Experiment.Status.ACTIVE, reason, only_from=("paused",))


def end(actor: Actor, experiment: Experiment, reason: str) -> Experiment:
    """Concludes the experiment. It declares no winner; the Owner's reason is all that is kept."""
    return _move(actor, experiment, "end", Experiment.Status.ENDED, reason, only_from=("active", "paused"))


def _eligible(experiment: Experiment, task: Task) -> bool:
    return (
        (not experiment.roles or task.role in experiment.roles)
        and (not experiment.repos or task.repo in experiment.repos)
        and (not experiment.categories or task.difficulty in experiment.categories)
    )


def _permitted(group: Group, task: Task) -> bool:
    """Whether the group's profile may serve the Task at all (provider policy and the Task's minimum tier): an arm it could never start on is not drawn."""
    provider, _, tier = group.profile.partition("-")
    public = task.repo not in capacity_store.private_repos()
    if capacity.access_denial(Provider(provider), public=public, mode=Mode.UNATTENDED):
        return False
    return TIERS.index(tier) >= TIERS.index(resolve(task).minimum_tier)


def _stop_if_due(experiment: Experiment) -> None:
    """After a draw, ends at the limit or pauses at a checkpoint or at the override limit, saying which."""
    drawn = experiment.assignments.count()
    if experiment.max_assignments is not None and drawn >= experiment.max_assignments:
        experiment.status = Experiment.Status.ENDED
        experiment.save(update_fields=["status"])
        _event(experiment, "end", f"limit of {drawn} draws reached")
    elif drawn in experiment.checkpoints:
        experiment.status = Experiment.Status.PAUSED
        experiment.save(update_fields=["status"])
        _event(experiment, "pause", f"checkpoint at {drawn} draws")


def assignment_for(task: Task, *, rng: random.Random | None = None) -> tuple[ExperimentAssignment | None, str]:
    """Returns the Task's assignment, drawing it first if it has none, or None with why it must wait.

    A Task is drawn once. Until it is (no active experiment takes it, or its difficulty is not recorded) it waits and nothing is
    drawn; once drawn, a group that cannot start yet only makes it wait, and the draw is never repeated.
    """
    existing = ExperimentAssignment.objects.filter(task=task).first()
    if existing:
        return existing, ""
    if task.difficulty not in DIFFICULTIES:
        return None, "waiting for its anticipated difficulty to be recorded before an experiment draws it"
    rng = rng or random.SystemRandom()
    with transaction.atomic():
        Task.objects.filter(pk=task.pk).update(updated_at=F("updated_at"))  # the first write takes the write lock: concurrent draws queue
        if existing := ExperimentAssignment.objects.filter(task=task).first():
            return existing, ""
        experiment = next((e for e in Experiment.objects.filter(status=Experiment.Status.ACTIVE).order_by("id") if _eligible(e, task)), None)
        if experiment is None:
            return None, "waiting for an active experiment that takes it"
        traits = {"role": task.role, "repo": task.repo, "difficulty": task.difficulty}
        prior = [(a.group, {"role": a.role, "repo": a.repo, "difficulty": a.difficulty}) for a in experiment.assignments.all()]
        arms = [g for g in parse_groups(experiment.groups) if _permitted(g, task)]
        if len(arms) < 2:
            return None, "waiting: fewer than two of the experiment's groups may serve it, so nothing is drawn"
        group = choose_group(arms, prior, traits, rng)
        made = ExperimentAssignment.objects.create(
            task=task, experiment=experiment, group=group.name, profile=group.profile, config_version=experiment.config_version, **traits
        )
        _stop_if_due(experiment)
    return made, ""


def override(actor: Actor, task: Task, profile: str, reason: str) -> ExperimentAssignment:
    """Records the Owner's explicit choice of another profile for a drawn Task. The original group stays as drawn."""
    _owner_only(actor)
    if profile not in KNOWN_PROFILES:
        raise ValueError(f"profile {profile!r} is not one this factory knows")
    if not reason.strip():
        raise ValueError("say why you override the draw")
    with transaction.atomic():
        found = ExperimentAssignment.objects.select_related("experiment").filter(task=task).first()
        if found is None:
            raise ValueError("this Task has not been drawn")
        found.override_profile, found.override_reason = profile, reason[:300]
        found.save(update_fields=["override_profile", "override_reason"])
        experiment = found.experiment
        limit = experiment.pause_after_overrides
        if limit is not None and experiment.status == Experiment.Status.ACTIVE and experiment.assignments.exclude(override_profile="").count() >= limit:
            experiment.status = Experiment.Status.PAUSED
            experiment.save(update_fields=["status"])
            _event(experiment, "pause", f"{limit} draws overridden")
    return found


def profile_to_run(assignment: ExperimentAssignment) -> str:
    """Returns the profile the Task waits for: the Owner's override when there is one, otherwise its group's."""
    return assignment.override_profile or assignment.profile


def note_started(task: Task, profile: str) -> None:
    """Keeps the profile a drawn Task actually started on beside its original group."""
    ExperimentAssignment.objects.filter(task=task).update(actual_profile=profile)
