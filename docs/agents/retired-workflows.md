# Removing the retired hosted workflows

Agents can't push `.github/workflows/` (ADR 0014), so each change below reaches `main` through one Owner approval on the dashboard and the Owner's merge. The rollout finished: every route on every app repo is local, and `docs/retirement.md` marks `update` and the pitch sweep **retired** and the Board's audit and learning **transferred**.

## Apply

**One approval, one click.** The session prepares one `agent/<n>` branch holding every change below, in a checkout on the host at `~/.local/state/factory-relay/publish/software-factory` (or wherever `FACTORY_PUBLISH_WORKDIR` points) (the target is that checkout's branch, or `FACTORY_PUBLISH_TARGET`). The dashboard's Now list shows a single entry, "Retirement: approve one workflow publication", while `update.yml` or `sweep.yml` is still in the tree (`dashboard/core/retirement.py`). It links to `/retirement/approve` (`dashboard/core/publication.py`), which runs `factory-publish`'s own `describe` and shows the repository, target, base, head, the workflow files, the digest and the full patch. The Owner reads it and clicks **Approve and publish**: the POST carries the digest and head the page showed, is refused with nothing signed or pushed if the change moved, and otherwise signs and publishes exactly as `factory-publish approve` and `publish` do. The branch is pushed unforced; the session opens and stewards the PR, which still needs review, CI and the Owner's merge. `host/factory-publish approve` on the command line stays available.

**Boundary (Owner decision, 2026-12-21, #441).** The dashboard process holds use of the publish key and `FACTORY_PUBLISH_TOKEN`, but only on an explicit Owner POST (Owner gate and canonical-host Origin check) after the page showed the exact diff and digest. Neither ever reaches a page, a log or an error message. The page publishes only to the factory repo (`FACTORY_REPO`), so that repo is its only target.

**After the merge.** The scheduler deletes the repo variables the inventory (`docs/retirement.md`) lists and nothing reads, on every repo in `run-targets`, but only when `factory-publish`'s audit holds a spent approval and the retired workflows are gone from the tree. A variable something still reads is kept. Secrets are never deleted by an agent token and the Owner runs no command: the interactive session deletes the unused ones (`retirement.plan().secrets`) after the Owner confirms. Then the session runs `manage.py drill` and `manage.py outside_check` once and reads their results (#438, #439).

## What the first publication changed (#440, #511)

- `.github/workflows/factory.yml`: the `update` job is gone; the local executor updates branches. The proposed copy `docs/agents/factory-router-retired.yml` is deleted.
- `.github/workflows/update.yml` and `.github/workflows/sweep.yml`: deleted.
- `board.yml` and `security-sweep.yml`: #514's project-history steps and read permissions, plus the initial gates.
- `scripts/check`: the `sweep.yml` blocks and the router-copy block are gone; the router block checks that `update` is absent.
- `host/factory-drill`: drills `triage`, `implement` and `steward` only.
- `docs/retirement.md`, `docs/setup.md`, `docs/how-it-works.md`: reworded to the local executor and the scheduler's Sweep Task.

## Remove the Security Sweep

Remove the private Board caller's schedule, manual trigger and Security Sweep job before deleting the reusable workflow. Preserve the Board issue and comment triggers. Existing findings stay private. See [ADR 0029](../adr/0029-retire-security-sweep.md).

## Second retirement patch for the Board

When `manage.py roles` lists `board.yml` as retirable, verify the incident, audit and retro evidence in [the cutover guide](../private-roles-cutover.md). Remove the Board caller before deleting the reusable Board workflow. Only remove routing tokens once no caller reads them.
