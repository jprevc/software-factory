"""PROTOTYPE for "How does the Status band show the Usage reading?" (#155). Throwaway; never merge.

Three variants of the Usage reading in the Status band on /now, picked with ?variant=A|B|C, fed by a
stub reading picked with ?usage=fresh|stale|hot|extra|none. Nothing reads Run.usage yet.

Rules the stub proposes, to react to:
- hot: a window at or over HOT percent is highlighted.
- stale: the reading is older than STALE_HOURS, or a window's reset time has passed since it was taken
  (that window's number no longer means anything: it says "reset since").
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from django.http import HttpRequest
from django.utils import timezone

HOT = 80
STALE_HOURS = 6
LABELS = {"five_hour": "Five-hour", "seven_day": "Weekly"}


@dataclass
class Window:
    key: str
    label: str
    pct: int
    resets_at: datetime
    hot: bool
    reset_since: bool  # the window reset after the reading was taken
    resets_in: str
    resets_when: str


def _span(d: timedelta) -> str:
    m = max(0, int(d.total_seconds() // 60))
    if m < 60:
        return f"{m} min"
    if m < 60 * 24:
        return f"{m // 60} h {m % 60:02d} min" if m % 60 else f"{m // 60} h"
    return f"{m // 1440} d {(m % 1440) // 60} h"


def _stub(scenario: str, now: datetime) -> tuple[datetime, dict[str, tuple[int, datetime]]] | None:
    if scenario == "none":
        return None
    if scenario == "stale":
        taken = now - timedelta(hours=7, minutes=20)
        return taken, {"five_hour": (71, taken + timedelta(hours=2)), "seven_day": (48, now + timedelta(days=3, hours=4))}
    if scenario == "hot":
        taken = now - timedelta(minutes=12)
        return taken, {"five_hour": (93, now + timedelta(hours=1, minutes=40)), "seven_day": (84, now + timedelta(days=1, hours=6))}
    taken = now - timedelta(minutes=38)
    windows = {"five_hour": (62, now + timedelta(hours=2, minutes=10)), "seven_day": (41, now + timedelta(days=3, hours=4))}
    if scenario == "extra":
        windows["seven_day_opus"] = (27, now + timedelta(days=3, hours=4))
    return taken, windows


def _params(request: HttpRequest) -> dict[str, str]:
    """The body polls /now/body without the query, so fall back to the page URL htmx sends."""
    q = {k: v[0] for k, v in parse_qs(urlparse(request.headers.get("HX-Current-URL", "")).query).items()}
    return q | {k: v for k, v in request.GET.items() if k in ("variant", "usage")}


def usage_context(request: HttpRequest) -> dict[str, Any]:
    p = _params(request)
    variant = p.get("variant", "A") if p.get("variant") in ("A", "B", "C") else "A"
    scenario = p.get("usage", "fresh")
    now = timezone.now()
    stub = _stub(scenario, now)
    ctx: dict[str, Any] = {"u_variant": variant, "u_scenario": scenario, "u_names": {"A": "Lines", "B": "Gauges", "C": "Headline"}[variant], "u_hot": HOT}
    if stub is None:
        return ctx | {"usage": None}
    taken, raw = stub
    windows = []
    for key, (pct, resets_at) in raw.items():
        label = LABELS.get(key, key.replace("_", " ").capitalize())
        windows.append(Window(key, label, pct, resets_at, pct >= HOT, resets_at <= now, _span(resets_at - now), timezone.localtime(resets_at).strftime("%a %H:%M" if resets_at - now > timedelta(hours=20) else "%H:%M")))
    stale = now - taken > timedelta(hours=STALE_HOURS) or any(w.reset_since for w in windows)
    return ctx | {"usage": {"taken": taken, "age": _span(now - taken), "stale": stale, "windows": windows, "hot": any(w.hot and not w.reset_since for w in windows)}}
