import json
import os
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from .linestatus import line_status, stale_error
from .models import Collection
from .pipeline import pipeline, waiting_on_you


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


def load_config() -> dict[str, Any]:
    """apps.json, as `manage.py collect` reads it; empty when the dashboard can't see it."""
    path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
    try:
        cfg = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _tab(request: HttpRequest, key: str, template: str = "core/empty.html", extra: dict[str, Any] | None = None) -> HttpResponse:
    tab = next((t for t in TABS if t.key == key), None)
    if tab is None:
        raise Http404
    now, cfg = timezone.now(), load_config()
    rows = pipeline(cfg, now)  # every tab shows the waiting count
    waiting = waiting_on_you(rows, now)
    context: dict[str, Any] = {"tabs": TABS, "tab": tab, "waiting": len(waiting), "collected_at": None, "repos": 0, "collected_ago": 0}
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    if latest:
        done = latest.started_at + timedelta(seconds=latest.duration_s)
        context.update(collected_at=done, repos=latest.repos, collected_ago=max(0, int((timezone.now() - done).total_seconds())))
    if key == "now":
        context.update(waiting_rows=waiting, flight_rows=rows, lines=line_status(cfg), stale=stale_error(now))
    return render(request, template, context)


def now(request: HttpRequest) -> HttpResponse:
    return _tab(request, "now", "core/now.html")


def now_body(request: HttpRequest) -> HttpResponse:
    """The Now tab's body alone, which htmx swaps in every 15 s."""
    return _tab(request, "now", "core/now_body.html")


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
