"""The Config tab's settings: one row in the database, read by every tab through `current()`."""

from dataclasses import dataclass

from django import forms

from .models import DisplaySettings


@dataclass(frozen=True)
class Setting:
    """One Config tab setting: which DisplaySettings field it edits, on which tab, and its allowed range or choices."""

    name: str  # the DisplaySettings field
    group: str  # the tab it affects
    label: str
    help: str
    low: int = 0
    high: int = 0  # for a choice setting, both stay 0

    @property
    def default(self) -> int | str:
        """Returns the setting's default value."""
        return getattr(DisplaySettings(), self.name)

    @property
    def default_text(self) -> str:
        """Returns the default as shown to the Owner: a choice's label, or the number."""
        return self.choices.get(str(self.default), str(self.default)) if not self.high else str(self.default)

    @property
    def range_text(self) -> str:
        """Returns the allowed range as "1–50", or "" for a choice setting."""
        return f"{self.low}\u2013{self.high}" if self.high else ""

    @property
    def choices(self) -> dict[str, str]:
        """Returns the value-to-label map of a choice setting's options."""
        from . import activity, numbers  # they read current() from this module

        return {k: v[0] for k, v in activity.WINDOWS.items()} if self.group == "Activity" else {k: k for k in numbers.WINDOW_DAYS}


SETTINGS = (
    Setting("fold_after", "Now", "Cards a Kanban cell shows before it folds", "Cards waiting on you never fold.", 1, 50),
    Setting("shipped_hours", "Now", "Hours a Card stays in Shipped", "After its end stage, a Card leaves Shipped.", 1, 168),
    Setting("not_started_minutes", "Now", "Minutes before a queued item counts as Not started", "Past this, the item waits on you.", 5, 1440),
    Setting("ghost_minutes", "Now", "Minutes a moved Card leaves its ghost line", "0 turns ghosts off.", 0, 60),
    Setting("stale_minutes", "Now", "Minutes before the Status band says collection is behind", "Measured from the last good collection.", 2, 120),
    Setting("claude_fresh_minutes", "Now", "Minutes a Claude capacity reading stays fresh", "Keep it above the usage timer's interval, or readings go stale between refreshes.", 2, 240),
    Setting("codex_fresh_minutes", "Now", "Minutes a Codex capacity reading stays fresh", "Keep it above the usage timer's interval, or readings go stale between refreshes.", 2, 240),
    Setting("capacity_gap_after", "Now", "Missed refreshes in a row before the dashboard warns of a gap", "A fresh reading clears the warning.", 2, 50),
    Setting("dispatch_reserve_pct", "Tasks", "Percent of every capacity window kept for your own interactive work", "A Task starts only if each window still has this much left after its attempt and what is already reserved.", 0, 90),
    Setting("attempt_cost_pct", "Tasks", "Percent of a capacity window one attempt is estimated to use", "Counted in every window of the provider the Task starts on.", 1, 90),
    Setting("aging_hours", "Tasks", "Hours of waiting that move a queued Task up one lane", "Routine work rises to implementation and triage, never past urgent or PR work.", 1, 168),
    Setting("execution_slots", "Tasks", "Execution slots", "How many Tasks may run at once. Raise it only after measuring the effect of one.", 1, 8),
    Setting("min_cpu_free_pct", "Tasks", "Percent of CPU that must be free to start a Task", "Judged on the one-minute load average.", 0, 95),
    Setting("min_memory_free_pct", "Tasks", "Percent of memory that must be free to start a Task", "Judged on memory available to new processes.", 0, 95),
    Setting("min_disk_free_pct", "Tasks", "Percent of disk that must be free to start a Task", "Judged on the filesystem holding the workspaces.", 0, 95),
    Setting("rollout_clean_runs", "Tasks", "Clean local runs before a route counts as proven", "The rollout moves on after this many runs with no failed poll, no stuck run and no duplicate dispatch.", 1, 20),
    Setting("activity_page", "Activity", "Work items per page", "How many rows “Show more” adds.", 5, 100),
    Setting("activity_window", "Activity", "Default window", "The window when the URL names none."),
    Setting("activity_refresh", "Activity", "Seconds between refreshes", "How often an open Activity tab reloads.", 10, 600),
    Setting("metrics_window", "Metrics", "Default window", "The window when the URL names none."),
    Setting("ledger_weeks", "Report", "Weeks in the ledger before “Show older weeks”", "Older weeks load on request.", 1, 52),
)


def current() -> DisplaySettings:
    """The saved settings, or the defaults when none are saved."""
    return DisplaySettings.objects.filter(id=1).first() or DisplaySettings()


class ConfigForm(forms.Form):
    """The Config tab's form, one field per setting."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        for s in SETTINGS:
            if s.high:
                self.fields[s.name] = forms.IntegerField(min_value=s.low, max_value=s.high, label=s.label, help_text=s.help)
            else:
                self.fields[s.name] = forms.ChoiceField(choices=list(s.choices.items()), label=s.label, help_text=s.help)

    def save(self) -> None:
        """Saves the form's values as the display settings."""
        DisplaySettings.objects.update_or_create(id=1, defaults=self.cleaned_data)
