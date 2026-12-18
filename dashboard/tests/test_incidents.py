from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from pytest_django.fixtures import Settings

from core import inbox, incidents, policy
from core.models import Collection, InboxEntry, Incident, Task

pytestmark = pytest.mark.django_db
REPO = "jprevc/app"
GOOD: dict[str, Any] = {"title": "Scrape yields no listings", "summary": "The parser returns an empty list after the site changed its markup.",
                        "expected": "At least one listing per run.", "reproduction": "Run parse() on tests/fixtures/page.html.", "files": ["app/parser.py"]}


@pytest.fixture(autouse=True)
def fresh_collection() -> None:
    Collection.objects.create(started_at=timezone.now(), ok=True)


def sustained(signal: str = "empty-scrape", **kw: Any) -> Incident:
    now = timezone.now() - timedelta(hours=2)
    for minute in (0, 10, 20):
        found = incidents.observe(REPO, signal, now=now + timedelta(minutes=minute), **kw)
    return found


def test_repeats_group_into_one_incident_and_route_by_cheap_checks() -> None:
    now = timezone.now()
    first = incidents.observe(REPO, "empty-scrape", now=now)
    assert (first.route, first.observations) == ("observation", 1)
    incidents.observe(REPO, "empty-scrape", now=now + timedelta(minutes=1))
    quick = incidents.observe(REPO, "empty-scrape", now=now + timedelta(minutes=2))
    assert (quick.route, Incident.objects.count()) == ("observation", 1)  # many, but not for long enough
    assert sustained("other-signal").route == "investigation"


def test_a_quiet_unsustained_incident_is_dismissed_and_a_return_starts_afresh() -> None:
    now = timezone.now()
    incidents.observe(REPO, "blip", now=now - timedelta(days=2))
    assert incidents.sweep(now=now) == 1
    assert Incident.objects.get().route == "dismissal"
    again = incidents.observe(REPO, "blip", now=now)
    assert (again.route, again.observations) == ("observation", 1)


@pytest.mark.parametrize(("outcome", "route"), [("instrument", "instrumentation"), ("dismiss", "dismissal"), ("decide", "owner")])
def test_analyst_outcomes_route(outcome: str, route: str) -> None:
    assert incidents.conclude(sustained(), outcome, diagnosis="notes").route == route


def test_a_diagnosis_for_implementation_needs_a_valid_brief_and_keeps_the_diagnosis_private() -> None:
    incident = sustained()
    with pytest.raises(incidents.BriefError):
        incidents.conclude(incident, "diagnosed", brief={**GOOD, "summary": "Fails for user bob@example.com"})
    done = incidents.conclude(incident, "diagnosed", diagnosis="Private reasoning", brief=GOOD, reproduced=True)
    task = incidents.queue_implementation(done)
    assert task.role == "implementation" and task.agent_input == {"brief": {**GOOD, "reproduced": True}}
    assert "Private reasoning" not in str(task.agent_input) and task.request_id == f"incident:{done.pk}"
    assert incidents.queue_implementation(done).pk == task.pk


@pytest.mark.parametrize("bad", [{"extra": "x"}, {"summary": "see https://internal.example/x"}, {"summary": "token ghp_abcdefgh1234"}, {"files": ["../secrets"]},
                                 {"files": ["/etc/passwd"]}, {"title": ""}, {"summary": "read /var/lib/app/data.db"}, {"title": "x" * 500}])
def test_a_brief_with_anything_private_or_off_schema_is_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(incidents.BriefError):
        incidents.validate_brief({**GOOD, **bad})


def test_a_brief_cannot_claim_reproduction_without_one() -> None:
    with pytest.raises(incidents.BriefError):
        incidents.validate_brief({**GOOD, "reproduction": "", "reproduced": True})
    assert incidents.validate_brief({**GOOD, "reproduction": ""})["reproduced"] is False  # diagnosis only


def test_queueing_re_validates_what_is_stored() -> None:
    done = incidents.conclude(sustained(), "diagnosed", brief=GOOD)
    Incident.objects.filter(pk=done.pk).update(brief={**GOOD, "summary": "mail me at a@b.co", "reproduced": False})
    with pytest.raises(incidents.BriefError):
        incidents.queue_implementation(Incident.objects.get(pk=done.pk))
    assert not Task.objects.exists()


def test_the_analyst_role_has_no_public_write_and_security_never_skips_the_owner() -> None:
    assert not {"push_branch", "create_pr", "edit_local"} & policy.ROLE_CAPABILITIES["research"]
    security = incidents.observe(REPO, "leaked-key", kind="security", serious=True)
    assert security.route == "owner"
    with pytest.raises(ValueError, match="Owner"):
        incidents.conclude(security, "diagnosed", brief=GOOD)


def test_an_unresolved_incident_alerts_once_after_the_grace_with_nothing_private(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, str, bool]] = []

    def send(url: str, title: str, body: str, urgent: bool) -> None:
        sent.append((title, body, urgent))

    monkeypatch.setenv("FACTORY_NOTIFY_URL", "http://channel.invalid/x")
    incidents.conclude(sustained(), "instrument", diagnosis="Secret detail")
    inbox.refresh()
    now = timezone.now()
    assert inbox.notify(now=now, send=send) == 0  # within the grace
    later = now + inbox.INCIDENT_GRACE + timedelta(minutes=1)
    assert inbox.notify(now=later, send=send) == 1
    assert inbox.notify(now=later + timedelta(hours=3), send=send) == 0  # deduplicated until it changes
    assert "Secret detail" not in str(sent) and "empty-scrape" not in str(sent)


def test_a_serious_security_finding_alerts_at_once_and_a_resolved_incident_clears(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    sent: list[tuple[str, str, bool]] = []
    monkeypatch.setenv("FACTORY_NOTIFY_URL", "http://channel.invalid/x")
    incident = incidents.observe(REPO, "leaked-key", kind="security", serious=True)
    inbox.refresh()
    entry = InboxEntry.objects.get()
    assert (entry.kind, entry.urgent, "leaked" in entry.title + entry.summary) == ("security", True, False)
    assert inbox.notify(now=timezone.now(), send=lambda url, title, body, urgent: sent.append((title, body, urgent))) == 1
    assert sent[0][2] is True and "leaked" not in str(sent)
    incidents.resolve_incident(incident)
    inbox.refresh()
    assert InboxEntry.objects.get().resolved_at is not None
