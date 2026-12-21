"""The dashboard's pages: one view per tab, and the health check."""

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.forms.models import model_to_dict
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import activity as act
from . import (
    capacity_store,
    discovery,
    evaluation,
    gate,
    inbox,
    initiative,
    learn,
    model_setting,
    numbers,
    policy,
    publication,
    rollout,
    triage,
)
from . import report as rep
from .charts import (
    Lane,
    ScatterChart,
    ScatterPoint,
    Series,
    StackedChart,
    category_bins,
    format_duration,
    lead_time_chart,
    make_bins,
    median,
    percentile,
    stacked_chart,
)
from .collect import bump_stamp, current_stamp
from .config import SETTINGS, ConfigForm, current
from .github import GitHubError, TokenError
from .linestatus import line_status, stale_error
from .local import FACTORY_REPO, configured_apps
from .middleware import IDENTITY_HEADER
from .models import (
    AuditEntry,
    Collection,
    DiscoveryRepo,
    DisplaySettings,
    InboxEntry,
    Investigation,
    Report,
    SchedulerControl,
    SettingsVersion,
    Task,
    Triage,
    WorkItem,
)
from .pipeline import COLUMNS, kanban, left_today, pipeline
from .scheduler import describe
from .tasks import notified_issue, record_delivery, signature_ok
from .usage import HOT, span, usage_block


@dataclass(frozen=True)
class Tab:
    """A tab of the dashboard: its key, label and URL."""

    key: str
    label: str
    url: str


TABS = [
    Tab("now", "Now", "/"),
    Tab("activity", "Activity", "/activity"),
    Tab("metrics", "Metrics", "/metrics"),
    Tab("report", "Report", "/report"),
    Tab("tasks", "Tasks", "/tasks"),
    Tab("evaluation", "Evaluation", "/evaluation"),
    Tab("investigations", "Investigations", "/investigations"),
    Tab("config", "Config", "/config"),
]


def load_config() -> dict[str, Any]:
    """apps.json, as `manage.py collect` reads it; empty when the dashboard can't see it."""
    path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
    try:
        cfg = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


WORKTREE_COOKIE = "worktrees"


def _worktrees(request: HttpRequest) -> bool:
    """Whether this browser opted in to the open-in-worktree action."""
    return request.COOKIES.get(WORKTREE_COOKIE) == "1"



def _context(key: str) -> dict[str, Any]:
    tab = next((t for t in TABS if t.key == key), None)
    if tab is None:
        raise Http404
    now, cfg = timezone.now(), load_config()
    rows = pipeline(cfg, now)  # every tab shows the waiting count
    inbox.refresh(now=now)
    needs = inbox.needs_groups(rows, now)
    waiting = len(needs)
    context: dict[str, Any] = {"tabs": TABS, "tab": tab, "waiting": waiting, "collected_at": None, "repos": 0, "collected_ago": 0}
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    if latest:
        done = latest.started_at + timedelta(seconds=latest.duration_s)
        context.update(collected_at=done, repos=latest.repos, collected_ago=max(0, int((timezone.now() - done).total_seconds())))
    if key == "now":
        context.update(columns=COLUMNS, kanban=kanban(rows, cfg, now), needs=needs, left=left_today(now), lines=line_status(cfg), stale=stale_error(now), usage=usage_block(numbers.latest_usage(), now=now), usage_hot=HOT, capacity=capacity_store.panels(now))
    return context


def now(request: HttpRequest) -> HttpResponse:
    """Returns the Now tab."""
    return render(request, "core/now.html", _context("now") | {"worktrees": _worktrees(request), "stamp": current_stamp()})


def now_body(request: HttpRequest) -> HttpResponse:
    """The Now tab's body alone. The tab asks every second with the stamp it was drawn from: 204 while it hasn't moved."""
    stamp = current_stamp()
    if request.GET.get("stamp") == str(stamp):
        return HttpResponse(status=204)
    return render(request, "core/now_body.html", _context("now") | {"worktrees": _worktrees(request), "stamp": stamp, "partial": True})


def activity(request: HttpRequest) -> HttpResponse:
    """The Journeys layout. `part=list` is the polled body, `part=more` the next page of rows."""
    now_ = timezone.now()
    page = current().activity_page
    query = act.parse_query(request.GET)
    every = act.build_threads(now_, act.load_apps())
    threads = [t for t in every if query.matches(t, now_)]
    part = request.GET.get("part", "")
    try:
        offset = max(0, int(request.GET.get("offset", 0)))
        shown = min(500, max(page, int(request.GET.get("shown", 0))))
    except ValueError:
        offset, shown = 0, page
    opened = frozenset(k for k in request.GET.get("open", "").split(",") if k)
    start, count = (offset, page) if part == "more" else (0, shown)
    rows = act.rows_for(threads, start, count, now_)
    end = start + len(rows)
    context: dict[str, Any] = {
        "rows": rows, "opened": opened,
        "next_offset": end, "older": max(0, len(threads) - end), "more": min(page, max(0, len(threads) - end)),
        "count": len(threads), "event_count": sum(t.event_count for t in threads),
        "kind_chips": [(k, k in query.kinds, query.link(kinds=act.toggled(query.kinds, k))) for k in act.KINDS],
        "repo_chips": [(act.short(r), r in query.repos, query.link(repos=act.toggled(query.repos, r))) for r in sorted({r for t in every for r in t.repos})],
        "window_chips": [(w, label, w == query.window, query.link(window=w)) for w, (label, _) in act.WINDOWS.items()],
        "clear": query.link(kinds=frozenset(), repos=frozenset()) if query.kinds or query.repos else "",
        "base_query": query.link()[1:], "refresh": current().activity_refresh, "worktrees": _worktrees(request),
    }
    if part == "more":
        return render(request, "core/activity_more.html", context)
    if part == "list":
        return render(request, "core/activity_list.html", context)
    context.update(_context("activity"))
    return render(request, "core/activity.html", context)


RUN_COLORS = ["var(--run-triage)", "var(--run-implement)", "var(--run-steward)", "var(--run-audit)"]


def _url(window: str, repos: list[str]) -> str:
    query = {"window": window} if window != numbers.default_window() else {}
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
    """Returns the Metrics tab for the window and repos in the query."""
    names = numbers.repo_names()
    selected = [r for r in names if r in request.GET.getlist("repo")]
    window = numbers.make_window(request.GET.get("window", ""), timezone.now().date(), numbers.earliest_day())
    data = numbers.factory_numbers(window, repos=selected, apps=configured_apps())
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    ago = None
    if latest:
        done = latest.started_at + timedelta(seconds=latest.duration_s)
        ago = max(0, int((timezone.now() - done).total_seconds() // 60))
    context = _context("metrics") | {"worktrees": _worktrees(request)}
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
        "learn": learn.summary(),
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
    """Returns the Report tab for the week in the query, or the live Report."""
    reports = list(Report.objects.order_by("week"))
    param = request.GET.get("week", "")
    now = param == rep.NOW
    index = None if now or not reports else next((i for i, r in enumerate(reports) if r.week == param), len(reports) - 1)
    chosen = reports[index] if index is not None else None
    start, end = rep.period(chosen) if chosen else ((reports[-1].filed_at if reports else None), timezone.now())
    evidence = rep.factory_evidence(start, end)
    factory_rows, session_rows = rep.board(reports, index, evidence.totals, with_sessions=True)
    picked = rep.picker(reports, index)
    detail = chosen.detail if chosen and isinstance(chosen.detail, dict) else {}
    if detail:
        detail = {**detail, "largest": [[p, h, rep.fmt("input_tokens", n), q, c] for p, h, n, q, c in detail.get("largest", [])]}
    visible, older = _ledger(reports, chosen.week if chosen else None, current().ledger_weeks)
    unexplained = (chosen.audit.get("unexplained") or []) if chosen and chosen.audit is not None else None
    context = _context("report") | {
        "now": now, "empty": not reports and not now, "report": chosen, "chips": picked.chips, "earlier": picked.earlier, "later": picked.later,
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
    _, older = _ledger(reports, week if week != rep.NOW else None, current().ledger_weeks)
    return render(request, "core/report/ledger_rows.html", {"rows": older})


def _same_origin(request: HttpRequest) -> bool:
    """Whether the POST comes from a page on the canonical host: its Origin, or without one its Referer."""
    sent = request.headers.get("Origin") or request.headers.get("Referer", "")
    return urlsplit(sent).netloc == settings.CANONICAL_HOST and urlsplit(sent).scheme in ("http", "https")


def _runs_form(*, results: dict[str, str] | None = None) -> dict[str, Any]:
    """The Runs form's state: disabled with a reason, or the live reading and, after a save, each repo's result."""
    reason = model_setting.missing_reason()
    if reason:
        return {"disabled": reason}
    try:
        client = model_setting.make_client()
    except (OSError, subprocess.SubprocessError, TokenError) as e:
        return {"disabled": f"The Dashboard app's token could not be minted: {e}"}
    return {"reading": model_setting.read(client), "choices": model_setting.CHOICES, "results": results}


def _apply_model(value: str | None) -> dict[str, Any]:
    """Write the Model to every repo when `value` differs from the live reading; return the Runs form to show.

    `None` (no field sent, as with a disabled or "Mixed" select) writes nothing; so does an unreadable or disabled form.
    """
    runs = _runs_form()
    if "reading" not in runs or value is None or value not in dict(model_setting.CHOICES):
        return runs
    reading = runs["reading"]
    if reading.error or value == reading.value:
        return runs
    try:
        results = model_setting.save(model_setting.make_client(), value)
    except (OSError, subprocess.SubprocessError, GitHubError) as e:
        results = {"": str(e)}
    return _runs_form(results=results)


def config(request: HttpRequest) -> HttpResponse:
    """The Config tab: GET shows the one form; POST saves every group, or with `reset` restores every default."""
    form = ConfigForm(initial=model_to_dict(current()))
    saved = False
    runs: dict[str, Any] | None = None
    wt = _worktrees(request)
    cookie: bool | None = None
    if request.method == "POST":
        if not _same_origin(request):
            return HttpResponse("Cross-site request refused", status=403)
        if "reset" in request.POST:
            DisplaySettings.objects.filter(id=1).delete()
            bump_stamp()
            form = ConfigForm(initial=model_to_dict(current()))
            saved, cookie = True, False
            runs = _apply_model(model_setting.ACCOUNT_DEFAULT)
        else:
            form = ConfigForm(request.POST)
            if form.is_valid():
                with transaction.atomic():
                    form.save()
                    bump_stamp()
                saved, cookie = True, request.POST.get("worktrees") == "1"
                runs = _apply_model(request.POST.get("model"))
        if cookie is not None:
            wt = cookie
    groups: dict[str, list[dict[str, Any]]] = {}
    for s in SETTINGS:
        groups.setdefault(s.group, []).append({"setting": s, "field": form[s.name]})
    context = _context("config") | {"groups": groups, "saved": saved, "worktrees": wt,
                                    "runs": runs if runs is not None else _runs_form()}
    response = render(request, "core/config.html", context, status=422 if form.errors else 200)
    if cookie:
        response.set_cookie(WORKTREE_COOKIE, "1", max_age=10 * 365 * 86400, samesite="Lax", httponly=True)
    elif cookie is False:
        response.delete_cookie(WORKTREE_COOKIE, samesite="Lax")
    return response


def healthz(request: HttpRequest) -> HttpResponse:
    """Returns "ok" when the database answers, else a 503."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return HttpResponse("database unavailable", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")


def api_report(request: HttpRequest) -> HttpResponse:
    """The weekly Report's factory numbers as JSON, for ``factory-report weekly``. ``since`` and ``until`` are days."""
    try:
        first, last = (date.fromisoformat(request.GET[k]) for k in ("since", "until"))
    except (KeyError, ValueError):
        return JsonResponse({"error": "since and until are required, as YYYY-MM-DD"}, status=400)
    if first > last:
        return JsonResponse({"error": "since is after until"}, status=400)
    if (last - first).days > 366:
        return JsonResponse({"error": "the window is longer than a year"}, status=400)
    binned = make_bins(first, last)
    window = numbers.Window("custom", first, last, binned.grain, binned.bins)
    latest = Collection.objects.filter(ok=True).order_by("-started_at").first()
    board = (
        WorkItem.objects.filter(kind__in=[WorkItem.Kind.REPORT, WorkItem.Kind.RETRO, WorkItem.Kind.INCIDENT])
        .order_by("-kind", "-pk").values_list("repo", flat=True).first()
    )
    reports = list(Report.objects.order_by("-week")[:6])[::-1]
    return JsonResponse({
        "since": first.isoformat(), "until": last.isoformat(),
        "factory": numbers.report_numbers(window),
        "reports": [{"week": r.week, "factory": r.factory, "sessions": r.sessions} for r in reports],
        "board": board,
        "collected_at": (latest.started_at + timedelta(seconds=latest.duration_s)).isoformat() if latest else None,
    })


@csrf_exempt
@require_POST
def notify(request: HttpRequest) -> HttpResponse:
    """The signed notification receiver: 403 unless GitHub's signature matches, else 204 after keeping a wakeup for the issue it names."""
    secret = str(settings.NOTIFY_SECRET).encode()
    if not signature_ok(secret, request.body, request.headers.get("X-Hub-Signature-256", "")):
        return HttpResponse(status=403)
    try:
        payload = json.loads(request.body)
    except ValueError:
        payload = None
    target = notified_issue(request.headers.get("X-GitHub-Event", ""), payload)
    delivery = request.headers.get("X-GitHub-Delivery", "")
    if target and delivery:
        record_delivery(delivery, *target)
    return HttpResponse(status=204)


def tasks(request: HttpRequest) -> HttpResponse:
    """The Tasks tab: every Task with its status and why it is there, the live ones first."""
    context = _context("tasks")
    rows = sorted(Task.objects.all(), key=lambda t: (t.status in ("done", "cancelled"), t.created_at))
    now = timezone.now()
    held = {(r.repo, r.number): (r.question, r.history[-1]["id"] if r.history else "") for r in Triage.objects.exclude(question="")}
    context["tasks"] = [{"task": t, "url": f"https://github.com/{t.repo}/issues/{t.number}", "view": describe(t, now=now), "decision": t.decisions.first(), "waiting": t.status == "queued", "question": held.get((t.repo, t.number), ("", ""))[0], "token": held.get((t.repo, t.number), ("", ""))[1], "waited": span(now - t.created_at)} for t in rows]
    context["control"] = SchedulerControl.objects.filter(pk=1).first()
    context["discovery_paused"] = initiative.discovery_paused()
    context["gate"] = gate.status()
    context["gate_repos"] = sorted(DiscoveryRepo.objects.values_list("repo", flat=True))
    context["gate_reason"] = gate.reason()
    context["rollout_on"] = rollout.is_enabled()
    context["rollout"] = rollout.board()
    context["rollout_held"] = sorted(rollout.control().held)
    context["rollout_paused"] = sorted({e["repo"] for e in context["rollout"] if e["paused"]})
    return render(request, "core/tasks.html", context)


@require_POST
def rollout_control(request: HttpRequest) -> HttpResponse:
    """The Owner's rollout switch, and resuming a held route or a paused repo (the Owner gate covers every route)."""
    if not _same_origin(request):
        return HttpResponse("Cross-site request refused", status=403)
    action, target = request.POST.get("action", ""), request.POST.get("target", "")
    if action in ("start", "pause"):
        rollout.set_enabled(action == "start")
    elif action == "resume-route" and target in rollout.ITEMS:
        rollout.resume_route(target)
    elif action == "resume-repo" and target:
        rollout.resume_repo(target)
    else:
        return HttpResponse("action must be start, pause, resume-route or resume-repo", status=422)
    return redirect("tasks")


@require_POST
def discovery_control(request: HttpRequest) -> HttpResponse:
    """Pauses or resumes discovery as the Owner (the Owner gate covers every route); Tasks and PRs that exist carry on."""
    if not _same_origin(request):
        return HttpResponse("Cross-site request refused", status=403)
    action = request.POST.get("action", "")
    if action not in ("pause", "resume"):
        return HttpResponse("action must be pause or resume", status=422)
    (initiative.pause_discovery if action == "pause" else initiative.resume_discovery)()
    return redirect("tasks")


def retirement_approve(request: HttpRequest) -> HttpResponse:
    """The retirement's one workflow publication: GET shows the exact change and digest; the Owner's POST signs and publishes exactly that.

    The POST names the digest and head the page showed; a change that moved since is refused with nothing signed or pushed.
    """
    outcome = None
    if request.method == "POST":
        if not _same_origin(request):
            return HttpResponse("Cross-site request refused", status=403)
        approver = request.headers.get(IDENTITY_HEADER) or settings.OWNER_LOGIN or "owner"
        outcome = publication.approve_and_publish(digest=request.POST.get("digest", ""), head=request.POST.get("head", ""), approver=approver)
        inbox.refresh()
    elif request.method != "GET":
        return HttpResponse(status=405)
    context = _context("now") | {"review": publication.review(), "outcome": outcome, "repo": FACTORY_REPO}
    return render(request, "core/retirement_approve.html", context, status=409 if outcome and not outcome.ok else 200)


def evaluation_page(request: HttpRequest) -> HttpResponse:
    """The Evaluation tab: whole-task outcomes by original group, profile that ran or mode, described and never ranked."""
    context = _context("evaluation")
    by = request.GET.get("by", "group")
    if by not in evaluation.GROUPINGS:
        by = "group"
    context.update(comparison=evaluation.compare(evaluation.load_records(), by=by, now=timezone.now()), by=by, groupings=evaluation.GROUPINGS, thin=evaluation.THIN_SAMPLE, practical=int(evaluation.PRACTICAL_DIFFERENCE * 100))
    return render(request, "core/evaluation.html", context)


def investigations(request: HttpRequest) -> HttpResponse:
    """The Investigations tab: what each Sweep looked at, newest first, with its outcome, reason and where it led."""
    context = _context("investigations")
    cooldown = discovery.Config().cooldown
    context["rows"] = [
        {
            "inv": i,
            "revisit": i.created_at + cooldown,
            "task_url": f"https://github.com/{i.task.repo}/issues/{i.task.number}" if i.task else "",
            "waiting": i.outcome == "asked" and i.answered_at is None,
        }
        for i in Investigation.objects.select_related("task")[:200]
    ]
    return render(request, "core/investigations.html", context)


@require_POST
def task_answer(request: HttpRequest, task_id: int) -> HttpResponse:
    """Answers the pending triage question on a Task's issue as the Owner; resending the same `answer_id` changes nothing."""
    if not _same_origin(request):
        return HttpResponse("Cross-site request refused", status=403)
    task = get_object_or_404(Task, id=task_id)
    answer_id, text = request.POST.get("answer_id", "").strip(), request.POST.get("text", "")
    if not answer_id or not text.strip():
        return HttpResponse("An answer needs an answer_id and text", status=422)
    outcome = triage.answer(task.repo, task.number, answer_id=f"dashboard:{answer_id}"[:100], text=text, author=task.repo.split("/")[0])
    return HttpResponse(outcome, status=409 if outcome == "nothing-pending" else 200)


def task_settings(request: HttpRequest, task_id: int) -> HttpResponse:
    """A Task's effective settings with where each came from, the saved versions and the audit trail; POST sets one override as the Owner."""
    task = get_object_or_404(Task, id=task_id)
    error = ""
    if request.method == "POST":
        if not _same_origin(request):
            return HttpResponse("Cross-site request refused", status=403)
        scope = request.POST.get("scope", "")
        keys = {"global": "", "repo": task.repo, "task": str(task.id)}
        key = request.POST.get("key", "")
        try:
            if scope not in keys:
                raise ValueError("scope must be global, repo or task")
            decision = policy.change_overrides(policy.Actor(policy.OWNER), scope, keys[scope], {key: policy.parse_value(key, request.POST.get("value", ""))})
            error = "" if decision.granted else decision.reason
        except ValueError as problem:
            error = str(problem)
    scopes = Q(scope="global") | Q(scope="repo", scope_key=task.repo) | Q(scope="task", scope_key=str(task.id))
    context = _context("tasks") | {
        "task": task, "effective": policy.resolve(task), "error": error,
        "versions": SettingsVersion.objects.filter(scopes).order_by("-id")[:20],
        "audit": AuditEntry.objects.filter(Q(task_id=task.id) | Q(scope="global") | Q(scope="repo", scope_key=task.repo)).order_by("-id")[:30],
    }
    return render(request, "core/task_settings.html", context, status=422 if error else 200)


def needs_action(request: HttpRequest, entry_id: int, action: str) -> HttpResponse:
    """A recovery action on a Needs you item. GET shows what the action will do; POST, from a page on the canonical host, does it."""
    entry = get_object_or_404(InboxEntry, id=entry_id)
    control = next((c for c in inbox.controls(entry) if c.action == action), None)
    if request.method == "POST":
        if not _same_origin(request):
            return HttpResponse("Cross-site request refused", status=403)
        ok, said = inbox.apply(entry, action, outcome=request.POST.get("outcome", ""))
        inbox.refresh()
        return redirect("now") if ok else render(request, "core/needs_action.html", _context("now") | {"entry": entry, "control": None, "said": said}, status=409)
    if control is None:
        return render(request, "core/needs_action.html", _context("now") | {"entry": entry, "control": None, "said": "That action is not available now."}, status=404)
    return render(request, "core/needs_action.html", _context("now") | {"entry": entry, "control": control, "said": ""})
