"""Synthetic demo data for the dashboard's screenshots. Invented repos and numbers, never real data.

Run by scripts/compare inside `manage.py shell`, against a throwaway sqlite database. It uses only the
models' long-stable fields, so it also runs against the default branch before a model change merges.
Add a row here when a page needs data it doesn't show yet.
"""
import random
from datetime import timedelta

from core.models import (
    CapacityAttempt,
    CapacitySample,
    Collection,
    Deploy,
    DispatchDecision,
    Event,
    Experiment,
    ExperimentAssignment,
    HostState,
    Investigation,
    Report,
    Run,
    Task,
    TaskOutcome,
    UsageReading,
    WorkItem,
)
from django.utils import timezone

rng = random.Random(7)
now = timezone.now()
REPOS = ["demo/shop", "demo/blog", "demo/api"]
KINDS = ["triage", "implement", "implement", "steward", "audit"]
RESULTS = ["ready", "pr", "pr", "stuck", "needs-info", "none (no result line)"]
TITLES = {
    "demo/shop": ["Cart total ignores the discount code", "Add a stock count to product pages", "Order emails show UTC times",
                  "Paginate the admin order list", "Retry failed payment webhooks", "Cache the category tree",
                  "Checkout fails on a blank postcode", "Export orders as CSV"],
    "demo/blog": ["Draft preview 404s after a rename", "Add an RSS feed per tag", "Image uploads lose EXIF rotation",
                  "Show reading time on posts", "Sitemap lists unpublished posts", "Lazy-load images below the fold",
                  "Comment form accepts empty bodies", "Dark mode for code blocks"],
    "demo/api": ["Rate-limit the login endpoint", "Add cursor pagination to /orders", "Return 404, not 500, for unknown IDs",
                 "Document the webhook payloads", "Speed up the bookings report query", "Add idempotency keys to POST /payments",
                 "Token refresh fails at midnight UTC", "Serve the API under /v2"],
}
SHIPPED = ["Fix the tax rounding on refunds", "Add search to the order list", "Validate the coupon expiry date", "Show the courier on shipped orders",
           "Fix the broken link in the receipt email", "Add a low-stock alert", "Sort products by newest", "Fix currency on the invoice PDF",
           "Remember the last payment method"]

n = 0
for repo in REPOS:
    for i in range(1, 9):
        n += 1
        merged = i % 3 != 0
        opened = now - timedelta(days=rng.randint(1, 80))
        item = WorkItem.objects.create(
            kind="agent_pr" if i % 2 else "issue", repo=repo, number=i, title=TITLES[repo][i - 1],
            url=f"https://example.invalid/{repo}/{i}", state=("merged" if merged else "open") if i % 2 else "open",
            labels=["agent-working"] if i == 8 else [], created_at=opened, updated_at=opened + timedelta(days=1),
            closed_at=opened + timedelta(days=1) if i % 2 and merged else None,
            ci_state=rng.choice(["green", "pending", "red"]) if i == 7 else "",
        )
        Event.objects.create(work_item=item, source_id=f"event:{n}", kind="labeled", at=opened, actor="demo-bot", detail="ready-for-agent")

# A Card that moved into On the PR 3 min ago: the Kanban shows a ghost for it in Building.
fresh = WorkItem.objects.create(kind="issue", repo="demo/blog", number=20, title="Add tag pages to the sitemap", url="https://example.invalid/demo/blog/20",
                                labels=["agent-working"], created_at=now - timedelta(hours=2), updated_at=now - timedelta(hours=1))
# An undecided Pitch: it needs the Owner. The base side has no such kind, so it shows only after.
WorkItem.objects.create(kind="pitch", repo="demo/blog", number=30, title="Rename slugify() to make_slug(): two helpers share the name", url="https://example.invalid/demo/blog/30",
                        labels=["pitch", "naming"], created_at=now - timedelta(hours=3), updated_at=now - timedelta(hours=3))
# Dependency lines on Now cards: one blocked issue, one blocking issue, one both. The base side predates the fields.
has_deps = any(f.name == "blocked_by" for f in WorkItem._meta.fields)
for number, by, blocks in ((22, 2, 0), (23, 0, 1), (24, 1, 3)):
    WorkItem.objects.create(kind="issue", repo="demo/blog", number=number, title={22: "Publish scheduled posts", 23: "Add a publish_at field to posts", 24: "Email subscribers on publish"}[number], url=f"https://example.invalid/demo/blog/{number}",
                            labels=["ready-for-agent"], created_at=now - timedelta(hours=5), updated_at=now - timedelta(hours=4),
                            **({"blocked_by": by, "blocking": blocks} if has_deps else {}))
WorkItem.objects.create(kind="agent_pr", repo="demo/blog", number=21, title="Add tag pages to the sitemap", url="https://example.invalid/demo/blog/21",
                        state="open", origin_repo=fresh.repo, origin_number=fresh.number, ci_state="pending", created_at=now - timedelta(minutes=3))

# An app whose Shipped cell overflows: nine PRs merged in the last day, so the cell folds behind "Show 3 more".
for i in range(1, 10):
    shipped = now - timedelta(hours=i)
    WorkItem.objects.create(kind="issue", repo="demo/store", number=i, title=SHIPPED[i - 1], url=f"https://example.invalid/demo/store/{i}",
                            state="closed", created_at=shipped - timedelta(hours=3), updated_at=shipped, closed_at=shipped)
    WorkItem.objects.create(kind="agent_pr", repo="demo/store", number=100 + i, title=SHIPPED[i - 1], url=f"https://example.invalid/demo/store/{100 + i}",
                            state="merged", origin_repo="demo/store", origin_number=i, created_at=shipped - timedelta(hours=1), closed_at=shipped)

# Recently shipped work in the other apps, so Shipped isn't one app's column: (repo, number, title, hours since merge).
for repo, number, title, hours in (
    ("demo/blog", 40, "Fix the broken pagination on tag pages", 2),
    ("demo/blog", 41, "Add Open Graph tags to posts", 7),
    ("demo/shop", 40, "Checkout keeps the basket after login", 1),
    ("demo/shop", 41, "Show delivery dates at checkout", 4),
    ("demo/shop", 42, "Fix the VAT line on B2B invoices", 9),
    ("demo/api", 40, "Validate dates in the bookings filter", 5),
):
    shipped = now - timedelta(hours=hours)
    WorkItem.objects.create(kind="issue", repo=repo, number=number, title=title, url=f"https://example.invalid/{repo}/{number}",
                            state="closed", created_at=shipped - timedelta(hours=4), updated_at=shipped, closed_at=shipped)
    WorkItem.objects.create(kind="agent_pr", repo=repo, number=100 + number, title=title, url=f"https://example.invalid/{repo}/{100 + number}",
                            state="merged", origin_repo=repo, origin_number=number, created_at=shipped - timedelta(hours=2), closed_at=shipped)

for run_id in range(1, 160):
    started = now - timedelta(days=rng.random() * 85, hours=rng.random() * 24)
    kind = rng.choice(KINDS)
    Run.objects.create(
        repo=rng.choice(REPOS), run_id=run_id, job=f"{kind} ({run_id})", kind=kind, status="completed",
        conclusion="success", started_at=started, finished_at=started + timedelta(minutes=rng.randint(2, 30)),
        result=rng.choice(RESULTS), duration_s=rng.randint(120, 1800), turns=rng.randint(5, 80), cost_usd=round(rng.random() * 4, 2),
    )

# The latest Usage reading, taken by the dashboard itself: the Status band's Usage block.
Run.objects.create(
    repo="demo/shop", run_id=1000, job="implement (1000)", kind="implement", status="completed", conclusion="success",
    started_at=now - timedelta(minutes=50), finished_at=now - timedelta(minutes=38), result="pr", duration_s=720, turns=30, cost_usd=1.2,
)
UsageReading.objects.create(taken_at=now - timedelta(minutes=12), windows={
    "five_hour": {"utilization": 0.62, "resets_at": (now + timedelta(hours=2, minutes=10)).isoformat()},
    "seven_day": {"utilization": 0.84, "resets_at": (now + timedelta(days=3, hours=4)).isoformat()},
})
for provider, left, ok_for in (("claude", (0.38, 0.16), 3), ("codex", (0.71, 0.9), 0)):
    for i in range(5, -1, -1):
        at = now - timedelta(minutes=10 * i + 2)
        ok = i >= ok_for
        attempt = CapacityAttempt.objects.create(provider=provider, at=at, ok=ok, source="demo", probe=provider == "claude", error="" if ok else "no usable reading")
        for window, remaining in zip(("five_hour", "seven_day"), left, strict=False):
            CapacitySample.objects.create(
                attempt=attempt, provider=provider, window=window, observed_at=at, remaining=remaining if ok else None,
                resets_at=now + timedelta(hours=2 if window == "five_hour" else 70), source="demo", error="" if ok else "no usable reading",
            )
Deploy.objects.create(at=now - timedelta(hours=3), app="demo/shop", sha="a" * 40, result="deployed", subject="Demo deploy")
Collection.objects.create(started_at=now - timedelta(seconds=40), duration_s=12, api_calls=40, repos=len(REPOS))
HostState.objects.create(key="relay", value={"ok": True}, updated_at=now)
Report.objects.create(
    week=(now - timedelta(days=7)).strftime("%Y-%m-%d"), filed_at=now - timedelta(days=1),
    factory={"runs": 159, "cost_usd": 210.5}, sessions={"count": 159},
    audit_markdown="Demo audit: nothing real here.",
)
print(f"demo data: {WorkItem.objects.count()} work items, {Run.objects.count()} runs")

# A Security finding on the Board, attributed to an app by label; the base side doesn't know the kind and shows nothing.
WorkItem.objects.create(kind="security", repo="demo/board", number=3, title="Search term is rendered unescaped", url="https://example.invalid/demo/board/3",
                        state="open", labels=["security", "app:shop", "severity:high"], created_at=now - timedelta(hours=6), updated_at=now - timedelta(hours=6))

# One queued Task with an override and a denied agent request, for the Tasks and settings pages.
from core import policy  # noqa: E402

demo_task = Task.objects.create(repo="demo/blog", number=20, request_id="issue", title="Add tag pages to the sitemap", reason="Eligible: waiting for a free execution slot.")
policy.change_overrides(policy.Actor(policy.OWNER), "repo", "demo/blog", {"priority": 2, "advice": "ask"})
policy.change_overrides(policy.Actor(policy.OWNER), "task", str(demo_task.id), {"minimum_tier": "expert"})
policy.change_overrides(policy.Actor("agent", demo_task.id), "task", str(demo_task.id), {"minimum_tier": "standard"})

# A Task held for the Owner after a lost worker, for Now → Needs you: its recovery controls show their consequences before confirming.
Task.objects.create(repo="demo/blog", number=21, request_id="issue", title="Publish the RSS feed", status="running", recovery="owner_action",
                    unconfirmed_write=True, reason="The worker was lost during a write that was never confirmed; replaying it could repeat it.")

# The scheduling decision behind that queued Task: held back by the one slot and a tight CPU, as it stood when it was made.
DispatchDecision.objects.create(
    task=demo_task, at=now, outcome="queued", mode="automatic", waited_seconds=2700,
    primary="every execution slot is taken (1 of 1 execution slot in use)", secondary=["cpu is 12 % free, needs 20 %"],
    evidence=["claude five_hour: 62 % left - 0 % reserved = 62 %; needs 5 % attempt + 15 % reserve = 20 %: fits",
              "slots: 1 of 1 execution slot in use", "cpu: 12 % free, needs 20 %: short", "memory: 58 % free, needs 20 %: ok", "disk: 71 % free, needs 15 %: ok"],
    next_check_at=now + timedelta(minutes=1),
)
Task.objects.filter(pk=demo_task.pk).update(created_at=now - timedelta(minutes=45))

# Invented experiment outcomes for the Evaluation page: two groups, accepted work, one still inside its 30 days, one with an ambiguous defect.
demo_experiment = Experiment.objects.create(name="demo-compare", groups=[{"name": "a", "profile": "claude-expert", "weight": 1}, {"name": "b", "profile": "codex-expert", "weight": 1}])
for index in range(12):
    group_name = "a" if index % 2 == 0 else "b"
    outcome_task = Task.objects.create(repo="demo/blog", number=100 + index, request_id="issue", title=f"Demo outcome {index}", status="done")
    made = ExperimentAssignment.objects.create(task=outcome_task, experiment=demo_experiment, role="implementation", repo="demo/blog", difficulty="easy", group=group_name,
                                               profile="claude-expert" if group_name == "a" else "codex-expert", actual_profile="claude-expert" if group_name == "a" else "codex-expert")
    ExperimentAssignment.objects.filter(pk=made.pk).update(drawn_at=now - timedelta(days=50 - index))
    accepted = now - timedelta(days=5 if index == 0 else 40 - index)
    TaskOutcome.objects.create(
        task=outcome_task, accepted_at=None if index == 3 else accepted, review_state="clean" if index % 3 else "findings",
        efforts=[{"kind": "intended", "count": 1, "minutes": 6}, {"kind": "corrective", "count": index % 2}, {"kind": "operational", "count": 1}],
        events=([{"kind": "defect", "at": (accepted + timedelta(days=3)).isoformat(), "attribution": "ambiguous" if index == 5 else "clear"}] if index in (5, 6) else []),
        findings=[{"review": "own", "disposition": "accepted", "validation": "confirmed", "judgment": "agree"}] if index % 3 == 0 else [],
        spans=[{"start": (accepted - timedelta(days=2)).isoformat(), "end": (accepted - timedelta(days=2) + timedelta(hours=2 + index % 3)).isoformat()}],
        consumption=[{"tokens": 40000 + index * 1000}] if index % 4 else [],
    )

# Investigations: the model long predates the page, so both sides can load it.
investigation_task = Task.objects.create(repo="demo/shop", number=300, request_id="issue", title="Cache the category tree")
for area, outcome, why, days, link in [
    ("catalog/", "proposed", "Repeated slow category queries; a cache is reversible.", 2, investigation_task),
    ("checkout/", "asked", "Dropping the legacy payment flow is a one-way door.", 1, None),
    ("docs/", "dismissed", "The wording differs but nothing is wrong.", 5, None),
    ("emails/", "nothing", "Nothing useful found at this revision.", 9, None),
]:
    Investigation.objects.create(
        repo="demo/shop", area=area, revision="3f9c2ab71d0e", evidence_hash=area, outcome=outcome, reason=why,
        created_at=now - timedelta(days=days), task=link, question="Drop the legacy payment flow?" if outcome == "asked" else "",
    )
