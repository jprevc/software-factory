from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from core import inbox, retirement, roles, rollout
from core.models import RolloutRoute

pytestmark = pytest.mark.django_db
T0 = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
NEEDED = 3


class Fake:
    """Stands in for the host: switches, the executor's records and the hosted runs of a window."""

    def __init__(self) -> None:
        self.local: set[str] = set()
        self.gate: set[str] = set()
        self.records: list[dict[str, Any]] = []
        self.twins: int | None = 0
        self.unreadable = False
        self.asked: list[datetime] = []

    def local_on(self, role: str) -> bool | None:
        return None if self.unreadable else role in self.local

    def gated(self, role: str) -> bool:
        return role in self.gate

    def outcomes(self) -> list[dict[str, Any]]:
        return self.records

    def hosted_runs(self, role: str, since: datetime) -> int | None:
        self.asked.append(since)
        return self.twins

    def run(self, role: str, n: int, outcome: str = "done", history: bool = True) -> None:
        self.records.append({"id": f"{role}{len(self.records)}", "at": (T0 + timedelta(hours=len(self.records))).isoformat(), "repo": "o/board",
                             "route": role, "key": f"{role}:{n}", "outcome": outcome, "wake": None, "history": history})


def state(p: Fake, role: str = "incident") -> str:
    return roles.verdict(role, p, needed=NEEDED).state


def canary(p: Fake, role: str = "incident") -> None:
    p.local.add(role)
    p.gate.add(role)


def test_a_role_with_no_switch_is_hosted_and_a_half_set_one_says_which_half() -> None:
    p = Fake()
    assert state(p) == "hosted"
    p.local.add("incident")
    assert state(p) == "overlap"  # both could run: no proof
    p.local.clear()
    p.gate.add("incident")
    assert state(p) == "orphaned"  # the hosted job is gated off and nothing local runs it


def test_the_clean_runs_count_only_after_the_last_bad_one_and_need_history() -> None:
    p = Fake()
    canary(p)
    for n in range(2):
        p.run("incident", n)
    assert state(p) == "canary"
    p.run("incident", 3, history=False)  # filtered history was missing: the run is not evidence
    assert state(p) == "blocked"
    for n in range(4, 6):
        p.run("incident", n)
    assert state(p) == "canary"
    p.run("incident", 6)
    assert state(p) == "local" and roles.verdict("incident", p, needed=NEEDED).clean == NEEDED


def test_a_stuck_or_failed_run_blocks_and_another_roles_runs_do_not_count() -> None:
    p = Fake()
    canary(p)
    for n in range(NEEDED):
        p.run("security", n)  # the other role's records
    assert state(p) == "canary"
    for n in range(NEEDED):
        p.run("incident", n)
    p.run("incident", 9, outcome="failed")
    assert state(p) == "blocked"


def test_a_hosted_twin_in_the_window_blocks_and_an_unreadable_window_is_unverified() -> None:
    p = Fake()
    canary(p)
    for n in range(5):
        p.run("incident", n)
    p.twins = 1
    assert state(p) == "blocked"
    assert p.asked[-1] == T0 + timedelta(hours=2)  # the window opens at the oldest of the last N clean runs
    p.twins = None  # the outage: gh could not list the hosted runs
    assert state(p) == "unverified"
    p.twins = 0
    assert state(p) == "local"


def test_rollback_returns_a_proven_role_to_hosted_and_the_proof_starts_again() -> None:
    p = Fake()
    canary(p)
    for n in range(NEEDED):
        p.run("incident", n)
    assert state(p) == "local"
    p.gate.clear()
    p.local.clear()  # the Owner removes the gate and the opt-in
    assert state(p) == "hosted"
    canary(p)
    p.run("incident", 8, outcome="stuck")
    assert state(p) == "blocked"


def test_roles_are_judged_apart_so_a_partial_migration_keeps_the_other_workflow() -> None:
    p = Fake()
    canary(p)
    for n in range(NEEDED):
        p.run("incident", n)
    found = roles.verdicts(p)
    assert found["incident"].local and found["security"].state == "hosted"
    # board.yml also carries audit and retro, which ride the rollout's `board` item; security-sweep.yml carries only `security`.
    assert roles.retirable(found) == [] and roles.holding(found)["board.yml"] == ["audit", "retro"]
    for item in ("board", "sweep"):
        RolloutRoute.objects.create(repo=rollout.FACTORY_REPO, route=item, state=RolloutRoute.State.PROVEN)
    found = roles.verdicts(p)
    assert roles.retirable(found) == ["sweep.yml", "board.yml"] and list(roles.holding(found)) == ["security-sweep.yml"]
    assert roles.authority("pitch", found) == "local" and roles.authority("security", found) == "hosted"


def test_the_board_and_sweep_flags_alone_prove_only_audit_retro_and_pitch() -> None:
    for item in ("board", "sweep"):
        RolloutRoute.objects.create(repo=rollout.FACTORY_REPO, route=item, state=RolloutRoute.State.PROVEN)
    found = roles.verdicts(Fake())
    assert [r for r, v in found.items() if v.local] == ["pitch", "audit", "retro"]
    assert all(found[r].state == "hosted" for r in roles.PRIVATE)


def test_the_report_has_fixed_words_only() -> None:
    p = Fake()
    canary(p, "security")
    p.run("security", 1)
    lines = roles.report(roles.verdicts(p))
    assert "security: canary (1/" in " ".join(lines) and all("Private" not in x for x in lines)


def test_the_inventory_groups_follow_each_private_role_separately() -> None:
    doc = ("### Incidents\n\n<!-- rollout: incident -->\n\nLocal: x. Status: **to transfer**. Depends on it: y.\n\n"
           "### Security\n\n<!-- rollout: security -->\n\nLocal: x. Status: **transferred**. Depends on it: y.\n")
    new = rollout.sync_inventory(doc, private={"incident": True, "security": False})
    assert "Status: **transferred**. Depends on it: y.\n\n### Security" in new and new.endswith("Status: **to transfer**. Depends on it: y.\n")
    assert rollout.sync_inventory(doc) == doc  # no verdicts passed, no rollout row: the Owner's text stays


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "board.yml").write_text("x\n")
    monkeypatch.setattr(retirement, "ROOT", tmp_path)
    return tmp_path


def test_the_inbox_says_nothing_until_a_role_starts_and_shouts_for_a_half_moved_one(tree: Path) -> None:
    p = Fake()
    assert inbox._roles_seen(ports=p) == []
    p.local.add("security")
    [seen] = inbox._roles_seen(ports=p)
    assert seen.urgent and seen.kind == "failure" and "security: overlap" in seen.summary


def test_the_inbox_shows_canary_progress_then_that_the_workflows_can_go(tree: Path) -> None:
    p = Fake()
    canary(p)
    canary(p, "security")
    p.run("incident", 1)
    [seen] = inbox._roles_seen(ports=p)
    assert not seen.urgent and "incident: 1/" in seen.summary
    cfg_needed = roles.verdict("incident", p).needed
    for role in roles.PRIVATE:
        for n in range(cfg_needed):
            p.run(role, n)
    for item in ("board", "sweep"):
        RolloutRoute.objects.create(repo=rollout.FACTORY_REPO, route=item, state=RolloutRoute.State.PROVEN)
    [seen] = inbox._roles_seen(ports=p)
    assert "can go" in seen.title


def test_without_the_workflows_in_the_tree_the_inbox_has_no_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retirement, "ROOT", tmp_path)
    p = Fake()
    p.local.add("incident")
    assert inbox._roles_seen(ports=p) == []


def test_an_executor_that_could_not_be_read_reports_unknown_not_hosted() -> None:
    p = Fake()
    p.unreadable = True
    assert state(p) == "unknown"
    p.gate = {"incident"}
    assert state(p) == "unknown"
    assert "could not be read" in roles.report(roles.verdicts(p))[-2]
