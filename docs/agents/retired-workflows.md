# Removing the retired hosted workflows

Agents can't push `.github/workflows/` (ADR 0014), so the Owner applies this by hand. The rollout finished: every route on every app repo is local and `docs/retirement.md` marks `update`, the pitch sweep and the Board's audit and learning **transferred**.

## Apply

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
