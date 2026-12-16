"""The Usage block in the Status band: the latest Usage reading, shaped for display."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from django.utils import timezone

HOT = 80  # percent, fixed
STALE_AFTER = timedelta(hours=6)
CLOCK_ONLY_WITHIN = timedelta(hours=20)
LABELS = {"five_hour": "Five-hour", "seven_day": "Weekly"}


@dataclass(frozen=True)
class Gauge:
    """One Usage gauge: a window's label, how full it is (None when unknown) and when it resets."""

    label: str
    pct: int | None  # None: no reading, or the window has reset since
    hot: bool
    reset_since: bool
    resets_when: str
    resets_in: str


@dataclass(frozen=True)
class UsageBlock:
    """The Usage panel: how old the reading is, whether it is stale, and a gauge per window."""

    has_reading: bool
    age: str
    stale: bool
    gauges: list[Gauge]


def span(d: timedelta) -> str:
    """Returns the duration as "42 min", "3 h 05 min" or "2 d 4 h"."""
    m = max(0, int(d.total_seconds() // 60))
    if m < 60:
        return f"{m} min"
    if m < 60 * 24:
        return f"{m // 60} h {m % 60:02d} min" if m % 60 else f"{m // 60} h"
    return f"{m // 1440} d {(m % 1440) // 60} h"


def _time(value: Any) -> datetime | None:
    """An ISO string or epoch seconds or milliseconds, as an aware datetime."""
    try:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def humanise(key: str) -> str:
    """Returns the window's label ("Weekly"), or the key spelled out in words when it has none."""
    return LABELS.get(key) or key.replace("_", " ").capitalize()


def _percent(value: Any) -> int | None:
    """Utilization is a fraction of the window, 0 to 1."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(max(0.0, min(1.0, value)) * 100)


def usage_block(usage: dict[str, Any] | None, *, now: datetime | None = None) -> UsageBlock:
    """Returns the panel for a Usage reading, with an empty gauge per window when there is no reading."""
    now = now or timezone.now()
    taken = _time((usage or {}).get("taken_at"))
    windows = (usage or {}).get("windows")
    if taken is None or not isinstance(windows, dict) or not windows:
        return UsageBlock(False, "", False, [Gauge(LABELS[k], None, False, False, "", "") for k in LABELS])
    gauges = []
    for key, w in windows.items():
        w = w if isinstance(w, dict) else {}
        pct = _percent(w.get("utilization"))
        if pct is None:
            continue  # not a window (e.g. a bare flag)
        resets = _time(w.get("resets_at") or w.get("resetsAt"))
        if resets is None:
            gauges.append(Gauge(humanise(key), pct, pct >= HOT, False, "", ""))
            continue
        if resets <= now:
            gauges.append(Gauge(humanise(key), None, False, True, "", ""))
            continue
        local = timezone.localtime(resets)
        when = local.strftime("%H:%M" if resets - now <= CLOCK_ONLY_WITHIN else "%a %H:%M")
        gauges.append(Gauge(humanise(key), pct, pct >= HOT, False, when, span(resets - now)))
    stale = now - taken > STALE_AFTER or any(g.reset_since for g in gauges)
    return UsageBlock(True, span(now - taken), stale, gauges)
