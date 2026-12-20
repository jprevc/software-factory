"""Status: one row per host unit, the Push receiver and per app, plus Incidents and the last Report."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .config import current
from .models import Collection, Deploy, HostState, Report, WorkItem

GOOD, PART, DOWN = "Healthy", "Impaired", "Down"


@dataclass(frozen=True)
class Line:
    """One line of the host's status: its name, a note, its state and the colour of its dot."""

    name: str
    note: str
    state: str  # Healthy, Impaired, Down, or "n open"
    level: str  # good, part or down: the colour of the dot


def _unit(key: str, value: dict[str, Any], paused: set[str]) -> Line:
    """Returns the line for one systemd unit: down when its last result was not success, partial when paused or its timer is not active, else good."""
    name = key.removeprefix("unit:")
    if value.get("result") != "success":
        return Line(name, f"last result {value.get('result') or 'unknown'}", DOWN, "down")
    if name == "factory-autodeploy" and "autodeploy-paused" in paused:
        return Line(name, "paused for every app", PART, "part")
    if value.get("timer") not in (None, "active"):
        return Line(name, f"timer {value.get('timer')}", PART, "part")
    return Line(name, "timer active", GOOD, "good")


def _push(row: HostState | None) -> Line:
    """The factory-ping receiver; silence between Pings is normal, so only the unit's state counts."""
    if row is not None and row.value.get("active") == "active":
        return Line("Push", "receiver up", GOOD, "good")
    return Line("Push", "Cards update every 60 s", DOWN, "down")


def _drill(row: HostState | None) -> Line | None:
    """The weekly recovery drill: down when a check failed, with the failing checks named; nothing until it has run once."""
    if row is None:
        return None
    checks = row.value.get("checks") or []
    failed = [str(c.get("name", "")).split(":")[0] for c in checks if not c.get("ok")]
    if failed or not row.value.get("ok", False):
        return Line("Recovery drill", "FAIL: " + (", ".join(failed) or "no result"), DOWN, "down")
    return Line("Recovery drill", f"all {len(checks)} checks PASS, {str(row.value.get('at', ''))[:10]}", GOOD, "good")


def _app(name: str, paused: set[str]) -> Line:
    """Returns the line for one app: partial when its autodeploy is paused, down when its last deploy failed, else good with the last deploy named."""
    last = Deploy.objects.filter(app=name).order_by("-at").first()
    note = f"{last.sha[:7]} {last.result}" if last else "no deploys yet"
    if f"autodeploy-paused-{name}" in paused or "autodeploy-paused" in paused:
        return Line(name, "autodeploy paused", PART, "part")
    if last is None or last.result == "deployed":
        return Line(name, note, GOOD, "good")
    return Line(name, note, DOWN if last.result == "failed" else PART, "down" if last.result == "failed" else "part")


def line_status(cfg: dict[str, Any]) -> list[Line]:
    """Returns the status lines of the factory's host: its units, the Push receiver, each deploying app, open Incidents and the latest Report."""
    host = {h.key: h for h in HostState.objects.all()}
    paused = {k.removeprefix("paused:") for k in host if k.startswith("paused:")}
    lines = [_unit(k, h.value, paused) for k, h in sorted(host.items()) if k.startswith("unit:")]
    lines.append(_push(host.get("push")))
    if (drill := _drill(host.get("drill"))) is not None:
        lines.append(drill)
    lines += [_app(a["name"], paused) for a in cfg.get("apps", []) if a.get("deploy")]
    incidents = WorkItem.objects.filter(kind=WorkItem.Kind.INCIDENT, state="open").count()
    lines.append(Line("Incidents", "on the Board", f"{incidents} open" if incidents else GOOD, "down" if incidents else "good"))
    report = Report.objects.order_by("-week").first()
    if report is not None:
        open_report = report.work_item is not None and report.work_item.state == "open"
        lines.append(Line("Report", f"week of {report.week}", "1 open" if open_report else GOOD, "part" if open_report else "good"))
    return lines


def stale_error(now: datetime) -> str | None:
    """The warning when the last successful collection is over the stale setting old; it carries the last error seen since."""
    ok = Collection.objects.filter(ok=True).order_by("-started_at").first()
    if ok is not None and now - ok.started_at <= timedelta(minutes=current().stale_minutes):
        return None
    failed = Collection.objects.exclude(error="").filter(started_at__gt=ok.started_at if ok else datetime.min.replace(tzinfo=now.tzinfo)).order_by("-started_at").first()
    since = f"last collected {int((now - ok.started_at).total_seconds() // 60)} min ago" if ok else "never collected"
    return f"{since}: {failed.error}" if failed else since
