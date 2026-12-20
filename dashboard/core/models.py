"""The tables: Work items, Events, Runs, Deploys, Reports and what the collector keeps."""

from django.db import models

ASKED_YOU_RESULTS = frozenset({"needs-info", "grill", "human", "large", "close"})
STUCK_CONCLUSIONS = frozenset({"failure", "timed_out", "cancelled"})


class WorkItem(models.Model):
    """An issue or PR the factory tracks, with its kind, state and labels."""

    class Kind(models.TextChoices):
        ISSUE = "issue"
        AGENT_PR = "agent_pr"
        OTHER_PR = "other_pr"
        INCIDENT = "incident"
        SECURITY = "security"
        RETRO = "retro"
        REPORT = "report"
        PITCH = "pitch"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    repo = models.CharField(max_length=100)
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=300, default="")
    url = models.URLField(default="")
    state = models.CharField(max_length=10, default="open")  # open, closed or merged
    labels = models.JSONField(default=list)
    created_at = models.DateTimeField(null=True)
    updated_at = models.DateTimeField(null=True)
    closed_at = models.DateTimeField(null=True)
    # A PR's branch; an Agent PR's origin too: an issue in its own repo, or a Board issue. An Other PR has none.
    branch = models.CharField(max_length=200, default="", blank=True)
    origin_repo = models.CharField(max_length=100, default="", blank=True)
    origin_number = models.PositiveIntegerField(null=True)
    # Open PRs only, overwritten on every collection.
    ci_state = models.CharField(max_length=10, default="", blank=True)  # pending, green or red
    ci_started_at = models.DateTimeField(null=True)
    ci_completed_at = models.DateTimeField(null=True)  # the last check run's, once CI is green or red
    conflict = models.BooleanField(default=False)
    # Issues only: open dependency counts (GitHub's issue_dependencies_summary), overwritten on every collection.
    blocked_by = models.PositiveIntegerField(default=0)
    blocking = models.PositiveIntegerField(default=0)
    # When the collector fetched this row's data; a write from an earlier fetch never replaces it. Null: always written.
    fetched_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repo", "number"], name="workitem_repo_number")]

    def __str__(self) -> str:
        return f"{self.repo}#{self.number}"


class Event(models.Model):
    """Something that happened to a Work item (a label, a comment, a merge) or on the host (a deploy)."""

    # Deploys and host changes belong to no Work item.
    work_item = models.ForeignKey(WorkItem, on_delete=models.CASCADE, null=True, related_name="events")
    # "event:<id>" for an issue event, "comment:<id>" for a comment, "deploy:…" and "host:…" for the local ones.
    source_id = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=20)  # labeled, unlabeled, closed, merged, reopened, comment, deploy or host
    at = models.DateTimeField()
    actor = models.CharField(max_length=100, default="")
    detail = models.CharField(max_length=200, default="", blank=True)  # the label, a closed event's reason (`not_planned`), or a comment's first line
    url = models.URLField(default="", blank=True)

    def __str__(self) -> str:
        return f"{self.work_item} {self.kind} {self.detail}"


class UsageReading(models.Model):
    """One Usage reading of the whole subscription, taken by `manage.py usage` on a timer."""

    taken_at = models.DateTimeField(db_index=True)
    windows = models.JSONField()  # unifiedWindows: {five_hour: {utilization, resets_at}, seven_day: {...}}

    class Meta:
        ordering = ["-taken_at"]

    def __str__(self) -> str:
        return f"usage {self.taken_at:%Y-%m-%d %H:%M}"


class CapacityAttempt(models.Model):
    """One refresh of a provider's capacity, made by the usage timer whether or not a Task waits. Failed ones are kept: they measure availability."""

    provider = models.CharField(max_length=10)
    at = models.DateTimeField(db_index=True)
    ok = models.BooleanField()  # every applicable window came back with a value
    source = models.CharField(max_length=40)
    # A probe spends subscription capacity of its own (a tool-less call); keeping it apart stops a Task being charged for it.
    probe = models.BooleanField(default=False)
    error = models.CharField(max_length=100, default="", blank=True)  # a fixed short reason, never provider output

    class Meta:
        ordering = ["-at"]

    def __str__(self) -> str:
        return f"{self.provider} refresh {self.at:%Y-%m-%d %H:%M} {'ok' if self.ok else 'failed'}"


class CapacitySample(models.Model):
    """One window's sanitized reading from an attempt: a fraction left and when it resets, with no raw payload."""

    attempt = models.ForeignKey(CapacityAttempt, on_delete=models.CASCADE, related_name="samples")
    provider = models.CharField(max_length=10)
    window = models.CharField(max_length=20)
    observed_at = models.DateTimeField(db_index=True)
    remaining = models.FloatField(null=True)  # 0 to 1; null when this window did not come back
    resets_at = models.DateTimeField(null=True)
    source = models.CharField(max_length=40)
    method = models.CharField(max_length=10, default="reported")
    error = models.CharField(max_length=100, default="", blank=True)

    class Meta:
        ordering = ["-observed_at"]

    def __str__(self) -> str:
        return f"{self.provider} {self.window} {self.observed_at:%Y-%m-%d %H:%M}"


class DiagnosticEvidence(models.Model):
    """One sanitized diagnostic result: labelled numbers or one fixed failure reason, with the definition revision that filtered it. Never a raw record."""

    project = models.CharField(max_length=100, db_index=True)
    operation = models.CharField(max_length=40, blank=True)  # a declared name; empty when the request named none the project declares
    kind = models.CharField(max_length=10, blank=True)
    revision = models.CharField(max_length=12, blank=True)
    collected_at = models.DateTimeField(db_index=True)
    source_time = models.DateTimeField(null=True)  # the newest data behind the values: freshness is measured from it
    values = models.JSONField(default=dict)
    failure = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["-collected_at"]

    def __str__(self) -> str:
        return f"{self.project} {self.operation} {self.collected_at:%Y-%m-%d %H:%M}"


class Run(models.Model):
    """One workflow Run, with its job, result, cost and turns."""

    class Kind(models.TextChoices):
        TRIAGE = "triage"
        IMPLEMENT = "implement"
        STEWARD = "steward"
        AUDIT = "audit"
        RETRO = "retro"
        SWEEP = "sweep"
        SECURITY_SWEEP = "security-sweep"

    repo = models.CharField(max_length=100)
    run_id = models.BigIntegerField()
    job = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    work_item = models.ForeignKey(WorkItem, on_delete=models.SET_NULL, null=True, related_name="runs")
    status = models.CharField(max_length=20, default="")  # queued, in_progress or completed
    conclusion = models.CharField(max_length=20, default="", blank=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    url = models.URLField(default="", blank=True)
    # From the factory-metrics artifact; the result falls back to the job's conclusion without one.
    result = models.CharField(max_length=100, default="", blank=True)
    duration_s = models.FloatField(null=True)
    turns = models.PositiveIntegerField(null=True)
    cost_usd = models.FloatField(null=True)
    tools = models.JSONField(default=dict)
    skills = models.JSONField(default=list)
    fetched_at = models.DateTimeField(null=True)  # as on WorkItem

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run_id", "job"], name="run_id_job")]

    def __str__(self) -> str:
        return f"{self.kind} {self.job} ({self.run_id})"

    @property
    def is_round(self) -> bool:
        """Returns whether this is a Steward Run on a PR, which is one Round."""
        item = self.work_item
        return self.kind == self.Kind.STEWARD and item is not None and item.kind in (WorkItem.Kind.AGENT_PR, WorkItem.Kind.OTHER_PR)

    @property
    def is_stuck(self) -> bool:
        """Result `stuck`, no result (`none (…)`), or a job that failed, timed out or was cancelled."""
        return self.result == "stuck" or self.result.startswith("none") or self.conclusion in STUCK_CONCLUSIONS

    @property
    def asked_you(self) -> bool:
        """Returns whether the Run ended by asking the Owner something."""
        return self.result in ASKED_YOU_RESULTS


class Deploy(models.Model):
    """One line of the host's deploys.jsonl; also an Event."""

    at = models.DateTimeField()
    app = models.CharField(max_length=100)
    sha = models.CharField(max_length=64)
    result = models.CharField(max_length=40)
    subject = models.CharField(max_length=300, default="", blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["at", "app", "sha", "result", "subject"], name="deploy_line")]

    def __str__(self) -> str:
        return f"{self.app} {self.sha[:7]} {self.result}"


class HostState(models.Model):
    """One row per systemd unit or paused flag, plus the relay's state; overwritten each collection."""

    key = models.CharField(max_length=200, primary_key=True)  # unit:<name>, paused:<flag> or relay
    value = models.JSONField(default=dict)
    updated_at = models.DateTimeField()

    def __str__(self) -> str:
        return self.key


class Report(models.Model):
    """One week's report: its totals, and the audit's answer. Nothing derived is stored."""

    week = models.CharField(max_length=10, unique=True)  # the date the week starts
    work_item = models.OneToOneField(WorkItem, on_delete=models.SET_NULL, null=True, related_name="report")
    filed_at = models.DateTimeField(null=True)
    factory = models.JSONField(default=dict)
    sessions = models.JSONField(default=dict)
    detail = models.JSONField(default=list)  # the full sessions detail; the latest week only
    audit_markdown = models.TextField(default="", blank=True)
    audit_url = models.URLField(default="", blank=True)
    audit_at = models.DateTimeField(null=True)
    audit = models.JSONField(null=True)  # the parsed factory-audit:v1 block, if the comment had a known one

    def __str__(self) -> str:
        return f"report {self.week}"


class Collection(models.Model):
    """One collection of GitHub state: when it ran, how long it took, and how many API calls and errors it had."""

    started_at = models.DateTimeField()
    duration_s = models.FloatField(default=0)
    api_calls = models.PositiveIntegerField(default=0)
    not_modified = models.PositiveIntegerField(default=0)  # 304s, which GitHub doesn't count
    errors = models.PositiveIntegerField(default=0)
    repos = models.PositiveIntegerField(default=0)
    low_rate_limit = models.BooleanField(default=False)
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=300, default="", blank=True)  # the last failed request, if any

    def __str__(self) -> str:
        return f"collection {self.started_at:%F %T}"


class LearnIngest(models.Model):
    """One run of the live feedback ingest into the private `factory-learn` ledger: counts only, never the words."""

    at = models.DateTimeField()
    events = models.PositiveIntegerField(default=0)  # new to the ledger this run
    fetched = models.PositiveIntegerField(default=0)  # read from GitHub, before the ledger dropped strangers and repeats
    failed_repos = models.PositiveIntegerField(default=0)

    def __str__(self) -> str:
        return f"learn ingest {self.at:%F %T}"


class EtagCache(models.Model):
    """A GitHub response kept with its ETag so an unchanged URL costs no rate limit."""

    url = models.CharField(max_length=500, primary_key=True)
    etag = models.CharField(max_length=200)
    body = models.TextField()

    def __str__(self) -> str:
        return self.url


class ChangeStamp(models.Model):
    """The one row both gunicorn workers read to tell whether anything changed; `core.collect.bump_stamp` moves it."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    value = models.PositiveBigIntegerField(default=0)

    def __str__(self) -> str:
        return f"stamp {self.value}"


class DisplaySettings(models.Model):
    """The dashboard's display choices, one row like ChangeStamp. `core.config.current()` reads it; with no row the defaults here apply."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    fold_after = models.PositiveSmallIntegerField(default=6)
    shipped_hours = models.PositiveSmallIntegerField(default=24)
    not_started_minutes = models.PositiveSmallIntegerField(default=30)
    ghost_minutes = models.PositiveSmallIntegerField(default=5)
    stale_minutes = models.PositiveSmallIntegerField(default=5)
    activity_page = models.PositiveSmallIntegerField(default=15)
    rollout_clean_runs = models.PositiveSmallIntegerField(default=3)
    activity_window = models.CharField(max_length=8, default="7d")
    activity_refresh = models.PositiveSmallIntegerField(default=60)
    metrics_window = models.CharField(max_length=8, default="30d")
    ledger_weeks = models.PositiveSmallIntegerField(default=8)
    # Capacity: how old a reading may be, by source, and how many missed refreshes in a row make a gap.
    claude_fresh_minutes = models.PositiveSmallIntegerField(default=15)
    codex_fresh_minutes = models.PositiveSmallIntegerField(default=15)
    capacity_gap_after = models.PositiveSmallIntegerField(default=3)
    # Dispatch: the share of each window kept for the Owner's interactive work, the estimated cost of one attempt, how long a wait
    # promotes a Task a lane, and how many execution slots there are and how much CPU, memory and disk must stay free to start one.
    dispatch_reserve_pct = models.PositiveSmallIntegerField(default=15)
    attempt_cost_pct = models.PositiveSmallIntegerField(default=5)
    aging_hours = models.PositiveSmallIntegerField(default=6)
    execution_slots = models.PositiveSmallIntegerField(default=1)
    min_cpu_free_pct = models.PositiveSmallIntegerField(default=20)
    min_memory_free_pct = models.PositiveSmallIntegerField(default=20)
    min_disk_free_pct = models.PositiveSmallIntegerField(default=15)

    def __str__(self) -> str:
        return "display settings"


class Delivery(models.Model):
    """One signed notification from GitHub, kept only as a wakeup: which issue to read again."""

    delivery_id = models.CharField(max_length=100, unique=True)
    repo = models.CharField(max_length=100)
    number = models.PositiveIntegerField()
    received_at = models.DateTimeField()
    processed_at = models.DateTimeField(null=True)

    def __str__(self) -> str:
        return f"{self.repo}#{self.number} ({self.delivery_id})"


class Task(models.Model):
    """One request the Owner made on an issue, and where it stands: queued, blocked, parked, running, done or cancelled."""

    class Status(models.TextChoices):
        QUEUED = "queued"
        BLOCKED = "blocked"
        PARKED = "parked"
        RUNNING = "running"
        DONE = "done"
        CANCELLED = "cancelled"

    repo = models.CharField(max_length=100)
    number = models.PositiveIntegerField()
    # "issue" for the issue itself, "comment:<id>" for one later Owner request: the same issue can hold several Tasks.
    request_id = models.CharField(max_length=100)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    reason = models.CharField(max_length=300, default="")  # why it is queued, blocked, parked or cancelled
    title = models.CharField(max_length=300, default="")
    # A hash of what the Owner wrote: a change to it refreshes a Task that has not started.
    revision = models.CharField(max_length=64, default="")
    # The only text an agent may read: the Owner's own words, never public discussion.
    agent_input = models.JSONField(default=dict)
    role = models.CharField(max_length=20, default="implementation")
    # The Task this one was split from or handed off by: it can never hold more permission than its parent.
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    # Supporting work an interactive session delegated: who asked, what, what must finish first, what came back and whether it was delivered.
    requested_by = models.CharField(max_length=100, default="", blank=True)  # the requesting session's id; empty for work that was not delegated
    ask = models.TextField(default="", blank=True)
    needs = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="needed_by")
    result = models.TextField(default="", blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    delivered_to = models.CharField(max_length=100, default="", blank=True)
    # A running Task waiting on its children has given its execution slot back; it takes one again before it carries on.
    yielded = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Scheduling: a higher priority starts first, and the oldest first among equals.
    priority = models.SmallIntegerField(default=0)
    # Which queue lane it waits in: urgent, feedback, work or routine. An Owner override goes ahead of every lane.
    lane = models.CharField(max_length=10, default="work")
    owner_override = models.BooleanField(default=False)
    # The Owner's or triage's guess at how hard it is (easy, medium or hard), written before an experiment allocates it; blank until then.
    difficulty = models.CharField(max_length=10, default="", blank=True)
    # "discovery" for work a Sweep found; `depth` counts how many discovered Tasks led to this one, which bounds recursion.
    origin = models.CharField(max_length=12, default="", blank=True)
    depth = models.PositiveSmallIntegerField(default=0)
    # Tasks in other repos that belong to the same finding; each keeps its own permissions, tests and PR.
    related = models.ManyToManyField("self", symmetrical=True, blank=True)

    class Recovery(models.TextChoices):
        NONE = ""
        RECOVERING = "recovering"  # a restart is checking whether its worker survived
        WAITING_TO_RESUME = "waiting_to_resume"  # its worker is gone and nothing it did is in doubt: it resumes once
        OWNER_ACTION = "owner_action"  # what happened is uncertain, so nothing replays until the Owner decides

    # Set while a scheduler holds the Task; the Task is RUNNING from the claim until it finishes.
    claimed_by = models.CharField(max_length=100, default="")
    worker_ref = models.CharField(max_length=100, default="")  # identifies the disposable worker process
    recovery = models.CharField(max_length=20, choices=Recovery.choices, default=Recovery.NONE, blank=True)
    resumes = models.PositiveSmallIntegerField(default=0)  # how many times the scheduler restarted its worker
    unconfirmed_write = models.BooleanField(default=False)  # a write outside the workspace began and was not confirmed
    # A heartbeat only proves the worker is alive; progress is what the worker confirmed it did.
    heartbeat_at = models.DateTimeField(null=True)
    progress_at = models.DateTimeField(null=True)
    progress_note = models.CharField(max_length=300, default="")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repo", "number", "request_id"], name="task_repo_number_request")]
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.repo}#{self.number} {self.request_id}"


class Investigation(models.Model):
    """What one Sweep looked at, kept privately: the evidence it saw, the revision, and what came of it (nothing useful included)."""

    repo = models.CharField(max_length=100)
    area = models.CharField(max_length=200)
    revision = models.CharField(max_length=64, default="")
    evidence = models.JSONField(default=list)  # sanitized at collection: only the Owner's and trusted words
    evidence_hash = models.CharField(max_length=64)
    outcome = models.CharField(max_length=10)  # proposed, asked, dismissed or nothing
    reason = models.CharField(max_length=300, default="")
    created_at = models.DateTimeField()
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.SET_NULL, related_name="investigations")
    # Set when an outcome of "asked" waits on the Owner (what is open: a choice, a conflict or a one-way door), until they answer.
    question = models.CharField(max_length=300, default="", blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["repo", "area"])]

    def __str__(self) -> str:
        return f"{self.repo} {self.area}: {self.outcome}"


class CapacityReservation(models.Model):
    """What a started Task holds in each window of its provider until it ends, so the next decision cannot spend the same capacity twice."""

    task = models.OneToOneField(Task, on_delete=models.CASCADE, related_name="reservation")
    profile = models.CharField(max_length=40)
    provider = models.CharField(max_length=10)
    cost = models.FloatField()  # a fraction of each window
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.task} holds {self.cost:.0%} of {self.provider}"


class DispatchDecision(models.Model):
    """The latest scheduling decision for a Task, kept as it stood then: later readings never rewrite the evidence."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="decisions")
    at = models.DateTimeField()
    outcome = models.CharField(max_length=10)  # dispatch, queued or rejected
    mode = models.CharField(max_length=10, default="")
    profile = models.CharField(max_length=40, default="", blank=True)  # the profile it started on
    primary = models.CharField(max_length=300, default="", blank=True)
    secondary = models.JSONField(default=list)
    evidence = models.JSONField(default=list)  # one line per check, as read at decision time
    next_check_at = models.DateTimeField(null=True)
    waited_seconds = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-at", "-id"]

    def __str__(self) -> str:
        return f"{self.task}: {self.outcome}"


class SchedulerControl(models.Model):
    """The one row holding the Owner's global pause, so it survives a restart: while `paused`, no Task starts or resumes."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    paused = models.BooleanField(default=False)
    reason = models.CharField(max_length=300, default="")
    paused_at = models.DateTimeField(null=True)
    # The Owner's separate pause for discovery: no new discovered work starts, and what already exists carries on.
    discovery_paused = models.BooleanField(default=False)
    discovery_reason = models.CharField(max_length=300, default="", blank=True)  # set when the Stage 5 gate paused discovery by itself; cleared on resume

    def __str__(self) -> str:
        return "paused" if self.paused else "running"


class SettingsVersion(models.Model):
    """One saved change to the overrides at a scope: the full override set after the change, never edited afterwards."""

    class Scope(models.TextChoices):
        GLOBAL = "global"
        REPO = "repo"
        TASK = "task"

    scope = models.CharField(max_length=10, choices=Scope.choices)
    scope_key = models.CharField(max_length=100, default="")  # "" for global, the repo for a repo, the Task id for a task
    values = models.JSONField(default=dict)
    actor = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns "global v3" style text: the scope and version id."""
        return f"{self.scope} {self.scope_key} v{self.id}".replace("  ", " ")


class AuditEntry(models.Model):
    """One grant or denial of a consequential action: who asked, at which scope, under which settings version, and the outcome."""

    actor = models.CharField(max_length=40)
    role = models.CharField(max_length=20, default="")
    action = models.CharField(max_length=40)
    scope = models.CharField(max_length=10, default="")
    scope_key = models.CharField(max_length=100, default="")
    granted = models.BooleanField()
    reason = models.CharField(max_length=300, default="")
    policy_version = models.PositiveIntegerField(default=0)  # the newest SettingsVersion id when it was decided
    task_id = models.PositiveIntegerField(null=True)
    detail = models.JSONField(default=dict)  # what was asked, with any credential-like value redacted
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the action, its actor and whether it was granted."""
        return f"{self.action} by {self.actor}: {'granted' if self.granted else 'denied'}"


class InboxEntry(models.Model):
    """One thing that needs the Owner, or did until it cleared: kept so a repeat of the same trouble notifies only once."""

    class Kind(models.TextChoices):
        QUESTION = "question"
        PR = "pr"
        FAILURE = "failure"
        INCIDENT = "incident"
        SECURITY = "security"
        PROPOSAL = "proposal"
        EXPERIMENT = "experiment"

    key = models.CharField(max_length=150, unique=True)  # what the entry is about, so a later look finds the same row
    kind = models.CharField(max_length=12, choices=Kind.choices)
    repo = models.CharField(max_length=100, default="")
    number = models.PositiveIntegerField(null=True)  # with `repo`, the issue or PR it groups under
    task_id = models.PositiveIntegerField(null=True)  # the Task it is about, when it is about one
    urgent = models.BooleanField(default=False)  # a serious security concern: it notifies the moment it is seen
    title = models.CharField(max_length=300, default="")
    summary = models.CharField(max_length=300, default="")  # for the dashboard only; never sent outside
    signature = models.CharField(max_length=64, default="")  # a hash of what is materially true now
    notified_signature = models.CharField(max_length=64, default="")  # the signature last sent outside
    notified_at = models.DateTimeField(null=True)
    first_seen_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the kind and key."""
        return f"{self.kind} {self.key}"


class AgentSession(models.Model):
    """One interactive Claude or Codex session that registered itself: where it runs and what it is doing, never its transcript."""

    session_id = models.CharField(max_length=100, unique=True)
    provider = models.CharField(max_length=20)  # "claude" or "codex"
    repo = models.CharField(max_length=100)
    directory = models.CharField(max_length=300, default="")
    model = models.CharField(max_length=60, default="")
    reasoning = models.CharField(max_length=30, default="")
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    activity = models.CharField(max_length=300, default="")  # the last short note of what it is doing
    # Only a hash of the session's own credential is kept; it scopes the session to its own claims.
    token_hash = models.CharField(max_length=64)
    started_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True)
    # The session this one continues: results delegated by the earlier session are delivered here once it has closed.
    continues = models.CharField(max_length=100, default="", blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the provider and session id."""
        return f"{self.provider} {self.session_id}"


class WorkClaim(models.Model):
    """A renewable claim on one piece of conflicting work: one holder at a time per repo and subject.

    An expired claim is not free: it waits in `reconciling` until someone checks what the holder left behind.
    """

    class Status(models.TextChoices):
        ACTIVE = "active"
        RECONCILING = "reconciling"
        RELEASED = "released"

    repo = models.CharField(max_length=100)
    subject = models.CharField(max_length=200)  # "implementation:#12" or "decision:<name>"
    kind = models.CharField(max_length=20)  # "implementation" or "decision"
    holder = models.CharField(max_length=100)  # a session id, or a scheduler id
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    claimed_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    outcome = models.CharField(max_length=300, default="")  # what reconciliation or release found
    mirrored = models.BooleanField(default=False)  # the claim's marker on GitHub matches this row
    wayfinder = models.BooleanField(default=False)  # a Wayfinder claim, which is mirrored on GitHub

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["repo", "subject"],
                condition=models.Q(status__in=["active", "reconciling"]),
                name="one_open_claim_per_subject",
            )
        ]

    def __str__(self) -> str:
        """Returns the subject, its holder and the status."""
        return f"{self.repo} {self.subject}: {self.holder} ({self.status})"


class Triage(models.Model):
    """What triage concluded about one issue, the question it is waiting on and every question and answer so far."""

    repo = models.CharField(max_length=100)
    number = models.PositiveIntegerField()
    task = models.ForeignKey(Task, null=True, on_delete=models.SET_NULL, related_name="triages")
    # ready, needs-info, human-decision, parked or blocked
    outcome = models.CharField(max_length=20)
    brief = models.TextField(default="")  # the implementation brief a ready outcome hands on
    evidence = models.JSONField(default=list)  # short sanitized lines the outcome rests on
    question = models.TextField(default="")  # non-empty while the issue waits for the Owner
    revision = models.CharField(max_length=64, default="")  # the Task's revision when triaged: a parked or blocked hold ends when it changes
    after_comment_id = models.BigIntegerField(default=0)  # a GitHub comment answers only if it is newer than this
    history = models.JSONField(default=list)  # questions, answers and outcomes in order, each with a unique id
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repo", "number"], name="triage_repo_number")]

    def __str__(self) -> str:
        return f"{self.repo}#{self.number} {self.outcome}"


class Experiment(models.Model):
    """A randomized comparison the Owner runs: which groups, in what proportions, over which work. It never routes by past results."""

    class Status(models.TextChoices):
        ACTIVE = "active"
        PAUSED = "paused"
        ENDED = "ended"

    name = models.CharField(max_length=60, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    groups = models.JSONField(default=list)  # [{"name": "a", "profile": "claude-expert", "weight": 1}, ...]
    roles = models.JSONField(default=list)  # eligible roles; empty means every role
    repos = models.JSONField(default=list)  # eligible repositories; empty means every repository
    categories = models.JSONField(default=list)  # eligible anticipated difficulties; empty means all of them
    checkpoints = models.JSONField(default=list)  # allocation counts at which the experiment pauses for the Owner to look
    max_assignments = models.PositiveIntegerField(null=True, blank=True)  # optional limit; null is open-ended
    pause_after_overrides = models.PositiveIntegerField(null=True, blank=True)  # optional: pause once this many were overridden
    config_version = models.PositiveIntegerField(default=1)  # bumped with each configuration change, so deviations stay explainable
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        """Returns the name and where it stands."""
        return f"{self.name} ({self.status})"


class ExperimentEvent(models.Model):
    """One change to an experiment, with the Owner's reason: created, configured, paused, resumed, ended or checkpoint."""

    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=12)
    reason = models.CharField(max_length=300, default="")
    config_version = models.PositiveIntegerField(default=1)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the experiment and what happened."""
        return f"{self.experiment.name}: {self.kind}"


class ExperimentAssignment(models.Model):
    """What one Task was allocated, kept as drawn: the original group never changes, whatever later runs on or overrides it."""

    task = models.OneToOneField(Task, on_delete=models.CASCADE, related_name="assignment")
    experiment = models.ForeignKey(Experiment, on_delete=models.PROTECT, related_name="assignments")
    # The characteristics recorded before the draw.
    role = models.CharField(max_length=20)
    repo = models.CharField(max_length=100)
    difficulty = models.CharField(max_length=10)
    group = models.CharField(max_length=40)  # the original group
    profile = models.CharField(max_length=40)  # that group's profile when it was drawn
    config_version = models.PositiveIntegerField(default=1)
    drawn_at = models.DateTimeField(auto_now_add=True)
    # What actually ran, and an explicit Owner override with its reason.
    actual_profile = models.CharField(max_length=40, default="", blank=True)
    override_profile = models.CharField(max_length=40, default="", blank=True)
    override_reason = models.CharField(max_length=300, default="", blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the Task and its original group."""
        return f"{self.task} in {self.group}"

    @property
    def overridden(self) -> bool:
        """True when the Owner explicitly chose another profile than the group's."""
        return bool(self.override_profile)

    @property
    def mixed(self) -> bool:
        """True when what ran is not the group's profile, so the result is not a direct single-profile one."""
        return bool(self.actual_profile) and self.actual_profile != self.profile


class Incident(models.Model):
    """Repeated observations of one trouble, grouped and kept privately; only a validated scrubbed brief ever leaves for implementation."""

    key = models.CharField(max_length=150, unique=True)  # repo and signal, so a repeat finds the same row
    repo = models.CharField(max_length=100)
    signal = models.CharField(max_length=60)
    kind = models.CharField(max_length=10)  # anomaly, failure or security
    serious = models.BooleanField(default=False)  # a serious security concern: it alerts the moment it is seen
    observations = models.PositiveIntegerField(default=0)
    first_seen_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    route = models.CharField(max_length=15, default="observation")  # observation, investigation, instrumentation, dismissal, implementation or owner
    reason = models.CharField(max_length=300, default="")
    diagnosis = models.TextField(default="", blank=True)  # private: the analyst's findings, never sent to the implementation workspace
    reproduced = models.BooleanField(default=False)
    brief = models.JSONField(default=dict)  # the validated scrubbed brief, once there is one
    brief_hash = models.CharField(max_length=64, default="")
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.SET_NULL, related_name="incidents")  # the implementation Task it was handed to
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the key and route."""
        return f"{self.key}: {self.route}"


class Advice(models.Model):
    """One request to the other vendor's coordinator for an opinion, a critique or a formal review of a Task's work.

    The context it was prepared from is versioned. The coordinator's response and the Owner's judgment of it are separate fields.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="advice")
    kind = models.CharField(max_length=10)  # opinion (proposal withheld), critique (proposal included) or review (mandatory)
    requester = models.CharField(max_length=20)  # the provider whose coordinator asks
    adviser = models.CharField(max_length=20)  # the other provider
    status = models.CharField(max_length=15)  # awaiting_owner, queued, delivered, skipped or refused
    reason = models.CharField(max_length=300, default="")
    context_version = models.CharField(max_length=64, default="")
    context = models.JSONField(default=dict)  # what the adviser was given: item name -> text (the proposal only for critique and review)
    response = models.TextField(default="", blank=True)  # the adviser coordinator's answer, as given
    stale = models.BooleanField(default=False)  # an input changed after the context was prepared
    owner_judgment = models.TextField(default="", blank=True)  # the Owner's decision on the response, never the coordinator's words
    judged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the kind, direction and status."""
        return f"{self.kind} {self.requester}->{self.adviser}: {self.status}"


class BoardRecord(models.Model):
    """One incident, retro, report or security finding moved from the private Board, with where it came from.

    Private: nothing here is served by a page or sent in a report; the Board's text stays in this table and its encrypted backups.
    """

    board = models.CharField(max_length=100)  # the source repo, owner/name: provenance
    number = models.PositiveIntegerField()  # its issue number there
    kind = models.CharField(max_length=10)  # incident, security, retro or report
    title = models.CharField(max_length=300, default="")
    body = models.TextField(default="", blank=True)
    state = models.CharField(max_length=10, default="")
    labels = models.JSONField(default=list)
    comments = models.JSONField(default=list)  # author, text and time of each, as the Board had them
    links = models.JSONField(default=list)  # Board issue numbers it names
    external_links = models.JSONField(default=list)  # owner/repo#N it names in the app repos
    opened_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    content_hash = models.CharField(max_length=64)  # of everything above, so a repeat import and a restore can tell what changed

    class Meta:
        ordering = ["board", "number"]
        constraints = [models.UniqueConstraint(fields=["board", "number"], name="one_record_per_board_issue")]

    def __str__(self) -> str:
        """Returns the source and kind, never the text."""
        return f"{self.board}#{self.number} ({self.kind})"


class BoardImport(models.Model):
    """One run of the Board migration: numbers only, and whether it reconciled (verified) or must pause."""

    board = models.CharField(max_length=100)
    at = models.DateTimeField()
    source_total = models.PositiveIntegerField()
    classified = models.PositiveIntegerField()
    skipped = models.PositiveIntegerField()
    created = models.PositiveIntegerField()
    updated = models.PositiveIntegerField()
    unchanged = models.PositiveIntegerField()
    discrepancies = models.JSONField(default=list)  # sentences with counts, no record text
    status = models.CharField(max_length=10)  # verified or paused
    restore_verified_at = models.DateTimeField(null=True, blank=True)  # a backup of this store was decrypted and matched it

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the board and status."""
        return f"{self.board} import: {self.status}"


class Verification(models.Model):
    """What a Task's change was expected to do, checked against the revision that actually reached production.

    Only aggregates are kept (counts, means, signal names): never a raw measurement, a host or a record.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="verifications")
    app = models.CharField(max_length=100)  # the app as `deploys.jsonl` names it
    merge_sha = models.CharField(max_length=64)  # the revision the change merged as
    metric = models.CharField(max_length=60)  # the outcome that should move, by name
    expected = models.CharField(max_length=300)  # the expected outcome, in words
    direction = models.CharField(max_length=4)  # up or down: which way is an improvement
    baseline = models.FloatField(null=True, blank=True)  # the mean before, when one is available
    window_hours = models.PositiveIntegerField()  # how long after deployment to observe
    regression_signals = models.JSONField(default=dict)  # signal name -> highest value still acceptable
    status = models.CharField(max_length=15, default="awaiting_deploy")  # awaiting_deploy, observing, improvement, regression or inconclusive
    deployed_at = models.DateTimeField(null=True, blank=True)  # when the host reported this revision deployed, never when the PR opened
    overlaps = models.JSONField(default=list)  # short shas of other deploys of the app inside the window
    samples = models.JSONField(default=list)  # [[iso time, value], ...] of the metric
    breaches = models.JSONField(default=dict)  # regression signal name -> highest value seen
    evidence = models.JSONField(default=dict)  # the verdict's aggregates: samples, mean, change, attribution, reason
    followup = models.CharField(max_length=10, default="")  # "", none or owner: set once, so a follow-up starts once
    concluded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        """Returns the metric and status."""
        return f"{self.metric}: {self.status}"


class TaskOutcome(models.Model):
    """What was captured about one Task's result, for comparing assignments: kept private, never copied to the public tracker.

    Each list holds plain records that `core.evaluation` reads; a record that is missing stays missing and is never counted as zero.
    """

    task = models.OneToOneField(Task, on_delete=models.CASCADE, related_name="outcome")
    accepted_at = models.DateTimeField(null=True, blank=True)  # when the Owner accepted the work; null while it is not accepted
    escalated = models.BooleanField(default=False)  # the work went to a more capable profile or to the Owner
    review_state = models.CharField(max_length=10, default="missing")  # clean, findings, shared or missing
    efforts = models.JSONField(default=list)  # [{"kind": "intended", "count": 1, "minutes": 5}], minutes optional
    events = models.JSONField(default=list)  # [{"kind": "defect", "at": iso, "attribution": "clear"}]
    findings = models.JSONField(default=list)  # [{"review": "own", "disposition": "accepted", "validation": "confirmed", "judgment": ""}]
    spans = models.JSONField(default=list)  # [{"start": iso, "end": iso}] of work, never of waits
    consumption = models.JSONField(default=list)  # [{"tokens": 1200, "quota": null, "account_wide": false}], each part optional

    def __str__(self) -> str:
        """Returns the Task the outcome belongs to."""
        return f"outcome of {self.task}"


class RolloutControl(models.Model):
    """The one row for the Owner's rollout switch and the routes held on every repo; the switch is off until the Owner turns it on."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    enabled = models.BooleanField(default=False)
    held = models.JSONField(default=dict)  # route -> why it was rolled back; held on every repo until the Owner resumes it
    outside = models.JSONField(default=list)  # names of the outside checks that failed last time (ADR 0013, 0014); empty when all passed

    def __str__(self) -> str:
        """Returns whether the rollout runs."""
        return "rollout on" if self.enabled else "rollout off"


class RolloutRoute(models.Model):
    """One route on one repo as the rollout moves it from the hosted router to the local executor."""

    class State(models.TextChoices):
        WAITING = "waiting"
        CUTTING_OVER = "cutting_over"
        PROVING = "proving"
        PROVEN = "proven"
        ROLLED_BACK = "rolled_back"

    repo = models.CharField(max_length=100)
    route = models.CharField(max_length=24)
    state = models.CharField(max_length=12, choices=State.choices, default=State.WAITING)
    step = models.CharField(max_length=12, default="")  # the side effect begun and not yet confirmed, so a restart repeats it (all are idempotent)
    clean_runs = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=300, default="")  # why it was rolled back, or what the repo's rollout is paused on
    note = models.CharField(max_length=600, default="")  # branches left alone, feedback kept pending: counts and numbers only
    paused = models.BooleanField(default=False)  # the reconcile list held something unsafe: this repo's rollout waits for the Owner
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["repo", "id"]
        constraints = [models.UniqueConstraint(fields=["repo", "route"], name="one_rollout_row")]

    def __str__(self) -> str:
        """Returns the repo, route and state."""
        return f"{self.repo} {self.route}: {self.state}"


class RolloutRun(models.Model):
    """One local run the executor reported for a cut-over route: how it ended, and how long GitHub's event took to reach it."""

    source_id = models.CharField(max_length=80, unique=True)  # the executor's own id, so reading its file twice counts once
    repo = models.CharField(max_length=100)  # "*" for a poll that failed before it reached any repo
    route = models.CharField(max_length=24)
    key = models.CharField(max_length=120, default="")  # the executor's ledger key for the work: the same key twice is a duplicate dispatch
    outcome = models.CharField(max_length=10)  # done, stuck, failed or duplicate
    wake_seconds = models.FloatField(null=True)  # GitHub event to local dispatch, when a wake started it (Stage 4 measurement)
    at = models.DateTimeField()
    judged = models.BooleanField(default=False)  # counted toward proving or rolling back

    class Meta:
        ordering = ["at", "id"]

    def __str__(self) -> str:
        """Returns the repo, route and outcome."""
        return f"{self.repo} {self.route}: {self.outcome}"


class DiscoveryRepo(models.Model):
    """A repo the rollout turned discovery on for, once its triage and steward routes were proven (and, past lead-finder, once lead-finder passed the gate)."""

    repo = models.CharField(max_length=100, unique=True)
    enabled_at = models.DateTimeField()

    def __str__(self) -> str:
        """Returns the repo."""
        return f"discovery on {self.repo}"


class GateEvidence(models.Model):
    """One recorded observation for a Stage 5 gate item: it passed or failed on one repo. `key` names the record it came from, so it counts once."""

    item = models.CharField(max_length=12)
    repo = models.CharField(max_length=100)
    outcome = models.CharField(max_length=4)  # pass or fail
    key = models.CharField(max_length=120, unique=True)
    at = models.DateTimeField()
    judged = models.BooleanField(default=False)  # a failure that already paused discovery

    class Meta:
        ordering = ["at", "id"]

    def __str__(self) -> str:
        """Returns the item, repo and outcome."""
        return f"{self.item} on {self.repo}: {self.outcome}"
