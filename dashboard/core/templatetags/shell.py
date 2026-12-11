from django import template
from django.utils.html import format_html

register = template.Library()

KIND_LABELS = {
    "issue": "Issue",
    "pr": "PR",
    "incident": "Incident",
    "report": "Report",
    "retro": "Retro",
    "host": "Host",
}

# Partial polling pauses while the browser tab is hidden.
VISIBLE = "document.visibilityState === 'visible'"


@register.inclusion_tag("core/badge.html")
def kind_badge(kind: str) -> dict[str, str]:
    """The pill for a Work item kind (or Host), one template everywhere."""
    return {"kind": kind, "label": KIND_LABELS[kind]}


@register.simple_tag
def poll(url: str, seconds: int = 60) -> str:
    """The htmx attributes for a partial that refreshes every `seconds`, only in a visible tab."""
    return format_html('hx-get="{}" hx-trigger="every {}s [{}]" hx-swap="outerHTML"', url, int(seconds), VISIBLE)
