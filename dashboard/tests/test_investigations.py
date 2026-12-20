from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from core.models import Investigation, Task

pytestmark = [pytest.mark.django_db]

HOST = "bosgame:8600"


def make(area: str, outcome: str, **fields: object) -> Investigation:
    """Stores one Investigation made a day ago."""
    return Investigation.objects.create(repo="jprevc/app", area=area, revision="abcdef1234567890", evidence_hash="h", outcome=outcome, reason=f"why {area}", created_at=timezone.now() - timedelta(days=1), **fields)


def page() -> str:
    response = Client().get("/investigations", HTTP_HOST=HOST, REMOTE_ADDR="127.0.0.1")
    assert response.status_code == 200
    return response.content.decode()


def test_an_empty_page_says_so() -> None:
    assert "No Investigations yet" in page()


def test_each_investigation_shows_its_outcome_reason_revision_and_revisit_date() -> None:
    inv = make("docs/", "nothing")
    html = page()
    assert "jprevc/app" in html and "docs/" in html and "nothing" in html and "why docs/" in html
    assert "abcdef1234" in html
    assert f"{inv.created_at + timedelta(days=7):%-d %b %Y}" in html


def test_a_proposal_links_to_its_task() -> None:
    task = Task.objects.create(repo="jprevc/app", number=9, request_id="issue")
    make("src/", "proposed", task=task)
    assert 'href="https://github.com/jprevc/app/issues/9"' in page()


def test_an_unanswered_question_points_to_the_inbox() -> None:
    make("api/", "asked", question="Should we drop v1?")
    assert "Inbox: Should we drop v1?" in page()


@pytest.mark.owner_gate
def test_only_the_owner_is_let_in(settings) -> None:  # type: ignore[no-untyped-def]
    settings.OWNER_LOGIN = "owner@example.com"
    settings.TRUSTED_PROXIES = {"127.0.0.1", "::1"}
    make("docs/", "nothing")
    for login in (None, "someone@example.com"):
        headers = {"Tailscale-User-Login": login} if login else {}
        response = Client().get("/investigations", headers=headers, HTTP_HOST=HOST, REMOTE_ADDR="127.0.0.1")
        assert response.status_code == 403
        assert b"docs/" not in response.content
