from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from .models import Collection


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
    # The Now tab will supply the waiting count.
    context: dict[str, Any] = {"tabs": TABS, "tab": tab, "waiting": 0, "collected_at": None, "repos": 0, "collected_ago": 0}
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    if latest:
        done = latest.started_at + timedelta(seconds=latest.duration_s)
        context.update(collected_at=done, repos=latest.repos, collected_ago=max(0, int((timezone.now() - done).total_seconds())))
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
