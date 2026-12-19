from datetime import timedelta
from typing import Any

import pytest
from django.test import Client as WebClient
from django.utils import timezone
from pytest_django.fixtures import Settings

from core import inbox, scheduler, worker
from core.collect import current_stamp
from core.models import AuditEntry, Collection, InboxEntry, Task, WorkItem
from core.pipeline import Row

pytestmark = pytest.mark.django_db
REPO = "jprevc/app"


def item(number: int, kind: str, **fields: Any) -> WorkItem:
    return WorkItem.objects.create(kind=kind, repo=REPO, number=number, title=f"Private title {number}", **fields)


def held_task(**fields: Any) -> Task:
    return Task.objects.create(repo=REPO, number=fields.pop("number", 7), request_id="issue", title="Private task", status=Task.Status.RUNNING,
                               recovery=Task.Recovery.OWNER_ACTION, reason="Lost during a write.", **fields)


@pytest.fixture(autouse=True)
def fresh_collection() -> None:
    Collection.objects.create(started_at=timezone.now(), ok=True)


class Channel:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, bool]] = []

    def __call__(self, url: str, title: str, body: str, urgent: bool) -> None:
        self.sent.append((title, body, urgent))


@pytest.fixture
def channel(monkeypatch: pytest.MonkeyPatch) -> Channel:
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "https://ntfy.example/secret-topic")
    return Channel()


def groups(rows: list[Any] | None = None) -> list[inbox.Need]:
    inbox.refresh()
    return inbox.needs_groups(rows or [], timezone.now())


def test_groups_related_requests_and_orders_urgent_first() -> None:
    item(1, "agent_pr", ci_state="green")
    item(2, "security", labels=["critical"])
    item(3, "issue", labels=["needs-info"])
    item(4, "pitch")
    item(5, "issue", labels=["experiment"])
    item(6, "incident")
    item(8, "agent_pr", ci_state="red")
    found = groups()
    assert [n.ref for n in found][:3] == [f"{REPO}#2", f"{REPO}#6", f"{REPO}#8"]
    assert {e.kind for n in found for e, _, _ in n.entries} == {"security", "incident", "failure", "question", "experiment", "proposal", "pr"}


def test_a_task_and_its_pr_on_one_issue_share_a_group() -> None:
    held_task()
    item(7, "agent_pr", ci_state="green")
    [need] = groups()
    assert need.ref == f"{REPO}#7" and len(need.entries) == 2


def test_an_item_the_cards_already_show_appears_once_and_counts_once() -> None:
    issue = item(4, "issue", labels=["needs-info"])
    pr = item(30, "agent_pr", ci_state="green")
    row = Row(origin=issue, pr=pr, stage="review", since=timezone.now(), waiting="Needs your review", waiting_since=timezone.now())
    held_task(number=4)
    InboxEntry.objects.all().delete()
    found = groups([row])
    assert len(found) == 1 and found[0].rows == [row]
    # The held Task is not on the Card, so it joins the Card's group; the green PR and the question are not listed again.
    assert [e.kind for e, _, _ in found[0].entries] == ["failure"]


def test_resolved_entries_clear_and_age_out() -> None:
    pr = item(1, "agent_pr", ci_state="green")
    now = timezone.now()
    inbox.refresh(now=now)
    pr.state = "merged"
    pr.save()
    inbox.refresh(now=now)
    assert inbox.needs_groups([], now) == [] and InboxEntry.objects.get().resolved_at is not None
    inbox.refresh(now=now + timedelta(hours=25))
    assert not InboxEntry.objects.exists()


def test_routine_progress_and_recovery_stay_off_the_list() -> None:
    Task.objects.create(repo=REPO, number=1, request_id="issue", status=Task.Status.RUNNING, recovery=Task.Recovery.RECOVERING)
    Task.objects.create(repo=REPO, number=2, request_id="issue", status=Task.Status.QUEUED)
    item(3, "agent_pr", ci_state="pending")
    item(4, "issue", labels=["ready-for-agent"])
    assert groups() == []


def test_telemetry_trouble_is_not_an_entry_and_never_notifies(channel: Channel) -> None:
    Collection.objects.all().delete()
    Collection.objects.create(started_at=timezone.now() - timedelta(days=2), ok=True)
    Collection.objects.create(started_at=timezone.now() - timedelta(days=1), ok=False, error="boom")
    inbox.refresh()
    assert not InboxEntry.objects.exists()
    assert inbox.notify(send=channel) == 0 and channel.sent == []


def test_a_change_moves_the_stamp_so_an_open_now_tab_refreshes() -> None:
    before = current_stamp()
    held_task()
    inbox.refresh()
    assert current_stamp() > before
    steady = current_stamp()
    inbox.refresh()
    assert current_stamp() == steady


def test_failure_notifies_once_until_it_changes(channel: Channel) -> None:
    task = held_task()
    inbox.refresh()
    assert inbox.notify(send=channel) == 1
    inbox.refresh()
    assert inbox.notify(send=channel) == 0
    Task.objects.filter(pk=task.pk).update(reason="Lost again, differently.")
    inbox.refresh()
    assert inbox.notify(send=channel) == 1


def test_a_failed_send_is_retried_and_a_return_notifies_again(channel: Channel) -> None:
    task = held_task()
    inbox.refresh()

    def down(*args: Any) -> None:
        raise OSError("channel down")

    assert inbox.notify(send=down) == 0
    assert inbox.notify(send=channel) == 1
    Task.objects.filter(pk=task.pk).update(recovery=Task.Recovery.NONE)
    inbox.refresh()
    Task.objects.filter(pk=task.pk).update(recovery=Task.Recovery.OWNER_ACTION)
    inbox.refresh()
    assert inbox.notify(send=channel) == 1


def test_recovery_alone_does_not_notify(channel: Channel) -> None:
    Task.objects.create(repo=REPO, number=1, request_id="issue", status=Task.Status.RUNNING, recovery=Task.Recovery.WAITING_TO_RESUME)
    inbox.refresh()
    assert inbox.notify(send=channel) == 0


def test_security_is_immediate_but_a_young_incident_waits(channel: Channel) -> None:
    item(1, "security", labels=["severity:high"])
    item(2, "security", labels=["low"])
    item(3, "incident")
    now = timezone.now()
    inbox.refresh(now=now)
    assert inbox.notify(now=now, send=channel) == 1 and channel.sent[0][2] is True
    later = now + inbox.INCIDENT_GRACE
    assert inbox.notify(now=later, send=channel) == 1


def test_messages_carry_no_private_detail(channel: Channel) -> None:
    held_task()
    inbox.refresh()
    inbox.notify(send=channel)
    title, body, _ = channel.sent[0]
    assert "Private" not in title + body and "Lost during" not in body and "secret-topic" not in body
    assert f"{REPO}#7" in body
    assert inbox.redact("see https://x.io/a?t=1 token ghp_abc123 me@x.io") == "see [redacted] token [redacted] me@x.io".replace("me@x.io", "[redacted]")


def test_unconfigured_channel_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FACTORY_NOTIFY_URL", raising=False)
    monkeypatch.delenv("FACTORY_NOTIFY_URL_FILE", raising=False)
    held_task()
    inbox.refresh()
    assert inbox.notify(send=lambda *a: pytest.fail("sent")) == 0


def test_controls_show_consequences_and_only_valid_ones() -> None:
    task = held_task(unconfirmed_write=True)
    inbox.refresh()
    entry = InboxEntry.objects.get()
    by = {c.action: c for c in inbox.controls(entry)}
    assert set(by) == {"resume", "cancel"} and "twice" in by["resume"].consequence
    Task.objects.filter(pk=task.pk).update(recovery=Task.Recovery.NONE)
    assert {c.action for c in inbox.controls(entry)} == {"cancel"}
    Task.objects.filter(pk=task.pk).update(status=Task.Status.DONE)
    assert inbox.controls(entry) == []


@pytest.fixture
def web(settings: Settings) -> WebClient:
    settings.DEBUG = True
    settings.CANONICAL_HOST = "testserver"
    return WebClient(headers={"Origin": "http://testserver"})


def test_confirmation_page_precedes_the_action(web: WebClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[str] = []
    monkeypatch.setattr(worker, "stop", stopped.append)
    task = held_task(worker_ref="9:1")
    inbox.refresh()
    entry = InboxEntry.objects.get()
    page = web.get(f"/needs/{entry.id}/cancel")
    assert page.status_code == 200 and b"Stops its worker" in page.content
    assert Task.objects.get(pk=task.pk).status == Task.Status.RUNNING
    assert web.post(f"/needs/{entry.id}/cancel", headers={"Origin": "http://evil.example"}).status_code == 403
    assert web.post(f"/needs/{entry.id}/cancel").status_code == 302
    assert Task.objects.get(pk=task.pk).status == Task.Status.CANCELLED and stopped == ["9:1"]
    assert AuditEntry.objects.get(action="inbox_cancel").granted


def test_resume_hands_the_task_back_to_the_scheduler(web: WebClient) -> None:
    task = held_task()
    inbox.refresh()
    entry = InboxEntry.objects.get()
    assert web.post(f"/needs/{entry.id}/resume").status_code == 302
    assert Task.objects.get(pk=task.pk).recovery == Task.Recovery.WAITING_TO_RESUME
    # A stale confirmation is refused and audited as denied.
    assert web.post(f"/needs/{entry.id}/resume").status_code == 409
    assert AuditEntry.objects.filter(action="inbox_resume", granted=False).count() == 1
    assert not scheduler.owner_resume(task.pk)


def test_now_shows_the_needs_you_list_with_controls_and_the_count(web: WebClient) -> None:
    held_task()
    item(7, "agent_pr", ci_state="green")
    page = web.get("/").content.decode()
    assert "Needs you · 1" in page and "Resume once" in page and "Cancel the Task" in page
    assert "hx-swap-oob" not in page
    partial = web.get("/now/body").content.decode()
    assert 'hx-swap-oob="outerHTML:.tabs .n">1</span>' in partial
    assert "(1)</title>" in partial
    assert web.get("/inbox").status_code == 404


def lapsed_claim(subject: str = "implementation:#12") -> Any:
    from core import sessions
    from core.models import WorkClaim

    row = sessions.claim("sess-1", REPO, *subject.split(":"))
    assert row
    WorkClaim.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    sessions.expire_due()
    return WorkClaim.objects.get(pk=row.pk)


def test_a_reconciling_claim_needs_the_owner_with_what_the_holder_left_and_is_notified_once(channel: Channel) -> None:
    item(30, "agent_pr", ci_state="pending", branch="agent/12", origin_repo=REPO, origin_number=12)
    row = lapsed_claim()
    found = groups()
    entry = next(e for n in found for e, _, _ in n.entries if e.key == f"claim:{row.pk}")
    assert "implementation:#12" in entry.title and "sess-1" in entry.title
    assert "open PR #30 on agent/12" in entry.summary
    assert inbox.notify(send=channel) == 1
    inbox.refresh()
    assert inbox.notify(send=channel) == 0
    assert "Private" not in channel.sent[0][1] and "sess-1" not in channel.sent[0][1]


def test_the_owner_reconciles_a_claim_from_needs_you_and_frees_the_subject(web: WebClient) -> None:
    from core import sessions
    from core.models import WorkClaim

    row = lapsed_claim()
    assert not sessions.claim("other", REPO, "implementation", "#12")
    inbox.refresh()
    entry = InboxEntry.objects.get(key=f"claim:{row.pk}")
    assert b'name="outcome"' in web.get(f"/needs/{entry.id}/reconcile").content
    assert web.post(f"/needs/{entry.id}/reconcile", {"outcome": " "}).status_code == 409
    assert WorkClaim.objects.get(pk=row.pk).status == WorkClaim.Status.RECONCILING
    assert web.post(f"/needs/{entry.id}/reconcile", {"outcome": "Branch had nothing; start over."}).status_code == 302
    done = WorkClaim.objects.get(pk=row.pk)
    assert done.status == WorkClaim.Status.RELEASED and done.outcome == "Branch had nothing; start over."
    assert sessions.claim("other", REPO, "implementation", "#12")
    assert [a.granted for a in AuditEntry.objects.filter(action="inbox_reconcile").order_by("id")] == [False, True]
    assert InboxEntry.objects.get(pk=entry.pk).resolved_at is not None
