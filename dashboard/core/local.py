"""The local half of `manage.py collect`, and the one-time import: deploys, host state, Reports, the metrics cache."""

import contextlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from django.db import transaction

from .collect import SWEEP_KINDS, RunData, _run_fields, comment_line, parse_job, ts
from .github import Client, GitHubError
from .models import Deploy, Event, HostState, Report, Run, WorkItem

# The dashboard's own deploy only fires when dashboard/ changed, so this repo's PRs end at merged.
FACTORY_REPO = os.environ.get("FACTORY_REPO") or "jprevc/software-factory"  # host.env sets it
UNITS = ("factory-relay", "factory-autodeploy", "factory-drill")
_BLOCK = re.compile(r"<!--\s*factory-audit:(\S+) (.*?)-->", re.S)


@dataclass
class Paths:
    """The host's state directories the importer reads."""

    config: Path  # holds apps.json and the autodeploy-paused flags
    relay: Path  # relay.json, deploys.jsonl
    report: Path  # latest.json, history.jsonl
    metrics: Path  # the old dashboard's metrics cache

    @classmethod
    def default(cls, config: Path) -> "Paths":
        """Returns the paths under the config directory, each overridable by its environment variable."""
        state = Path.home() / ".local" / "state"
        return cls(
            config,
            Path(os.environ.get("FACTORY_RELAY_STATE") or state / "factory-relay"),
            Path(os.environ.get("FACTORY_REPORT_STATE") or state / "factory-report"),
            Path(os.environ.get("FACTORY_METRICS_CACHE") or state / "factory-dashboard" / "metrics"),
        )


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# -- deploys

def import_deploys(path: Path, *, all_lines: bool) -> int:
    """Store the lines of deploys.jsonl, as Deploys and Events; a normal run takes only those past the last stored `at`."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return 0
    last = None if all_lines else max(Deploy.objects.values_list("at", flat=True), default=None)
    added = 0
    for line in lines:
        try:
            d = json.loads(line)
            row = {"at": ts(d["at"]), "app": d["app"], "sha": d["sha"], "result": d["result"], "subject": d.get("subject") or ""}
        except (ValueError, KeyError, TypeError):
            continue
        if last is not None and row["at"] < last:  # `<`: a line sharing the last second may be new; get_or_create dedups
            continue
        deploy, created = Deploy.objects.get_or_create(**row)
        if created:
            added += 1
            Event.objects.get_or_create(source_id=f"deploy:{deploy.pk}", defaults={
                "kind": "deploy", "at": deploy.at, "detail": f"{deploy.app} {deploy.result}: {deploy.subject}"[:200]})
    return added


def autodeploy_apps(cfg: dict[str, Any]) -> dict[str, str]:
    """repo -> app, for the repos an app's autodeploy deploys from: its own and its `deploy_also` ones."""
    out: dict[str, str] = {}
    for app in cfg["apps"]:
        if app.get("deploy"):
            for repo in [app["repo"], *(d["repo"] for d in app.get("deploy_also", []))]:
                out.setdefault(repo, app["name"])
    out.pop(FACTORY_REPO, None)
    return out


def configured_apps() -> dict[str, str]:
    """``autodeploy_apps`` of the apps.json the collector reads; empty (every repo ends at merged) when it can't be read."""
    path = Path(os.environ.get("FACTORY_APPS_JSON") or Path.home() / ".config" / "factory-relay" / "apps.json")
    cfg = _json(path)
    return autodeploy_apps(cfg) if isinstance(cfg, dict) and "apps" in cfg else {}


def deployed_at(item: WorkItem, apps: dict[str, str]) -> datetime | None:
    """When a merged Agent PR or Other PR reached production: the first `deployed` Deploy of its app after `merged_at`.

    A repo with no autodeploy ends at merged, so its merge time is the answer.
    None while it isn't merged, or merged but not yet deployed.
    """
    if item.kind not in (WorkItem.Kind.AGENT_PR, WorkItem.Kind.OTHER_PR) or item.state != "merged" or item.closed_at is None:
        return None
    app = apps.get(item.repo)
    if app is None:
        return item.closed_at
    first = Deploy.objects.filter(app=app, result="deployed", at__gt=item.closed_at).order_by("at").first()
    return first.at if first else None


# -- host state

Runner = Callable[[list[str]], str]


@dataclass
class UnitState:
    """One factory unit. A unit that couldn't be read has only a ``result``; the other fields stay None and aren't stored."""

    result: str
    exit: str | None = None
    last: str | None = None
    timer: str | None = None


@dataclass
class PushState:
    """The state of the host's factory-ping service as systemd reports it (``active``), or "unknown"."""

    active: str


HostRow = UnitState | PushState | dict[str, Any]


def _stored(row: HostRow) -> dict[str, Any]:
    """The JSON a row is stored as: a dataclass without its unset fields, plain JSON as it is."""
    return {k: v for k, v in asdict(row).items() if v is not None} if isinstance(row, UnitState | PushState) else row


def _systemctl(args: list[str]) -> str:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=10).stdout


def read_host(config: Path, relay: Path, *, run: Runner = _systemctl) -> dict[str, HostRow]:
    """The rows to store: unit:<name>, push, paused:<flag>, relay and drill."""
    rows: dict[str, HostRow] = {}
    for unit in UNITS:
        try:
            props = dict(ln.split("=", 1) for ln in run(["show", f"{unit}.service", "-p", "Result", "-p", "ExecMainStatus", "-p", "ExecMainExitTimestamp"]).splitlines() if "=" in ln)
            rows[f"unit:{unit}"] = UnitState(props.get("Result", ""), props.get("ExecMainStatus", ""),
                                             props.get("ExecMainExitTimestamp", ""), run(["is-active", f"{unit}.timer"]).strip())
        except (OSError, subprocess.SubprocessError) as e:
            rows[f"unit:{unit}"] = UnitState(f"unknown ({type(e).__name__})")
    try:  # a long-running service, not a timer's oneshot: is-active says whether the receiver is up
        rows["push"] = PushState(run(["is-active", "factory-ping.service"]).strip() or "unknown")
    except (OSError, subprocess.SubprocessError) as e:
        rows["push"] = PushState(f"unknown ({type(e).__name__})")
    for flag in sorted(config.glob("autodeploy-paused*")):
        rows[f"paused:{flag.name}"] = {}
    relay_state = _json(relay / "relay.json")
    if relay_state is not None:
        rows["relay"] = relay_state
    drill = _json(relay / "drill.json")  # factory-drill's last result: check names and PASS/FAIL, nothing else
    if drill is not None:
        rows["drill"] = drill
    return rows


def store_host(rows: dict[str, HostRow], now: datetime) -> int:
    """Overwrite the rows; append an Event for each change of a unit's result, a pause or an unpause. Returns the events."""
    events: list[tuple[str, str]] = []
    with transaction.atomic():
        old = {h.key: h for h in HostState.objects.all()}
        for key, value in rows.items():
            prev = old.get(key)
            if key.startswith("paused:") and prev is None and old:  # the first collection only sets the baseline
                events.append((key, f"paused {key[7:]}"))
            elif key.startswith("unit:"):
                before = prev.value.get("result") if prev else None
                after = value.result if isinstance(value, UnitState) else None
                if prev is not None and before != after:
                    events.append((key, f"{key[5:]}: {before} → {after}"))
            HostState.objects.update_or_create(key=key, defaults={"value": _stored(value), "updated_at": now})
        for key in old.keys() - rows.keys():
            old[key].delete()
            if key.startswith("paused:"):
                events.append((key, f"unpaused {key[7:]}"))
        for key, detail in events:
            Event.objects.create(source_id=f"host:{key}:{now.isoformat()}", kind="host", at=now, detail=detail[:200])
    return len(events)


# -- reports

def parse_audit_block(body: str) -> dict[str, Any] | None:
    """The `<!-- factory-audit:v1 {…} -->` block's JSON; None for no block, an unknown version or bad JSON."""
    m = _BLOCK.search(body)
    if not m or m.group(1) != "v1":
        return None
    try:
        data = json.loads(m.group(2))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def latest_audit(comments: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The audit's answer: the last bot comment carrying a block, else the last bot comment that isn't a 🏭 status line."""
    answers = [c for c in comments if (c.get("user") or {}).get("type") == "Bot" and comment_line(c.get("body") or "") is not None]
    withblock = [c for c in answers if _BLOCK.search(c["body"])]
    pool = withblock or answers
    return pool[-1] if pool else None


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def upsert_report(latest: dict[str, Any], comments: list[dict[str, Any]]) -> None:
    """Stores the latest weekly Report for its board issue, with the audit from the comments when one answered it."""
    item, _ = WorkItem.objects.get_or_create(repo=latest["board"], number=latest["issue"], defaults={
        "kind": WorkItem.Kind.REPORT, "url": latest.get("url", "")})
    fields: dict[str, Any] = {
        "work_item": item, "filed_at": _aware(ts(latest.get("filed"))), "factory": latest.get("factory") or {},
        "sessions": latest.get("sessions") or {}, "detail": latest.get("detail") or []}
    answer = latest_audit(comments)
    if answer is not None:
        fields.update(audit_markdown=answer["body"], audit_url=answer["html_url"], audit_at=ts(answer["created_at"]),
                      audit=parse_audit_block(answer["body"]))
    Report.objects.update_or_create(week=latest["week"], defaults=fields)


def import_history(path: Path) -> int:
    """One Report per week with totals only; a week already holding detail keeps it."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return 0
    n = 0
    for line in lines:
        try:
            h = json.loads(line)
            Report.objects.update_or_create(week=h["week"], defaults={"factory": h["factory"], "sessions": h["sessions"]})
        except (ValueError, KeyError, TypeError):
            continue
        n += 1
    return n


# -- the old dashboard's metrics cache

def import_metrics(directory: Path) -> int:
    """Runs from the cache for artifacts GitHub no longer keeps; the file's mtime is the finish time."""
    added = 0
    for f in sorted(directory.glob("*.json")):
        m = _json(f)
        if not isinstance(m, dict) or "error" in m or not {"repo", "run", "kind"} <= m.keys():
            continue
        try:
            # The factory writes the run as its URL (…/actions/runs/<id>); a bare id works too.
            run_id = int(str(m["run"]).rstrip("/").rsplit("/", 1)[-1])
            repo, kind = str(m["repo"]), str(m["kind"])
            # A Sweep has no issue: its metrics name the swept repo, and its job does too.
            number: int | str = repo if kind in SWEEP_KINDS else int(m["issue"])
        except (KeyError, TypeError, ValueError):
            continue
        if any(parse_job(r.job) == (kind, number) for r in Run.objects.filter(repo=repo, run_id=run_id, kind=kind)):
            continue  # GitHub still has it, and the collection stored it
        finished = datetime.fromtimestamp(f.stat().st_mtime, UTC)
        fields: dict[str, Any] = {"status": "completed", "conclusion": "", "url": "", "finished_at": finished, "started_at": None}
        row = RunData(repo, run_id, f"{kind} ({number})", kind, number, fields, m)
        f2 = _run_fields(row, None)
        if f2.get("duration_s") is not None:
            f2["started_at"] = finished - timedelta(seconds=f2["duration_s"])
        item = WorkItem.objects.filter(repo=repo, number=number).first() if isinstance(number, int) else None
        Run.objects.create(repo=repo, run_id=run_id, job=row.job, kind=kind, work_item=item, **f2)
        added += 1
    return added


# -- the entry points

def collect_local(client: Client, cfg: dict[str, Any], paths: Paths, now: datetime) -> dict[str, int]:
    """Deploys, host state and the latest Report; every piece tolerates a missing file."""
    counts = {"deploys": import_deploys(paths.relay / "deploys.jsonl", all_lines=False)}
    counts["host_events"] = store_host(read_host(paths.config, paths.relay), now)
    latest = _json(paths.report / "latest.json")
    counts["reports"] = 0
    if isinstance(latest, dict) and {"week", "board", "issue"} <= latest.keys():
        comments: list[dict[str, Any]] = []
        with contextlib.suppress(GitHubError):
            comments = client.get(f"/repos/{latest['board']}/issues/{latest['issue']}/comments?per_page=100")
        upsert_report(latest, comments)
        counts["reports"] = 1
    return counts


def import_local(paths: Paths) -> dict[str, int]:
    """The one-time import of what only the host has; safe to run twice."""
    with transaction.atomic():
        counts = {
            "runs": import_metrics(paths.metrics),
            "deploys": import_deploys(paths.relay / "deploys.jsonl", all_lines=True),
            "history weeks": import_history(paths.report / "history.jsonl"),
        }
        latest = _json(paths.report / "latest.json")
        if isinstance(latest, dict) and {"week", "board", "issue"} <= latest.keys():
            upsert_report(latest, [])
    return counts
