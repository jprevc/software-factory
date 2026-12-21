# What still runs hosted, and what replaces it locally

The inventory behind Stage 8 (#321): for each hosted piece, its local replacement, its status and what still depends on it. Names only, never values, hosts or credentials. `scripts/test-retirement` (run by `scripts/check`) fails when a job, schedule, variable or secret in the workflows or the composite actions has no backticked entry here, so adding one means adding a row.

Status is one of **transferred** (the local replacement does the work; the hosted job only runs for a repo whose route is not yet local), **to transfer** (no local replacement is wired yet) or **keep** (stays hosted by design).

A route's jobs cannot move one by one: `FACTORY_LOCAL_ROUTES` switches a whole route per repo (ADR 0028), so the jobs of a route are one group. Rows in a group share a status. A group marked `<!-- rollout: item -->` gets its status from the rollout's state (`rollout.sync_inventory`, run by `manage.py rollout_inventory --write`), so a group reads **transferred** only once the rollout proved it on every repo; the sweeps and the Board are items of the same rollout (#437).

## Jobs, grouped by trigger

### Route `triage`: an issue labelled `needs-triage`, or a comment on an issue

<!-- rollout: triage -->

Local replacement: `host/factory-execute` (`triage` route), woken by `factory-execute-poll@` and `factory-execute-wake@`. Status: **transferred**, per repo through `FACTORY_LOCAL_ROUTES`. Depends on it: any app repo that has not listed `triage` and the Board's own triage.

| Hosted job | Role |
|---|---|
| `factory.yml#triage` | Skips when the route is local; calls `triage.yml`. |
| `triage.yml#route` | Decides whether a comment or label is for triage. |
| `triage.yml#triage` | Runs the triage agent. |
| `triage.yml#explain` | Comments when the run produced no result. |

### Route `implement`: an issue labelled `ready-for-agent`, or its blockers closing

<!-- rollout: implement -->

Local replacement: `host/factory-execute` (`implement` route). Status: **transferred**, per repo through `FACTORY_LOCAL_ROUTES`. Depends on it: app repos that have not listed `implement`.

| Hosted job | Role |
|---|---|
| `factory.yml#implement` | Calls `implement.yml` for a ready issue. |
| `factory.yml#implement-after-triage` | Same, straight after a hosted triage. |
| `factory.yml#unblocked` | Starts issues whose blockers closed. |
| `factory.yml#pending-owner` | Reminds the Owner when a merged agent PR leaves ready work blocked. Preserve the reminder on retirement. |
| `implement.yml#route` | Picks the issue and checks its labels. |
| `implement.yml#implement` | Runs the implementation agent and opens the PR. |
| `implement.yml#explain` | Comments when the run produced no result. |

### Route `steward`: reviews, CI results and pushes on an agent PR

<!-- rollout: steward -->

Local replacement: `host/factory-steward`, with `host/factory-review` for review. Status: **transferred**, per repo through `FACTORY_LOCAL_ROUTES`. Depends on it: app repos that have not listed `steward`.

| Hosted job | Role |
|---|---|
| `factory.yml#steward` | Skips when the route is local; calls `steward.yml`. |
| `steward.yml#gate` | Decides whether the event concerns an agent PR. |
| `steward.yml#steward` | Runs the steward agent. |
| `steward.yml#explain` | Comments when the run produced no result. |

### Branch updates: a push to the default branch

<!-- rollout: update -->

Local replacement: `host/factory-execute` (`update`), run by `factory-execute-wake@update` on a push to the default branch and by the poll timer in case a wake was missed. The local steward answers conflicts and CI. Status: **transferred**, per repo through `FACTORY_LOCAL_ROUTES`. Depends on it: every app repo's agent PRs that fall behind.

| Hosted job | Role |
|---|---|
| `factory.yml#update` | Calls `update.yml` on a push to the default branch. |
| `update.yml#update` | Updates agent PR branches that are only behind. |

### Sweeps: the nightly pitch pass

<!-- rollout: sweep -->

Local replacement: the scheduler's Sweep Task (`factory-scheduler.service`, `factory-execute sweep`), which reports each run as `sweep:<hour>`. Status: **transferred** for the pitch sweep. Depends on it: pitches on every App repo. The `sweep` rollout item proves only this role.

| Hosted job or schedule | Role |
|---|---|
| `sweep.yml cron 0 3 * * *` | Nightly trigger (also `workflow_dispatch`). |
| `sweep.yml#list` | Lists the App repos to visit. |
| `sweep.yml#sweep` | Sweeps one repo for pitches. |

### The private security Sweep

<!-- rollout: security -->

Local replacement: the scheduler's `security` Task and `factory-execute security-sweep` ([security-sweep-local.md](security-sweep-local.md), #516). Own opt-in, no rollout row: it is judged by `dashboard/core/roles.py` (`manage.py roles`), never by the `sweep` item, and reads **transferred** only when its switches, runs, history and hosted gate all check out ([private-roles-cutover.md](private-roles-cutover.md)). Status: **to transfer**. Depends on it: the private Board.

| Hosted job | Role |
|---|---|
| `security-sweep.yml#list` | Lists the App repos for the security Sweep. |
| `security-sweep.yml#security-sweep` | Sweeps one repo for security findings. |

### The Board: audits and retrospectives

<!-- rollout: board -->

Local replacement: `host/factory-audit-check`, `host/factory-learn` and `host/factory-improve`. Status: **transferred** for audit and learning. Depends on it: the Board repo, `.github/actions/board-checkout`, `board-publish` and `audit-check`, and the weekly report. The `board` rollout item proves only these two roles.

| Hosted job | Role |
|---|---|
| `board.yml#audit` | Audits a weekly report. |
| `board.yml#retro` | Writes a retrospective. |

### The Board: incidents

<!-- rollout: incident -->

Local replacement: `factory-execute poll incidents` (`host/README.md`, #515). Own opt-in (`board-incidents`), no rollout row: judged by `dashboard/core/roles.py` like the security Sweep, with the hosted gate `incident` in the Board's `FACTORY_LOCAL_ROUTES` ([private-roles-cutover.md](private-roles-cutover.md)). Status: **to transfer**. Depends on it: incident triage and implementation on the private Board.

| Hosted job | Role |
|---|---|
| `board.yml#route` | Routes a Board issue to a mode (local: `incident`'s trigger rules). |
| `board.yml#triage` | Reproduces an incident and commits a red test. |
| `board.yml#implement` | Fixes it; the workflow pushes and opens the PRs. |

### Entry points in repos

| Hosted job | What it is | Status |
|---|---|---|
| `self.yml#factory` | This repo's own caller of `factory.yml`; follows the route groups above. | follows its routes |
| `factory.yml` in each app repo | The caller every app repo carries (`skills/setup-software-factory/factory.yml`); it never changes and forwards events to the router. Retired per repo once all three routes are local. | to transfer |

### CI: kept

| Hosted job | Role | Status |
|---|---|---|
| `check.yml#check` | Runs `scripts/check` and `actionlint` on every push and PR. | **keep** |

| `outside-check.yml cron 30 5 * * *` | Daily trigger (also `workflow_dispatch`). | **keep** |
| `outside-check.yml#probe` | Probes bosgame from outside: only the signed Ping answers (ADR 0013). It has to run outside the host, so it can't be local. | **keep** |

Also kept, by design and not as workflows: deployment (`factory-autodeploy` from the Owner's merge), and signed notifications (`factory-ping`, `factory-failed@`).

## Variables

| Name | Used by | Replacement | Status |
|---|---|---|---|
| `FACTORY_LOCAL_ROUTES` | `factory.yml`, per repo; `board.yml` and `security-sweep.yml` on the Board (tokens `board`, `incident`, `security`) | It is the switch itself; written by the dashboard's rollout (ADR 0028). Goes away when no hosted route is left. | **keep** until retirement |
| `FACTORY_MODEL` | `sweep.yml`, `security-sweep.yml`, `.github/actions/run-agent` | The dashboard's Config tab and the executor's own model setting. | to transfer with the sweeps |

## Secrets and credentials

| Name | Used by | Replacement | Status |
|---|---|---|---|
| `FACTORY_PING_URL` | `outside-check.yml` | None: the probe's whole point is the view from outside. | **keep** |
| `CLAUDE_CODE_OAUTH_TOKEN` | every agent job | The executor's own login on the host. | to transfer with its jobs |
| `FACTORY_APP_ID` | agent jobs, `update.yml`, sweeps, Board | `host/factory-mint` mints tokens on the host. | to transfer with its jobs |
| `FACTORY_APP_KEY` | same as `FACTORY_APP_ID` | The key stays with the Owner's `factory-mint` (ADR 0014). | to transfer with its jobs |
| `FACTORY_APP_TOKEN` | `board.yml` fallback when the App is not set | A fine-grained personal token; no local use. | to transfer; drop it first |

## What blocks retirement

A hosted job can be removed when every repo that calls it has the route local (or no longer calls it) and the row's status is **transferred**. The private roles (incidents, the security Sweep) are not rollout items: their status comes from `manage.py roles` (switches, clean local runs with history, no hosted twin), and `manage.py rollout_inventory --write` writes it into the groups marked `<!-- rollout: incident -->` and `<!-- rollout: security -->`. Only `self.yml`'s own jobs have no local replacement left.
