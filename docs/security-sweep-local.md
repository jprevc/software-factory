# The local security Sweep

The tested local port of `.github/workflows/security-sweep.yml` (#516, part of #321). **It is off.** Merging it starts nothing, and the hosted workflow keeps running until the coordinated migration ticket cuts over.

## What it does

The scheduler (`dashboard/core/security_sweeps.py`) queues one `security` Task a day, in the routine lane. The repo is the hosted rotation's: the eligible repos sorted, indexed by the UTC day number. `factory-execute security-sweep REPO TASK` runs it:

1. It mints a read-only token for the swept repo and one for the Board's Issues, and lists every Security finding already on the Board for that repo, open or closed. A Board it can't read fails the run before the agent starts.
2. It runs `factory-security-sweep` in the container with no token. The agent gets the Board's earlier findings in `security/` and the repo's filtered public history in `history/`, and writes `findings/<n>.md`.
3. It mints the Board's write token only now, and files each well-formed finding on the Board: `security`, `app:<repo>`, `severity:<level>`, never `incident`. A title the Board already holds is skipped, so a retry files only what is missing.
4. It tells the scheduler `complete` with a count, or `fail` with an exception type. A finding never reaches the scheduler, a public repo, a log or a Pitch.

| Hosted | Local |
|---|---|
| App repos from the app installation, minus `skip` in `config/sweep.json` and the Board | `repos` in the setting, minus its `skip`, `config/sweep.json`'s `skip` and the Board |
| Daily, one repo by `day % n`; `workflow_dispatch` takes a `repo` | the same pick at the first tick of the UTC day; `manage.py scheduler security-sweep [REPO]` |
| A failed run is rerun by hand | a failed Sweep retries after 30 minutes, three tries a day, then the next due repo goes |
| `concurrency: security-sweep-<repo>` | one security Sweep at a time; a live one holds the next |

A day the scheduler was down is not made up, as in the hosted rotation; the repo comes round again on its next turn. `scheduler pause` and `pause-discovery` hold it.

## The switch

Two settings, both needed, and neither read by anything else:

- The dashboard's `FACTORY_SECURITY_SWEEP` (in `host.env`): `{"board": "owner/board", "repos": ["owner/app"], "skip": []}`.
- The executor host's `~/.config/factory-relay/security-sweep` (or `FACTORY_EXECUTE_SECURITY_SWEEP`): one line, the Board's `owner/name`. Without it a security Sweep Task ends as failed at once.

`FACTORY_DISCOVERY`, `FACTORY_LOCAL_ROUTES` (`sweep`, `board`) and the rollout neither start nor stop it, and it neither reads nor routes the pitch Sweep's Tasks. The Board and every swept repo must be in `run-targets`.

## Rollback

Unset `FACTORY_SECURITY_SWEEP` and restart `factory-scheduler`: nothing new is queued. `manage.py scheduler cancel <id>` ends a waiting Task, and removing the executor's opt-in file ends any that is left. Findings already filed stay on the Board. Remove `security` from the Board's `FACTORY_LOCAL_ROUTES` as well once the gate patch is applied; the hosted sweep is the rollback target.

## Cutover

The canary, the hosted gate (`security` in the Board's `FACTORY_LOCAL_ROUTES`), the evidence checks and the workflow patches are in [private-roles-cutover.md](private-roles-cutover.md). `manage.py roles` reports this role as `security`, apart from the pitch Sweep's `sweep` item; each finished run is recorded for it in the executor's outcome file (`route` `security`, ids and counts only).
