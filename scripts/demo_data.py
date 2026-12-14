"""Synthetic demo data for the dashboard's screenshots. Invented repos and numbers, never real data.

Run by scripts/compare inside `manage.py shell`, against a throwaway sqlite database. It uses only the
models' long-stable fields, so it also runs against the default branch before a model change merges.
Add a row here when a page needs data it doesn't show yet.
"""
import random
from datetime import timedelta

from django.utils import timezone

from core.models import Collection, Deploy, Event, HostState, Report, Run, WorkItem

rng = random.Random(7)
now = timezone.now()
REPOS = ["demo/shop", "demo/blog", "demo/software-factory"]
KINDS = ["triage", "implement", "implement", "steward", "audit"]
RESULTS = ["ready", "pr", "pr", "stuck", "needs-info", "none (no result line)"]

n = 0
for repo in REPOS:
    for i in range(1, 9):
        n += 1
        merged = i % 3 != 0
        opened = now - timedelta(days=rng.randint(1, 80))
        item = WorkItem.objects.create(
            kind="agent_pr" if i % 2 else "issue", repo=repo, number=i, title=f"Demo work item {i}",
            url=f"https://example.invalid/{repo}/{i}", state=("merged" if merged else "open") if i % 2 else "open",
            labels=["agent-working"] if i == 8 else [], created_at=opened, updated_at=opened + timedelta(days=1),
            closed_at=opened + timedelta(days=1) if i % 2 and merged else None,
            ci_state=rng.choice(["green", "pending", "red"]) if i == 7 else "",
        )
        Event.objects.create(work_item=item, source_id=f"event:{n}", kind="labeled", at=opened, actor="demo-bot", detail="ready-for-agent")

# A Card that moved into On the PR 3 min ago: the Kanban shows a ghost for it in Building.
fresh = WorkItem.objects.create(kind="issue", repo="demo/blog", number=20, title="Demo fresh PR", url="https://example.invalid/demo/blog/20",
                                labels=["agent-working"], created_at=now - timedelta(hours=2), updated_at=now - timedelta(hours=1))
# An undecided Pitch: it needs the Owner. The base side has no such kind, so it shows only after.
WorkItem.objects.create(kind="pitch", repo="demo/blog", number=30, title="Demo pitch: rename the helper", url="https://example.invalid/demo/blog/30",
                        labels=["pitch", "naming"], created_at=now - timedelta(hours=3), updated_at=now - timedelta(hours=3))
# Dependency lines on Now cards: one blocked issue, one blocking issue, one both. The base side predates the fields.
has_deps = any(f.name == "blocked_by" for f in WorkItem._meta.fields)
for number, by, blocks in ((22, 2, 0), (23, 0, 1), (24, 1, 3)):
    WorkItem.objects.create(kind="issue", repo="demo/blog", number=number, title=f"Demo dependency {number}", url=f"https://example.invalid/demo/blog/{number}",
                            labels=["ready-for-agent"], created_at=now - timedelta(hours=5), updated_at=now - timedelta(hours=4),
                            **({"blocked_by": by, "blocking": blocks} if has_deps else {}))
WorkItem.objects.create(kind="agent_pr", repo="demo/blog", number=21, title="Demo fresh PR", url="https://example.invalid/demo/blog/21",
                        state="open", origin_repo=fresh.repo, origin_number=fresh.number, ci_state="pending", created_at=now - timedelta(minutes=3))

# An app whose Shipped cell overflows: nine PRs merged in the last day, so the cell folds behind "Show 3 more".
for i in range(1, 10):
    shipped = now - timedelta(hours=i)
    WorkItem.objects.create(kind="issue", repo="demo/busy", number=i, title=f"Demo shipped change {i}", url=f"https://example.invalid/demo/busy/{i}",
                            state="closed", created_at=shipped - timedelta(hours=3), updated_at=shipped, closed_at=shipped)
    WorkItem.objects.create(kind="agent_pr", repo="demo/busy", number=100 + i, title=f"Demo shipped change {i}", url=f"https://example.invalid/demo/busy/{100 + i}",
                            state="merged", origin_repo="demo/busy", origin_number=i, created_at=shipped - timedelta(hours=1), closed_at=shipped)

for run_id in range(1, 160):
    started = now - timedelta(days=rng.random() * 85, hours=rng.random() * 24)
    kind = rng.choice(KINDS)
    Run.objects.create(
        repo=rng.choice(REPOS), run_id=run_id, job=f"{kind} ({run_id})", kind=kind, status="completed",
        conclusion="success", started_at=started, finished_at=started + timedelta(minutes=rng.randint(2, 30)),
        result=rng.choice(RESULTS), duration_s=rng.randint(120, 1800), turns=rng.randint(5, 80), cost_usd=round(rng.random() * 4, 2),
    )

# The latest Usage reading, taken when the newest Run finished: the Status band's Usage block.
Run.objects.create(
    repo="demo/shop", run_id=1000, job="implement (1000)", kind="implement", status="completed", conclusion="success",
    started_at=now - timedelta(minutes=50), finished_at=now - timedelta(minutes=38), result="pr", duration_s=720, turns=30, cost_usd=1.2,
    usage={"taken_at": (now - timedelta(minutes=38)).isoformat(), "windows": {
        "five_hour": {"utilization": 0.62, "resets_at": (now + timedelta(hours=2, minutes=10)).isoformat()},
        "seven_day": {"utilization": 0.84, "resets_at": (now + timedelta(days=3, hours=4)).isoformat()},
    }},
)
Deploy.objects.create(at=now - timedelta(hours=3), app="demo/shop", sha="a" * 40, result="deployed", subject="Demo deploy")
Collection.objects.create(started_at=now - timedelta(minutes=5), duration_s=12, api_calls=40, repos=len(REPOS))
HostState.objects.create(key="relay", value={"ok": True}, updated_at=now)
Report.objects.create(
    week=(now - timedelta(days=7)).strftime("%Y-%m-%d"), filed_at=now - timedelta(days=1),
    factory={"runs": 159, "cost_usd": 210.5}, sessions={"count": 159},
    audit_markdown="Demo audit: nothing real here.",
)
print(f"demo data: {WorkItem.objects.count()} work items, {Run.objects.count()} runs")

# A Security finding on the Board, attributed to an app by label; the base side doesn't know the kind and shows nothing.
WorkItem.objects.create(kind="security", repo="demo/board", number=3, title="Demo unescaped input in search", url="https://example.invalid/demo/board/3",
                        state="open", labels=["security", "app:shop", "severity:high"], created_at=now - timedelta(hours=6), updated_at=now - timedelta(hours=6))
