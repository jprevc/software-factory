"""The Owner gate: only the trusted proxy's verified Owner login gets in; denials mutate and disclose nothing."""

from typing import Any

import pytest
from django.test import Client
from pytest_django.fixtures import Settings

from core.models import DisplaySettings

pytestmark = [pytest.mark.django_db, pytest.mark.owner_gate]
HOST = "bosgame:8600"
ORIGIN = f"http://{HOST}"
OWNER = "owner@example.com"
PEER = "127.0.0.1"
SAVE = {"reset": "1"}


@pytest.fixture(autouse=True)
def owner(settings: Settings) -> None:
    settings.OWNER_LOGIN = OWNER
    settings.TRUSTED_PROXIES = {"127.0.0.1", "::1"}


def get(path: str, login: str | None, peer: str = "127.0.0.1") -> Any:
    headers = {"Tailscale-User-Login": login} if login else {}
    return Client().get(path, headers=headers, HTTP_HOST=HOST, REMOTE_ADDR=peer)


@pytest.mark.parametrize("path", ["/", "/activity", "/metrics", "/report", "/config", "/evaluation", "/investigations"])
def test_the_owner_through_the_proxy_is_let_in(path: str) -> None:
    assert get(path, OWNER).status_code == 200


@pytest.mark.parametrize("login", [None, "", "someone@example.com", OWNER.upper()])
def test_another_identity_or_none_is_refused_with_no_body(login: str | None) -> None:
    response = get("/", login)
    assert response.status_code == 403
    assert response.content == b""


def test_a_spoofed_header_from_outside_the_proxy_is_refused() -> None:
    assert get("/", OWNER, peer="192.168.1.50").status_code == 403
    assert get("/config", OWNER, peer="100.64.0.7").status_code == 403


def test_nobody_is_let_in_when_no_owner_is_configured(settings: Settings) -> None:
    settings.OWNER_LOGIN = ""
    assert get("/", "").status_code == 403


def test_a_refused_write_changes_nothing() -> None:
    DisplaySettings.objects.update_or_create(id=1, defaults={"fold_after": 7})
    for login, peer in [("someone@example.com", "127.0.0.1"), (OWNER, "192.168.1.50"), (None, "127.0.0.1")]:
        headers = {"Tailscale-User-Login": login} if login else {}
        response = Client().post("/config", SAVE, headers=headers, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN, REMOTE_ADDR=peer)
        assert response.status_code == 403
    assert DisplaySettings.objects.get(id=1).fold_after == 7


def test_the_owner_can_write_through_the_proxy() -> None:
    DisplaySettings.objects.update_or_create(id=1, defaults={"fold_after": 7})
    response = Client().post("/config", SAVE, headers={"Tailscale-User-Login": OWNER}, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN, REMOTE_ADDR=PEER)
    assert response.status_code == 200
    assert not DisplaySettings.objects.filter(id=1).exists()


def test_healthz_needs_no_identity() -> None:
    assert get("/healthz", None, peer="192.168.1.50").status_code == 200


def test_the_unattended_report_reader_is_loopback_only() -> None:
    path = "/api/report?since=2026-01-01&until=2026-01-07"
    assert get(path, None).status_code == 200
    assert get(path, None, peer="192.168.1.50").status_code == 403
    assert get(path, "someone@example.com").status_code == 403  # relayed by the proxy for another tailnet user
    assert get(path, OWNER).status_code == 200


def test_the_dashboard_has_no_notification_receiver() -> None:
    # The signed Ping receiver is host/factory-ping, a separate service: no dashboard route takes webhooks, so the Owner gate never covers it.
    assert get("/github", OWNER).status_code == 404


def test_only_the_owner_can_reconcile_a_claim() -> None:
    from django.utils import timezone

    from core.models import InboxEntry, WorkClaim

    row = WorkClaim.objects.create(repo="r/a", subject="implementation:#1", kind="implementation", holder="s", status="reconciling",
                                   claimed_at=timezone.now(), expires_at=timezone.now())
    entry = InboxEntry.objects.create(key=f"claim:{row.pk}", kind="claim", repo="r/a", number=1, first_seen_at=timezone.now())
    denied = Client().post(f"/needs/{entry.pk}/reconcile", {"outcome": "x"}, headers={"Tailscale-User-Login": "someone@example.com", "Origin": ORIGIN},
                           HTTP_HOST=HOST, REMOTE_ADDR=PEER)
    assert denied.status_code == 403
    assert WorkClaim.objects.get(pk=row.pk).status == "reconciling"


def test_only_the_owner_can_pause_discovery() -> None:
    from core import initiative

    for login, peer in [("someone@example.com", PEER), (None, PEER), (OWNER, "192.168.1.50")]:
        headers = {"Tailscale-User-Login": login} if login else {}
        response = Client().post("/tasks/discovery", {"action": "pause"}, headers=headers, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN, REMOTE_ADDR=peer)
        assert response.status_code == 403
    assert not initiative.discovery_paused()
    allowed = Client().post("/tasks/discovery", {"action": "pause"}, headers={"Tailscale-User-Login": OWNER}, HTTP_HOST=HOST, HTTP_ORIGIN=ORIGIN, REMOTE_ADDR=PEER)
    assert allowed.status_code == 302 and initiative.discovery_paused()
