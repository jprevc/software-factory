"""The Model setting: the FACTORY_MODEL variable on every repo the Dashboard app is installed on.

GitHub holds the value; the dashboard keeps no copy. A read goes to every repo live, a save writes every repo.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from .github import Client, GitHubError, mint_dashboard_token, urllib_transport

VARIABLE = "FACTORY_MODEL"
ACCOUNT_DEFAULT = ""
CHOICES = (("", "Account default"), ("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku"))
LABELS = dict(CHOICES)
MIXED = "mixed"


def config_dir() -> Path:
    """Returns the directory holding the Dashboard app's files."""
    return Path(os.environ.get("FACTORY_RELAY_CONFIG") or Path.home() / ".config" / "factory-relay")


def missing_reason() -> str:
    """Why the form is disabled, or "" when the Dashboard app's files are there."""
    for name in ("dashboard-app.json", "dashboard-app-key.pem"):
        if not (config_dir() / name).is_file():
            return f"The Dashboard app is not set up: {config_dir() / name} is missing."
    return ""


def make_client() -> Client:
    """Returns a GitHub client signed in as the Dashboard app."""
    return Client(urllib_transport, mint_dashboard_token())


@dataclass
class Reading:
    """What the setting holds across the installed repos: one shared value, or Mixed with the repos that differ, or an error."""

    value: str = ACCOUNT_DEFAULT  # the shared value, or MIXED
    differing: list[str] | None = None  # repos off the most common value, when mixed
    error: str = ""

    @property
    def label(self) -> str:
        """Returns the value as the Owner sees it: "Mixed", or the value's label."""
        return "Mixed" if self.value == MIXED else LABELS.get(self.value, self.value)


def read(client: Client) -> Reading:
    """The value on every installed repo, read live."""
    try:
        values = {repo: client.get_variable(repo, VARIABLE) or ACCOUNT_DEFAULT for repo in client.installation_repos()}
    except (GitHubError, OSError) as e:
        return Reading(error=str(e))
    if len(set(values.values())) <= 1:
        return Reading(next(iter(values.values()), ACCOUNT_DEFAULT))
    common = max(set(values.values()), key=list(values.values()).count)
    return Reading(MIXED, sorted(f"{r} ({LABELS.get(v, v)})" for r, v in values.items() if v != common))


def save(client: Client, value: str) -> dict[str, str]:
    """Write every repo; repo -> "ok" or the failure. No retry, no rollback."""
    results: dict[str, str] = {}
    for repo in client.installation_repos():
        try:
            if value == ACCOUNT_DEFAULT:
                client.delete_variable(repo, VARIABLE)
            else:
                client.set_variable(repo, VARIABLE, value)
            results[repo] = "ok"
        except (GitHubError, OSError) as e:
            results[repo] = str(e)
    return results
