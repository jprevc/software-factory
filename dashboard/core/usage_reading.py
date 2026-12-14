"""Parse the output of .github/actions/usage-gate/usage-reading."""

import json
from datetime import UTC, datetime
from typing import Any


def parse_reading(text: str) -> tuple[datetime, dict[str, Any]] | None:
    """(taken_at, windows) from the script's one JSON line, or None when it printed nothing usable."""
    try:
        data = json.loads(text)
        windows = data["windows"]
        taken = datetime.fromisoformat(data["taken_at"].replace("Z", "+00:00"))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(windows, dict):
        return None
    return (taken if taken.tzinfo else taken.replace(tzinfo=UTC)), windows
