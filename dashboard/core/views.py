from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import numbers
from .charts import (
    Lane,
    ScatterChart,
    ScatterPoint,
    Series,
    StackedChart,
    category_bins,
    format_duration,
    lead_time_chart,
    median,
    percentile,
    stacked_chart,
)
from .local import configured_apps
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


def _charts(data: numbers.FactoryNumbers) -> list[StackedChart | ScatterChart]:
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
    return [run_chart, pr_chart, _lead_chart(data), _cost_chart(data), _rounds_chart(data), _deploy_chart(data)]


def _lead_chart(data: numbers.FactoryNumbers) -> ScatterChart:
    w, leads = data.window, data.lead_times
    seconds = [lt.seconds for lt in leads]
    if leads:
        headline = f"median {format_duration(median(seconds))} · 90% within {format_duration(percentile(seconds, 0.9))} · {len(leads)} Agent PRs"
    else:
        headline = "No Agent PRs deployed in this window"
    return lead_time_chart(
        title="Lead time, filed → deployed",
        headline=headline,
        aria=f"Lead time per Agent PR on a log axis: {headline}",
        first=w.first,
        last=w.last,
        grain=w.grain,
        bins=w.bins,
        points=[ScatterPoint(lt.end, lt.seconds, lt.name, lt.ends_at) for lt in leads],
        color="var(--run-implement)",
    )


def _cost_chart(data: numbers.FactoryNumbers) -> StackedChart:
    w = data.window
    total = sum(sum(v) for v in data.cost.values())
    merged = sum(data.pr_outcomes.merged)
    per_pr = f"${total / merged:.2f} per merged Agent PR" if merged else "no merged Agent PRs"
    headline = f"${total:.2f} estimated · {per_pr}"
    return stacked_chart(
        title="Estimated cost",
        headline=headline,
        aria=f"Estimated cost per {w.grain} by Run kind: {headline}",
        grain=w.grain,
        bins=w.bins,
        series=[Series(name, RUN_COLORS[i], data.cost[name]) for i, (name, _) in enumerate(numbers.RUN_KIND_GROUPS)],
        tick_fmt=lambda v: f"${v:g}",
        value_fmt=lambda v: f"${v:.2f}",
    )


def _rounds_chart(data: numbers.FactoryNumbers) -> StackedChart:
    r = data.rounds
    labels = [str(n) for n in range(numbers.ROUNDS_TOP)] + [f"{numbers.ROUNDS_TOP}+"]
    headline = f"{r.per_pr:.1f} Rounds per Agent PR · {r.past_limit} past the limit of {numbers.ROUND_LIMIT}"
    return stacked_chart(
        title="Rounds per Agent PR",
        headline=headline,
        aria=f"Agent PRs by Rounds taken, 0 to {labels[-1]}: {headline}",
        grain="category",
        bins=category_bins(labels, [f"{n} {'Round' if n == '1' else 'Rounds'}" for n in labels]),
        series=[Series("Agent PRs", "var(--run-steward)", r.buckets)],
        caps=True,
        divider_after=numbers.ROUND_LIMIT,
        divider_label=f"steward stops after {numbers.ROUND_LIMIT} (ADR 0011)",
    )


def _deploy_chart(data: numbers.FactoryNumbers) -> StackedChart:
    w, d = data.window, data.deploys
    deployed, failed, incidents = sum(d.deployed), sum(d.failed), sum(d.incidents)
    headline = f"{deployed} deployed · {failed} failed or skipped · {incidents} {'Incident' if incidents == 1 else 'Incidents'}"
    return stacked_chart(
        title="Deploys and Incidents",
        headline=headline,
        aria=f"Deploys per {w.grain}: {headline}",
        grain=w.grain,
        bins=w.bins,
        series=[Series("Deployed", "var(--good)", d.deployed), Series("Failed or skipped", "var(--bad)", d.failed)],
        lanes=[Lane("Incidents", "diamond", "var(--bad)", d.incidents)],
    )


def metrics(request: HttpRequest) -> HttpResponse:
    names = numbers.repo_names()
    selected = [r for r in names if r in request.GET.getlist("repo")]
    window = numbers.make_window(request.GET.get("window", ""), timezone.now().date(), numbers.earliest_day())
    data = numbers.factory_numbers(window, selected, configured_apps())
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
