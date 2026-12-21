# Removing the retired hosted workflows

Agents can't push `.github/workflows/` (ADR 0014), so the Owner applies this by hand. The rollout finished: every route on every app repo is local and `docs/retirement.md` marks `update`, the pitch sweep and the Board's audit and learning **transferred**.

## Apply

**One approval.** Prepare one `agent/<n>` branch holding every change below plus #514's `board.yml` and `security-sweep.yml` callers and the gates of the second patch, then run `host/factory-publish show`, `approve` and `publish` once (`host/README.md`). The dashboard's Now list shows a single entry, "Retirement: approve one workflow publication", while `update.yml` or `sweep.yml` is still in the tree (`dashboard/core/retirement.py`).

**After the merge.** The scheduler deletes the repo variables the inventory (`docs/retirement.md`) lists and nothing reads, on every repo in `run-targets`, but only when `factory-publish`'s audit holds a spent approval and the retired workflows are gone from the tree. A variable something still reads is kept. Secrets are never deleted by an agent: the entry lists the unused ones by name with one `gh secret delete` command per repo, for the Owner's own session. Then run `manage.py drill` and `manage.py outside_check` once and read their results (#438, #439).

## Steps


1. Copy `docs/agents/factory-router-retired.yml` over `.github/workflows/factory.yml`. It drops the `update` job.
2. Delete `.github/workflows/update.yml` and `.github/workflows/sweep.yml`.
3. In `scripts/check`, delete the two `== sweep:` blocks that read `.github/workflows/sweep.yml`.
4. In `docs/retirement.md`, delete the rows for `factory.yml#update`, `update.yml#update` and the `sweep.yml` rows. `scripts/test-retirement` fails until you do.
5. `docs/setup.md` (daily sweep section) and `docs/how-it-works.md` still describe `sweep.yml`: reword them to the scheduler's Sweep Task.

`scripts/check` verifies the copy: it parses, has the `update` job gone and keeps every other job of the live router.

## Second patch: the private roles (#517)

The first patch above retires `update.yml` and `sweep.yml`. The Board's incident `route`, `triage` and `implement` jobs and `security-sweep.yml` have local workers now (#515, #516), but neither flag the rollout owns (`board`, `sweep`) says anything about them: `board` proves audit and retro, `sweep` proves the pitch sweep. Each of the two private roles is judged on its own (`manage.py roles`, `dashboard/core/roles.py`), and the order, canary and evidence checks are in [../private-roles-cutover.md](../private-roles-cutover.md). The Owner applies two patches, never before the role they touch shows **canary** there.

**Patch A: the gates.** Inert until the Board's `FACTORY_LOCAL_ROUTES` lists `incident` or `security`, so it can be published at any time and rolled back by deleting the token from the variable. Apply from the repo root with `git apply`:

```diff
--- a/.github/workflows/board.yml
+++ b/.github/workflows/board.yml
@@ -67,6 +67,7 @@
       && contains(github.event.issue.labels.*.name, 'incident')
       && !contains(github.event.issue.labels.*.name, 'agent-working')
       && !contains(github.event.issue.labels.*.name, 'wontfix')
+      && !contains(format(',{0},', vars.FACTORY_LOCAL_ROUTES), ',incident,')
       && (
         (github.event_name == 'issues' && github.event.label.name == 'incident'
          && !contains(github.event.issue.labels.*.name, 'ready-for-human'))
--- a/.github/workflows/security-sweep.yml
+++ b/.github/workflows/security-sweep.yml
@@ -26,6 +26,7 @@
 jobs:
   # Today's repo: the App repos sorted, indexed by the day number, so each comes round within the week.
   list:
+    if: ${{ !contains(format(',{0},', vars.FACTORY_LOCAL_ROUTES), ',security,') }}
     runs-on: ubuntu-latest
     timeout-minutes: 10
     outputs:
```

**Patch B: the removal.** Only when `manage.py roles` prints `retirable:` with the workflow named (every role it carries is `local`; the dashboard's Now list then shows "Retirement: board.yml and security-sweep.yml can go"):

1. Delete `.github/workflows/security-sweep.yml`, and `.github/actions/app-repos` once nothing else uses it (`grep -r app-repos .github`).
2. In `board.yml`, delete the `route`, `triage` and `implement` jobs and the incident-only steps they used. Keep `audit` and `retro` (they ride the `board` item). Delete `board.yml` itself only when both of those are retired too.
3. In `scripts/check`, delete any block that reads a deleted file; in `docs/retirement.md`, delete the rows of the deleted jobs (`scripts/test-retirement` fails until you do).
4. Remove the `incident` and `security` tokens from the Board's `FACTORY_LOCAL_ROUTES` once no workflow reads them.

Stale before this section: the first patch's old "Deferred" list called the Board's incidents and the security Sweep "no local replacement" and left `security-sweep.yml` and `app-repos` for ever. Both have local workers; patch B removes them.

## Still hosted after both patches

- `self.yml`: software-factory's own triage, steward, implement and update are still hosted.
- `FACTORY_LOCAL_ROUTES`, `FACTORY_MODEL` and the app secrets: `self.yml` and the Board's audit and retro callers still read them.
