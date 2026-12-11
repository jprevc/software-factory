from django.db import connection
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

TABS = ["Now", "Activity", "Metrics", "Report"]


def index(request: HttpRequest) -> HttpResponse:
    return render(request, "core/index.html", {"tabs": TABS})


def healthz(request: HttpRequest) -> HttpResponse:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return HttpResponse("database unavailable", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")
