"""Redirects a request that came by any name but the canonical host to it."""

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect

EXEMPT_PATHS = {"/healthz", "/github/notify"}  # the signed receiver is reached by GitHub under any name


class CanonicalHostMiddleware:
    """Send any host other than the canonical one to it, so the Owner has one address (issue 15)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Returns the response, or a permanent redirect to the canonical host when the request came by another name (health checks excepted)."""
        if request.path in EXEMPT_PATHS or request.get_host() == settings.CANONICAL_HOST:
            return self.get_response(request)
        return HttpResponsePermanentRedirect(f"http://{settings.CANONICAL_HOST}{request.get_full_path()}")
