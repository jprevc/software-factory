"""Refuses anyone but the Owner, and redirects a request that came by any name but the canonical host to it."""

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect

EXEMPT_PATHS = {"/healthz", "/github/notify"}  # the signed receiver is reached by GitHub under any name
LOCAL_PEERS = {"127.0.0.1", "::1"}
IDENTITY_HEADER = "Tailscale-User-Login"


class OwnerMiddleware:
    """Let only the Owner through: the trusted proxy (Tailscale Serve) must have sent the verified Owner login.

    Fails closed: with no FACTORY_OWNER_LOGIN configured nobody gets in. A request that did not arrive from a trusted proxy address is
    refused whatever headers it carries, so a direct request to the backend cannot spoof the identity. /healthz carries no data, and
    /api/report is the host's own unattended reader: it is served to a loopback peer that carries no proxy identity (a request relayed by the proxy always carries one) and needs none. Denials are a bare 403
    with no body, so they disclose nothing and run no view.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Returns the response when the request is allowed, else an empty 403 before any view runs."""
        if settings.DEBUG or request.path in EXEMPT_PATHS:
            return self.get_response(request)
        peer = request.META.get("REMOTE_ADDR", "")
        if request.path == "/api/report" and peer in LOCAL_PEERS and IDENTITY_HEADER not in request.headers:
            return self.get_response(request)
        owner = settings.OWNER_LOGIN
        if owner and peer in settings.TRUSTED_PROXIES and request.headers.get(IDENTITY_HEADER) == owner:
            return self.get_response(request)
        return HttpResponse(status=403)


class CanonicalHostMiddleware:
    """Send any host other than the canonical one to it, so the Owner has one address (issue 15)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Returns the response, or a permanent redirect to the canonical host when the request came by another name (health checks excepted)."""
        if request.path in EXEMPT_PATHS or request.get_host() == settings.CANONICAL_HOST:
            return self.get_response(request)
        return HttpResponsePermanentRedirect(f"http://{settings.CANONICAL_HOST}{request.get_full_path()}")
