from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import activity as act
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


def _shell(key: str) -> dict[str, Any]:
    tab = next((t for t in TABS if t.key == key), None)
    if tab is None:
        raise Http404
    # The Now tab will supply the waiting count.
    context: dict[str, Any] = {"tabs": TABS, "tab": tab, "waiting": 0, "collected_at": None, "repos": 0, "collected_ago": 0}
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    if latest:
        done = latest.started_at + timedelta(seconds=latest.duration_s)
        context.update(collected_at=done, repos=latest.repos, collected_ago=max(0, int((timezone.now() - done).total_seconds())))
    return context


def _tab(request: HttpRequest, key: str) -> HttpResponse:
    return render(request, "core/empty.html", _shell(key))


def now(request: HttpRequest) -> HttpResponse:
    return _tab(request, "now")


def activity(request: HttpRequest) -> HttpResponse:
    """The Journeys layout. `part=list` is the polled body, `part=more` the next page of rows."""
    now_ = timezone.now()
    query = act.parse_query(request.GET)
    every = act.build_threads(now_, act.load_apps())
    threads = [t for t in every if query.matches(t, now_)]
    part = request.GET.get("part", "")
    try:
        offset = max(0, int(request.GET.get("offset", 0)))
        shown = min(500, max(act.PAGE, int(request.GET.get("shown", 0))))
    except ValueError:
        offset, shown = 0, act.PAGE
    opened = frozenset(k for k in request.GET.get("open", "").split(",") if k)
    start, count = (offset, act.PAGE) if part == "more" else (0, shown)
    rows = act.rows_for(threads, start, count, now_)
    end = start + len(rows)
    context: dict[str, Any] = {
        "rows": rows, "opened": opened,
        "next_offset": end, "older": max(0, len(threads) - end), "more": min(act.PAGE, max(0, len(threads) - end)),
        "count": len(threads), "event_count": sum(t.event_count for t in threads),
        "kind_chips": [(k, k in query.kinds, query.link(kinds=act.toggled(query.kinds, k))) for k in act.KINDS],
        "repo_chips": [(act.short(r), r in query.repos, query.link(repos=act.toggled(query.repos, r))) for r in sorted({r for t in every for r in t.repos})],
        "window_chips": [(w, label, w == query.window, query.link(window=w)) for w, (label, _) in act.WINDOWS.items()],
        "clear": query.link(kinds=frozenset(), repos=frozenset()) if query.kinds or query.repos else "",
        "base_query": query.link()[1:],
    }
    if part == "more":
        return render(request, "core/activity_more.html", context)
    if part == "list":
        return render(request, "core/activity_list.html", context)
    context.update(_shell("activity"))
    return render(request, "core/activity.html", context)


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
