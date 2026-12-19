"""Template tags and filters the pages share."""

from datetime import datetime
from typing import Any

from django import template
from django.utils import timezone
from django.utils.html import format_html

from core.models import WorkItem

register = template.Library()

KIND_LABELS = {
    "issue": "Issue",
    "sweep": "Sweep",
    "pr": "PR",
    "incident": "Incident",
    "security": "Security",
    "report": "Report",
    "retro": "Retro",
    "pitch": "Pitch",
    "host": "Host",
}

# Partial polling pauses while the browser tab is hidden.
VISIBLE = "document.visibilityState === 'visible'"


@register.inclusion_tag("core/badge.html")
def kind_badge(kind: str, detail: str = "", severity: str = "") -> dict[str, str]:
    """The pill for a Work item kind (or Host), one template everywhere. `detail` follows the word, as a Pitch's kind label; a Security finding's severity follows the pill."""
    return {"kind": kind, "label": f"{KIND_LABELS[kind]} · {detail}" if detail else KIND_LABELS[kind], "severity": severity}


@register.inclusion_tag("core/worktree.html")
def worktree_link(pr: object) -> dict[str, str]:
    """The open-in-worktree button for an open Agent PR (`wt:` URL handler); the caller checks the cookie."""
    return {"url": pr.url}  # type: ignore[attr-defined]


@register.simple_tag
def poll(url: str, seconds: int = 60) -> str:
    """The htmx attributes for a partial that refreshes every `seconds`, only in a visible tab."""
    return format_html('hx-get="{}" hx-trigger="every {}s [{}]" hx-swap="outerHTML"', url, int(seconds), VISIBLE)


@register.simple_tag
def stamp_poll(url: str, stamp: int, seconds: int = 1) -> str:
    """The htmx attributes for a partial that asks every `seconds`, in a visible tab, whether the stamp it was drawn from moved.

    The server answers 204 (htmx swaps nothing) while it hasn't, and the new body once it has.
    """
    return format_html('hx-get="{}" hx-vals=\'{{"stamp": {}}}\' hx-trigger="every {}s [{}]" hx-swap="outerHTML"', url, int(stamp), int(seconds), VISIBLE)


@register.filter
def fold(i: int, shown: int) -> bool:
    """Whether the card at index i is past the fold of a cell that shows `shown` cards."""
    return i >= shown


@register.filter
def sub(a: int, b: int) -> int:
    """Returns `a` minus `b`."""
    return a - b


@register.filter
def nth(items: list[Any], i: int) -> Any:
    """Returns the item at index `i`."""
    return items[i]


@register.filter
def age(since: datetime | None) -> str:
    """How long ago, as the tables show it: 4 min, 3 h, 2 d."""
    if since is None:
        return "–"
    minutes = max(0, int((timezone.now() - since).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 60 * 48:
        return f"{minutes // 60} h"
    return f"{minutes // 1440} d"


@register.filter
def ref(item: "WorkItem") -> str:
    """repo#n with the owner left off."""
    return f"{item.repo.rsplit('/', 1)[-1]}#{item.number}"


@register.filter
def share(value: float | None) -> str:
    """Returns the share as a whole-number percentage such as "62 %", or a dash when it is unknown."""
    return "–" if value is None else f"{value * 100:.0f} %"


@register.filter
def unknown(value: object) -> str:
    """Returns the value as text, or "unknown" when it was never recorded: an unknown is not a zero."""
    return "unknown" if value is None else f"{value:g}" if isinstance(value, float) else str(value)
