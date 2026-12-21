# Removing the retired hosted workflows

Agents can't push `.github/workflows/` (ADR 0014), so the Owner applies this by hand. The rollout finished: every route on every app repo is local and `docs/retirement.md` marks `update`, the pitch sweep and the Board's audit and learning **transferred**.

## Apply

**One approval, one click.** The session prepares one `agent/<n>` branch holding every change below plus #514's `board.yml` and `security-sweep.yml` callers in a checkout on the host at `~/.local/state/factory-relay/publish/software-factory` (or wherever `FACTORY_PUBLISH_WORKDIR` points) (the target is that checkout's branch, or `FACTORY_PUBLISH_TARGET`). The dashboard's Now list shows a single entry, "Retirement: approve one workflow publication", while `update.yml` or `sweep.yml` is still in the tree (`dashboard/core/retirement.py`). It links to `/retirement/approve` (`dashboard/core/publication.py`), which runs `factory-publish`'s own `describe` and shows the repository, target, base, head, the workflow files, the digest and the full patch. The Owner reads it and clicks **Approve and publish**: the POST carries the digest and head the page showed, is refused with nothing signed or pushed if the change moved, and otherwise signs and publishes exactly as `factory-publish approve` and `publish` do. The branch is pushed unforced; the session opens and stewards the PR, which still needs review, CI and the Owner's merge. `host/factory-publish approve` on the command line stays available.

**Boundary (Owner decision, 2026-12-21, #441).** The dashboard process holds use of the publish key and `FACTORY_PUBLISH_TOKEN`, but only on an explicit Owner POST (Owner gate and canonical-host Origin check) after the page showed the exact diff and digest. Neither ever reaches a page, a log or an error message. The page publishes only to the factory repo (`FACTORY_REPO`), so that repo is its only target.

**After the merge.** The scheduler deletes the repo variables the inventory (`docs/retirement.md`) lists and nothing reads, on every repo in `run-targets`, but only when `factory-publish`'s audit holds a spent approval and the retired workflows are gone from the tree. A variable something still reads is kept. Secrets are never deleted by an agent token and the Owner runs no command: the interactive session deletes the unused ones (`retirement.plan().secrets`) after the Owner confirms. Then the session runs `manage.py drill` and `manage.py outside_check` once and reads their results (#438, #439).

## Steps

1. Copy `docs/agents/factory-router-retired.yml` over `.github/workflows/factory.yml`. It drops the `update` job.
2. Delete `.github/workflows/update.yml` and `.github/workflows/sweep.yml`.
3. In `scripts/check`, delete the two `== sweep:` blocks that read `.github/workflows/sweep.yml`.
4. In `docs/retirement.md`, delete the rows for `factory.yml#update`, `update.yml#update` and the `sweep.yml` rows. `scripts/test-retirement` fails until you do.
5. `docs/setup.md` (daily sweep section) and `docs/how-it-works.md` still describe `sweep.yml`: reword them to the scheduler's Sweep Task.

`scripts/check` verifies the copy: it parses, has the `update` job gone and keeps every other job of the live router.

## Deferred: still has a consumer

- `security-sweep.yml` and the `sweep.yml`-shared `.github/actions/app-repos`: the security sweep has no local run.
- `board.yml` incident `triage` and `implement`, with `board-checkout`, `board-publish` and `audit-check`: no local replacement.
- `self.yml`: software-factory's own triage, steward, implement and update are still hosted.
- `FACTORY_LOCAL_ROUTES`, `FACTORY_MODEL` and the app secrets: the deferred items above still read them.
