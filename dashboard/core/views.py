from dataclasses import dataclass

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render


@dataclass(frozen=True)
class Tab:
    key: str
    label: str
    url: str


TABS = [
    Tab("now", "Now", "/"),
    Tab("activity", "Activity", "/activity"),
    Tab("metrics", "Metrics", "/metrics"),
    Tab("report", "Report", "/report"),
]


def _tab(request: HttpRequest, key: str) -> HttpResponse:
    tab = next((t for t in TABS if t.key == key), None)
    if tab is None:
        raise Http404
    # No collected data yet: the Now tab will supply the waiting count, and collect the stamp.
    context = {"tabs": TABS, "tab": tab, "waiting": 0, "collected_at": None, "repos": 0, "collected_ago": 0}
    return render(request, "core/empty.html", context)


def now(request: HttpRequest) -> HttpResponse:
    return _tab(request, "now")


def activity(request: HttpRequest) -> HttpResponse:
    return _tab(request, "activity")


def metrics(request: HttpRequest) -> HttpResponse:
    return _tab(request, "metrics")


def report(request: HttpRequest) -> HttpResponse:
    return _tab(request, "report")


def healthz(request: HttpRequest) -> HttpResponse:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return HttpResponse("database unavailable", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")
