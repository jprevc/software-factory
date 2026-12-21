# Removing the retired hosted workflows

Agents can't push `.github/workflows/` (ADR 0014), so the Owner applies this by hand. The rollout finished: every route on every app repo is local and `docs/retirement.md` marks `update`, the pitch sweep and the Board's audit and learning **transferred**.

## Apply

**One approval.** Prepare one `agent/<n>` branch holding every change below plus #514's `board.yml` and `security-sweep.yml` callers, then run `host/factory-publish show`, `approve` and `publish` once (`host/README.md`). The dashboard's Now list shows a single entry, "Retirement: approve one workflow publication", while `update.yml` or `sweep.yml` is still in the tree (`dashboard/core/retirement.py`).

**After the merge.** The scheduler deletes the repo variables the inventory (`docs/retirement.md`) lists and nothing reads, on every repo in `run-targets`, but only when `factory-publish`'s audit holds a spent approval and the retired workflows are gone from the tree. A variable something still reads is kept. Secrets are never deleted by an agent: the entry lists the unused ones by name with one `gh secret delete` command per repo, for the Owner's own session. Then run `manage.py drill` and `manage.py outside_check` once and read their results (#438, #439).

## Steps


1. Copy `docs/agents/factory-router-retired.yml` over `.github/workflows/factory.yml`. It drops the `update` job.
2. Delete `.github/workflows/update.yml` and `.github/workflows/sweep.yml`.
3. In `scripts/check`, delete the two `== sweep:` blocks that read `.github/workflows/sweep.yml`.
4. In `docs/retirement.md`, delete the rows for `factory.yml#update`, `update.yml#update` and the `sweep.yml` rows. `scripts/test-retirement` fails until you do.
5. `docs/setup.md` (daily sweep section) and `docs/how-it-works.md` still describe `sweep.yml`: reword them to the scheduler's Sweep Task.

`scripts/check` verifies the copy: it parses, has the `update` job gone and keeps every other job of the live router.

## Deferred: still has a consumer

- `security-sweep.yml` and the `sweep.yml`-shared `.github/actions/app-repos`: the security sweep has a local run behind its own opt-in (`docs/security-sweep-local.md`), not yet cut over.
- `board.yml` incident `triage` and `implement`, with `board-checkout`, `board-publish` and `audit-check`: no local replacement.
- `self.yml`: software-factory's own triage, steward, implement and update are still hosted.
- `FACTORY_LOCAL_ROUTES`, `FACTORY_MODEL` and the app secrets: the deferred items above still read them.
