from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import numbers
from . import report as rep
from .charts import Lane, Series, StackedChart, stacked_chart
from .models import Collection, Report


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


def _context(key: str) -> dict[str, Any]:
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
    return render(request, "core/empty.html", _context(key))


def now(request: HttpRequest) -> HttpResponse:
    return _tab(request, "now")


def activity(request: HttpRequest) -> HttpResponse:
    return _tab(request, "activity")


RUN_COLORS = ["var(--run-triage)", "var(--run-implement)", "var(--run-steward)", "var(--run-audit)"]


def _url(window: str, repos: list[str]) -> str:
    query = {"window": window} if window != numbers.DEFAULT_WINDOW else {}
    params = [*query.items(), *(("repo", r) for r in repos)]
    return "/metrics" + (f"?{urlencode(params)}" if params else "")


def _charts(data: numbers.FactoryNumbers) -> list[StackedChart]:
    w, runs, prs = data.window, data.runs, data.pr_outcomes
    stuck, asked = sum(runs.stuck), sum(runs.asked_you)
    run_chart = stacked_chart(
        title="Runs",
        headline=f"{runs.total} Runs · {stuck} stuck · {asked} asked you",
        aria=f"Runs per {w.grain} by kind: {runs.total} Runs, {stuck} stuck, {asked} asked you",
        grain=w.grain,
        bins=w.bins,
        series=[Series(name, RUN_COLORS[i], runs.by_kind[name]) for i, (name, _) in enumerate(numbers.RUN_KIND_GROUPS)],
        lanes=[Lane("Stuck", "dot", "var(--bad)", runs.stuck), Lane("Asked you", "ring", "var(--you)", runs.asked_you)],
    )
    merged, closed = sum(prs.merged), sum(prs.closed)
    pr_chart = stacked_chart(
        title="Agent PR outcomes",
        headline=f"{merged} merged · {closed} closed unmerged · {prs.open} open",
        aria=f"Agent PRs closed per {w.grain}: {merged} merged, {closed} closed unmerged, {prs.open} open",
        grain=w.grain,
        bins=w.bins,
        series=[Series("Merged", "var(--good)", prs.merged), Series("Closed unmerged", "var(--track)", prs.closed)],
    )
    return [run_chart, pr_chart]


def metrics(request: HttpRequest) -> HttpResponse:
    names = numbers.repo_names()
    selected = [r for r in names if r in request.GET.getlist("repo")]
    window = numbers.make_window(request.GET.get("window", ""), timezone.now().date(), numbers.earliest_day())
    data = numbers.factory_numbers(window, selected)
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    ago = None
    if latest:
        done = latest.started_at + timedelta(seconds=latest.duration_s)
        ago = max(0, int((timezone.now() - done).total_seconds() // 60))
    context = _context("metrics")
    context |= {
        "windows": [
            {"label": label, "url": _url(key, selected), "current": key == window.key}
            for key, label in (("7d", "7 d"), ("30d", "30 d"), ("90d", "90 d"), ("all", "All"))
        ],
        "repo_chips": [
            {"name": n, "on": n in selected, "url": _url(window.key, [r for r in names if (r in selected) != (r == n)])}
            for n in names
        ],
        "repo_selected": bool(selected),
        "clear_url": _url(window.key, []),
        "range_text": f"{window.first:%-d %b} – {window.last:%-d %b} · by {window.grain}",
        "collected_ago_min": ago,
        "charts": _charts(data),
    }
    return render(request, "core/metrics.html", context)


def _census(reports: list[Report], index: int | None, live: dict[str, float]) -> list[tuple[str, str]]:
    """The one-line summary: factory numbers, then sessions where a Report holds them."""
    def get(key: str) -> float | None:
        return live.get(key) if index is None else rep.value_of(reports[index], key)

    items = [("runs", "runs"), ("cost estimate", "cost"), ("Agent PRs merged", "merged"),
             ("PR-to-merge median", "median_hours_to_merge")]
    if index is not None:
        items += [("sessions", "sessions"), ("input tokens", "input_tokens"), ("tool results over 20k", "big_results")]
    return [(label, rep.fmt(key, get(key))) for label, key in items]


def _ledger(reports: list[Report], selected: str | None, shown: int) -> tuple[list[rep.LedgerRow], list[rep.LedgerRow]]:
    weeks = list(rep.ledger_rows(reports, selected).values())
    return [r for w in weeks[:shown] for r in w], [r for w in weeks[shown:] for r in w]


def report(request: HttpRequest) -> HttpResponse:
    reports = list(Report.objects.order_by("week"))
    param = request.GET.get("week", "")
    now = param == rep.NOW
    index = None if now or not reports else next((i for i, r in enumerate(reports) if r.week == param), len(reports) - 1)
    chosen = reports[index] if index is not None else None
    start, end = rep.period(chosen) if chosen else ((reports[-1].filed_at if reports else None), timezone.now())
    evidence = rep.factory_evidence(start, end)
    factory_rows, session_rows = rep.board(reports, index, evidence.totals, with_sessions=True)
    chips, earlier, later = rep.picker(reports, index)
    detail = chosen.detail if chosen and isinstance(chosen.detail, dict) else {}
    if detail:
        detail = {**detail, "largest": [[p, h, rep.fmt("input_tokens", n), q, c] for p, h, n, q, c in detail.get("largest", [])]}
    visible, older = _ledger(reports, chosen.week if chosen else None, rep.LEDGER_WEEKS)
    unexplained = (chosen.audit.get("unexplained") or []) if chosen and chosen.audit is not None else None
    context = _context("report") | {
        "now": now, "empty": not reports and not now, "report": chosen, "chips": chips, "earlier": earlier, "later": later,
        "week_text": rep.week_label(chosen.week) if chosen else "", "census": _census(reports, index, evidence.totals),
        "rows": visible, "older_url": f"/report/older?week={chosen.week if chosen else rep.NOW}" if older else "",
        "unexplained": unexplained, "factory_rows": factory_rows, "session_rows": session_rows,
        "evidence": evidence, "detail": detail,
        "board_ref": f"{numbers.short_repo(chosen.work_item.repo)}#{chosen.work_item.number}" if chosen and chosen.work_item else "",
    }
    return render(request, "core/report.html", context)


def report_older(request: HttpRequest) -> HttpResponse:
    """The ledger rows past the first eight weeks, for htmx to append."""
    reports = list(Report.objects.order_by("week"))
    week = request.GET.get("week", "")
    _, older = _ledger(reports, week if week != rep.NOW else None, rep.LEDGER_WEEKS)
    return render(request, "core/report/ledger_rows.html", {"rows": older})


def healthz(request: HttpRequest) -> HttpResponse:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return HttpResponse("database unavailable", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")
