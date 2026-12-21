# Removing the retired hosted workflows

Agents can't push `.github/workflows/` (ADR 0014), so each change below reaches `main` through one Owner approval on the dashboard and the Owner's merge. The rollout finished: every route on every app repo is local, and `docs/retirement.md` marks `update` and the pitch sweep **retired** and the Board's audit and learning **transferred**.

## Apply

**One approval, one click.** The session prepares one `agent/<n>` branch holding every change below plus #514's `board.yml` and `security-sweep.yml` callers and the gates of the second patch, in a checkout on the host at `~/.local/state/factory-relay/publish/software-factory` (or wherever `FACTORY_PUBLISH_WORKDIR` points) (the target is that checkout's branch, or `FACTORY_PUBLISH_TARGET`). The dashboard's Now list shows a single entry, "Retirement: approve one workflow publication", while `update.yml` or `sweep.yml` is still in the tree (`dashboard/core/retirement.py`). It links to `/retirement/approve` (`dashboard/core/publication.py`), which runs `factory-publish`'s own `describe` and shows the repository, target, base, head, the workflow files, the digest and the full patch. The Owner reads it and clicks **Approve and publish**: the POST carries the digest and head the page showed, is refused with nothing signed or pushed if the change moved, and otherwise signs and publishes exactly as `factory-publish approve` and `publish` do. The branch is pushed unforced; the session opens and stewards the PR, which still needs review, CI and the Owner's merge. `host/factory-publish approve` on the command line stays available.

**Boundary (Owner decision, 2026-12-21, #441).** The dashboard process holds use of the publish key and `FACTORY_PUBLISH_TOKEN`, but only on an explicit Owner POST (Owner gate and canonical-host Origin check) after the page showed the exact diff and digest. Neither ever reaches a page, a log or an error message. The page publishes only to the factory repo (`FACTORY_REPO`), so that repo is its only target.

**After the merge.** The scheduler deletes the repo variables the inventory (`docs/retirement.md`) lists and nothing reads, on every repo in `run-targets`, but only when `factory-publish`'s audit holds a spent approval and the retired workflows are gone from the tree. A variable something still reads is kept. Secrets are never deleted by an agent token and the Owner runs no command: the interactive session deletes the unused ones (`retirement.plan().secrets`) after the Owner confirms. Then the session runs `manage.py drill` and `manage.py outside_check` once and reads their results (#438, #439).

## What the first publication changed (#440, #511)

- `.github/workflows/factory.yml`: the `update` job is gone; the local executor updates branches. The proposed copy `docs/agents/factory-router-retired.yml` is deleted.
- `.github/workflows/update.yml` and `.github/workflows/sweep.yml`: deleted.
- `board.yml` and `security-sweep.yml`: #514's project-history steps and read permissions, plus patch A's gates below.
- `scripts/check`: the `sweep.yml` blocks and the router-copy block are gone; the router block checks that `update` is absent.
- `host/factory-drill`: drills `triage`, `implement` and `steward` only.
- `docs/retirement.md`, `docs/setup.md`, `docs/how-it-works.md`: reworded to the local executor and the scheduler's Sweep Task.

## Second patch: the private roles (#517)

The first patch above retires `update.yml` and `sweep.yml`. The Board's incident `route`, `triage` and `implement` jobs and `security-sweep.yml` have local workers now (#515, #516), but neither flag the rollout owns (`board`, `sweep`) says anything about them: `board` proves audit and retro, `sweep` proves the pitch sweep. Each of the two private roles is judged on its own (`manage.py roles`, `dashboard/core/roles.py`), and the order, canary and evidence checks are in [../private-roles-cutover.md](../private-roles-cutover.md). Patch A rode the first publication; patch B waits until the role it touches shows **local** there.

**Patch A: the gates (published with #440).** Inert until the Board's `FACTORY_LOCAL_ROUTES` lists `incident` or `security`; rolled back by deleting the token from the variable. For the record:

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
