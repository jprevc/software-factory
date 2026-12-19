import threading
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from core import scheduler, sessions
from core.github import GitHubError
from core.models import AgentSession, Task, WorkClaim

pytestmark = pytest.mark.django_db


def register(name: str = "s1", **kw: object) -> tuple[AgentSession, str]:
    return sessions.register(name, provider="claude", repo="jprevc/app", **kw)  # type: ignore[arg-type]


def lapse(row: WorkClaim) -> None:
    WorkClaim.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(seconds=1))


class FakeClient:
    def __init__(self, fail: bool = False) -> None:
        self.vars: dict[str, str] = {}
        self.fail = fail

    def set_variable(self, repo: str, name: str, value: str) -> None:
        if self.fail:
            raise GitHubError("HTTP 500")
        self.vars[name] = value

    def delete_variable(self, repo: str, name: str) -> None:
        if self.fail:
            raise GitHubError("HTTP 500")
        self.vars.pop(name, None)


def test_register_keeps_metadata_but_only_a_hash_of_the_credential() -> None:
    task = Task.objects.create(repo="jprevc/app", number=1, request_id="issue")
    session, token = register(directory="/w", model="opus", reasoning="high", task_id=task.pk, activity="reading")
    assert (session.directory, session.model, session.reasoning, session.task_id, session.activity) == ("/w", "opus", "high", task.pk, "reading")
    assert token not in session.token_hash
    assert sessions.authenticate("s1", token).pk == session.pk


def test_wrong_credential_and_unknown_provider_are_refused() -> None:
    register()
    with pytest.raises(sessions.Denied):
        sessions.authenticate("s1", "nope")
    with pytest.raises(ValueError):
        sessions.register("x", provider="gpt", repo="r")


def test_reregistering_rotates_the_credential() -> None:
    _, old = register()
    _, new = register()
    with pytest.raises(sessions.Denied):
        sessions.authenticate("s1", old)
    sessions.authenticate("s1", new)


def test_competing_implementations_and_same_decision_coordinators_get_one_claim() -> None:
    assert sessions.claim("a", "r", "implementation", "#1")
    assert sessions.claim("b", "r", "implementation", "#1") is None
    assert sessions.claim("a", "r", "decision", "storage")
    assert sessions.claim("b", "r", "decision", "storage") is None


def test_research_other_decisions_and_reviews_run_side_by_side() -> None:
    assert sessions.claim("a", "r", "research", "#1") and sessions.claim("b", "r", "research", "#1")
    assert sessions.claim("a", "r", "decision", "storage") and sessions.claim("b", "r", "decision", "auth")
    assert sessions.claim("a", "r", "review", "#1@abc") and sessions.claim("b", "r", "review", "#1@abc")
    assert sessions.claim("a", "r", "implementation", "#1") and sessions.claim("b", "r", "implementation", "#2")


def test_the_holder_renews_and_activity_renews_its_claims() -> None:
    session, _ = register()
    first = sessions.claim("s1", "r", "implementation", "#1")
    assert first
    before = WorkClaim.objects.get(pk=first.pk).expires_at
    sessions.record_activity(session, "editing")
    assert WorkClaim.objects.get(pk=first.pk).expires_at > before
    assert sessions.claim("s1", "r", "implementation", "#1").pk == first.pk  # type: ignore[union-attr]
    assert sessions.renew(first.pk, "s1") and not sessions.renew(first.pk, "other")


def test_expiry_starts_reconciliation_and_blocks_reassignment_until_reconciled() -> None:
    row = sessions.claim("a", "r", "implementation", "#1")
    assert row
    lapse(row)
    assert sessions.expire_due() == 1
    assert WorkClaim.objects.get(pk=row.pk).status == "reconciling"
    assert sessions.claim("b", "r", "implementation", "#1") is None
    assert sessions.claim("a", "r", "implementation", "#1") is None  # even the old holder must reconcile first
    assert sessions.reconcile(row.pk, "branch pushed, no PR")
    assert sessions.claim("b", "r", "implementation", "#1")


def test_an_expired_claim_cannot_be_renewed_before_expire_runs() -> None:
    row = sessions.claim("a", "r", "implementation", "#1")
    assert row
    lapse(row)
    assert not sessions.renew(row.pk, "a")


def test_ending_a_session_releases_its_claims() -> None:
    session, _ = register()
    sessions.claim("s1", "r", "implementation", "#1")
    sessions.end(session)
    assert sessions.claim("b", "r", "implementation", "#1")


def test_wayfinder_claims_are_mirrored_and_retried_after_a_failure() -> None:
    row = sessions.claim("a", "r", "decision", "storage", wayfinder=True)
    assert row
    gh = FakeClient(fail=True)
    assert sessions.mirror_pending(gh) == 0  # type: ignore[arg-type]
    assert not WorkClaim.objects.get(pk=row.pk).mirrored
    gh.fail = False
    assert sessions.mirror_pending(gh) == 1  # type: ignore[arg-type]
    assert len(gh.vars) == 1 and "held by a" in next(iter(gh.vars.values()))
    sessions.release(row.pk, "a")
    assert sessions.mirror_pending(gh) == 1  # type: ignore[arg-type]
    assert gh.vars == {}


def test_a_claim_that_is_not_wayfinder_is_not_mirrored() -> None:
    sessions.claim("a", "r", "implementation", "#1")
    gh = FakeClient()
    assert sessions.mirror_pending(gh) == 0  # type: ignore[arg-type]
    assert gh.vars == {}


@pytest.mark.django_db(transaction=True)
def test_interactive_and_scheduler_requests_at_once_leave_one_claimant() -> None:
    holders = [f"session-{i}" for i in range(4)] + [f"scheduler-{i}" for i in range(4)]
    barrier = threading.Barrier(len(holders))
    won: list[str] = []

    def go(holder: str) -> None:
        try:
            barrier.wait()
            for _ in range(20):
                try:
                    if sessions.claim(holder, "r", "implementation", "#1"):
                        won.append(holder)
                    break
                except Exception:  # SQLite "database is locked" under contention: ask again
                    continue
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(h,)) for h in holders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(won) == 1
    assert WorkClaim.objects.filter(subject="implementation:#1", status="active").count() == 1


@pytest.mark.usefixtures("fresh_capacity")
def test_scheduler_claim_and_interactive_claim_share_the_slot() -> None:
    Task.objects.create(repo="r", number=1, request_id="issue")
    assert sessions.claim("session-1", "r", "implementation", "#1")
    # the scheduler asks through the same claim path before it starts the Task
    assert sessions.claim("scheduler-1", "r", "implementation", "#1") is None
    assert scheduler.claim_next("scheduler-1") is not None  # the Task slot itself is independent of the work claim


def run(*args: str, token: str = "") -> str:
    out = StringIO()
    import os

    os.environ["FACTORY_SESSION_TOKEN"] = token
    call_command("session", *args, stdout=out)
    return out.getvalue()


def test_cli_registers_claims_and_refuses_a_session_without_its_credential() -> None:
    out = run("register", "s9", "--provider", "codex", "--repo", "jprevc/app")
    token = out.split("FACTORY_SESSION_TOKEN=")[1].strip()
    assert "claimed" in run("claim", "s9", "implementation", "#5", token=token)
    with pytest.raises(CommandError):
        run("claim", "s9", "implementation", "#6", token="wrong")
    other = run("register", "s10", "--provider", "claude", "--repo", "jprevc/app").split("=")[-1].strip()
    with pytest.raises(CommandError, match=r"another holder has this work: s9 \(active\)"):
        run("claim", "s10", "implementation", "#5", token=other)
    assert "0 claim" in run("expire")


def test_the_timers_command_lapses_overdue_claims_and_retries_unmirrored_wayfinder_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    from core import model_setting

    overdue = sessions.claim("a", "r", "implementation", "#1")
    wayfinder = sessions.claim("a", "r", "decision", "storage", wayfinder=True)
    assert overdue and wayfinder
    lapse(overdue)
    gh = FakeClient()
    monkeypatch.setattr(model_setting, "make_client", lambda: gh)
    out = StringIO()
    call_command("session", "expire", stdout=out)
    assert WorkClaim.objects.get(pk=overdue.pk).status == WorkClaim.Status.RECONCILING
    assert WorkClaim.objects.get(pk=wayfinder.pk).mirrored and len(gh.vars) == 1
    assert "1 claim(s) now reconciling" in out.getvalue()
