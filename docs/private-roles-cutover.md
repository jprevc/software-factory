# Moving the private roles to the local worker

The cutover of incident triage and implementation (#515, role `incident`) and the security Sweep (#516, role `security`), finishing #321 (#517). Names and counts only: record sanitized evidence, never an incident, finding, log line or token value. The implementing agent makes no live change; every step below is the Owner's or the scheduler's.

## Why the rollout's flags are not enough

`FACTORY_LOCAL_ROUTES` items `board` and `sweep` prove **audit and retro** and the **pitch Sweep**. Incidents and the security Sweep have their own opt-ins, so they are separate roles with their own verdict (`dashboard/core/roles.py`; read it with `manage.py roles`, or on the dashboard's Now list):

| State | Meaning | What to do |
|---|---|---|
| `hosted` | Local opt-in off, hosted job not gated. | Nothing; not started. |
| `overlap` | Opt-in on, hosted job not gated: both could run. | Gate the hosted job, or switch the opt-in off. |
| `orphaned` | Hosted job gated, local opt-in off: nobody runs it. | Switch the opt-in on, or remove the gate token now. |
| `canary` | Both switches set; fewer than N clean local runs (`rollout_clean_runs`). | Wait; watch the checks below. |
| `blocked` | The last local run failed, got stuck or lacked project history, or a hosted job ran inside the last N runs' window. | Roll back, fix, restart the canary. |
| `unverified` | N clean runs, but the hosted runs could not be read (an outage). | Fix `gh` access on the host; the role does not count as local meanwhile. |
| `local` | Proven. | Patch B may retire its workflow. |

A workflow can be retired only when **every** role it carries is `local` (`board.yml`: `incident`, `audit`, `retro`; `security-sweep.yml`: `security`). One role going wrong never holds back another workflow (`manage.py roles` prints `retirable:` and `held:`). Audit, retro and pitch are `local` only as their rollout item is proven on every repo.

## The two switches, per role

| Role | Local opt-in (the host) | Hosted gate (the Board's `FACTORY_LOCAL_ROUTES`) |
|---|---|---|
| `incident` | the Board's `owner/name` in `~/.config/factory-relay/board-incidents` | token `incident`, read by `board.yml#route` after patch A |
| `security` | `FACTORY_SECURITY_SWEEP` on the dashboard **and** the Board's name in `~/.config/factory-relay/security-sweep` | token `security`, read by `security-sweep.yml#list` after patch A |

The gate tokens do not touch the existing `board` token, which still gates the Board's audit and retro.

## Canary procedure (one role at a time, `incident` first)

1. **Before anything.** `manage.py roles` shows the role `hosted`; `manage.py drill` and `manage.py outside_check` pass (a failing outside check pauses the rollout and the retirement). The Owner applies patch A from `docs/agents/retired-workflows.md` through `host/factory-publish` (agents can't push workflows, ADR 0014). It changes nothing yet.
   **Two accounts.** The Board must be authorized in `board-targets` (not `run-targets`), in the Owner's account and in `factory-exec`'s: see `host/README.md`, "The private Board's accounts". Check with `sudo -nu factory-exec /usr/local/libexec/factory-exec-run optins` (the wrapper's sudoers line is installed by `factory-bootstrap`); the dashboard and `manage.py roles` ask the same way, and show `unknown` when that read fails, never `hosted`.
2. **Drain.** Wait until no hosted job of the role is queued or running (`gh run list -R <board> --status in_progress`, or the Board's Actions tab). Incident: no open `incident` carries `agent-working`. Security: no `security-sweep` run in progress. Nothing is cancelled: a run already started finishes where it is.
3. **Order, so nothing is lost and nothing runs twice.**
   - `incident`: stop `factory-execute-poll@incidents.timer`, configure the opt-in (`board-targets` in both accounts, and the `board-incidents` line), run `factory-execute baseline incidents` as `factory-exec` (it marks the open incidents answered, so the first poll replays none of them), then restart the timer, then add `incident` to the Board's variable. In between (`overlap`) the executor's guards hold: the `agent-working` label is the lease, a hosted job on the incident makes the local run wait, and a marker per trigger stops a second start. A trigger that arrives while only the gate is set (`orphaned`) would be lost, which is why the opt-in goes first.
   - `security`: add `security` to the variable first, then the opt-in. The sweep has no lease, so `overlap` could sweep a repo twice; the other order loses at most one day's repo, and `manage.py scheduler security-sweep REPO` replays it.
4. **Canary.** The state reads `canary`. Run one incident or sweep by hand if none is due (`manage.py scheduler security-sweep REPO`, or label a test incident). Each local run writes a record the dashboard reads; N clean ones with history take the role to `local`.
5. **Evidence checks** (the verdict does all of them; do them by eye once on the first canary):
   - *The role really ran locally*: `route` `incident` or `security` records in the executor's outcome file, `outcome` `done`, and the Board's incident or finding carries the executor's claim comment, not a hosted run's.
   - *Filtered history (#511, #502)*: each record has `history` true: every repo the run read got `history/` files holding only the Owner's and the factory's text, no comments, no Board text. A false or missing flag blocks the role.
   - *Private outputs*: incident triage and implement comments and labels land on the Board issue; PRs open on the app repo with `Closes <board>#<n>` and never quote the incident. A security finding is a Board issue labelled `security`, `app:<repo>`, `severity:<level>`, never `incident`, with nothing on the swept repo, a public log or a Pitch.
   - *No duplicate hosted run*: no job of the role was started on the Board after the gate went on (the verdict counts non-skipped `triage` and `implement` jobs, or `security-sweep` jobs, since the oldest of the last N local runs). A twin makes the role `blocked`.
6. **Hold.** Leave it `local` for a day (a full security rotation turn for the repo it picked) before patch B.

## Partial migration, outage and rollback

- **One role local, the other hosted.** Fine: each is judged apart; its workflow stays until all its roles are `local`. Roles of one workflow can be at different states (`incident` local while `audit` waits).
- **An outage of the local worker** (host down, executor stopped) while gated: `orphaned`-like symptoms with the opt-in on show as `canary` or `blocked` once records stop, and work waits: incidents keep their `incident` label and trigger (nothing is marked), the scheduler's security Task is not made up for a missed day. The worker's own recovery (a dead run's `agent-working` is released and the Owner is told) applies on restart. If the outage will last, **roll back**.
- **Rollback**: remove the role's token from the Board's variable first (the hosted job is back at once), then switch the local opt-in off (`board-incidents` line removed or `systemctl --user disable --now factory-execute-poll@incidents.timer`; unset `FACTORY_SECURITY_SWEEP`). Drain: a local run in flight finishes; a claimed incident keeps its label until its run ends. Work already done (a finding, a pushed branch, a comment) stays; the same trigger is not repeated because the markers and the Board's title check hold. The clean-run count starts again at the next canary. Before a later `incident` cutover run `factory-execute baseline incidents` again, since the hosted jobs handled whatever came in meanwhile.
- **Recovery after a crash** is the executor's: a run whose process died leaves `agent-working` and a `running` marker; the next poll releases the claim and tells the Owner to comment to run it again. The Board's own duplicate guards (title match for findings, one marker per trigger for incidents) make a rerun safe.
- **Unrelated jobs are never touched**: the gates read only their own token, the variable is edited by adding or removing one token, and patch B removes only jobs of retired roles.

## What closes #517

#517 stays open for the Owner's steps: approve and apply patch A; run the canary of each role; confirm `local` (and the evidence) on the live host; apply patch B and confirm the hosted jobs are gone and no run of them appears. Record each confirmation in a comment on #517 as a role name, a state and a count, nothing else.
