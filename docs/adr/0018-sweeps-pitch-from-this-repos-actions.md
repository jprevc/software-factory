Partly superseded by [0028](0028-the-factory-moves-routes-by-itself.md) (addendum #437, #475): the daily pitch Sweep is the scheduler's Sweep Task (`factory-execute sweep`) and `sweep.yml` is removed. The cap, the Pitch format, the verification rule and "no security finding in public" stand. The security Sweep has its own local role ([`docs/security-sweep-local.md`](../security-sweep-local.md)).

# Sweeps pitch from this repo's Actions, and security findings go only to the Board

Loop 5 turns an App repo's code into **Pitches**, which are issues that each argue for one verified change. A daily `sweep.yml` in this repo runs one **Sweep** per App repo whose undecided Pitches are under the cap in `config/sweep.json`. The `factory-sweep` agent reads the repo as its maintainer would and ranks about ten candidates by harm. It verifies them from the top until the free slots are full and writes each Pitch to a file. The agent has no token. The workflow files the Pitches as the Factory app, which counts as the Owner ([0005](0005-only-the-owner-starts-runs.md)). The Owner approves a Pitch with `needs-triage` or `ready-for-agent`, parks it with `later`, or declines it by closing it as not planned. A separate weekly **security Sweep** runs in the Board's private Actions and files each verified weakness as a Board issue, a **Security finding**. A weakness never becomes a public Pitch.

Why:

- **Backpressure, not a timer.** A repo gets a Sweep only while its undecided Pitches are under the cap, which starts at 3. Without a cap, a timer would pile Pitches up faster than the Owner decides them. With one, a decided Pitch frees a slot that the next daily tick refills. Approved, parked and declined Pitches all count as decided.
- **In this repo, outside the Router.** A scheduled job can't run through the Callers without changing every one ([0002](0002-one-router-pass-through-callers.md)). The Router could dispatch Sweeps here, but only if the Factory app had Actions write, and its key is in every App repo ([0016](0016-dashboard-writes-variables-with-its-own-app.md)). `sweep.yml` instead finds the App repos from the Factory app's installs and needs no new permission. A Sweep's log is public, like any Run's.
- **No security finding in public.** The App repos and this repo's Actions logs are public. A Pitch, a log line or an artifact that describes a weakness would publish it before it is fixed. So the public Sweep drops a security finding without writing it anywhere. The security Sweep runs where the logs are private, and it files with the Factory app token the Relay already uses ([0003](0003-incidents-on-a-private-board.md)). It labels a finding `security`, never `incident`, because loop 2's triage would push a public red test before the fix exists. The Owner hands a finding to loop 2 only after accepting that trade.
- **Its own skill, not a wrapper.** [0001](0001-wrap-matt-pococks-skills.md) has the factory wrap Matt Pocock's skills. None of them does a maintainer's sweep across kinds. The closest, `improve-codebase-architecture`, covers one kind and is interactive. `factory-sweep` and `factory-security-sweep` are written here. They call `codebase-design`, `tdd` and the `security-review` lens for their parts.
- **The Sweep's verification is the spec.** A Pitch quotes the reproduction of a bug or cites permalinks at the swept commit. That is enough for `ready-for-agent` to build it as pitched, with no Brief. The finding may have gone stale by the time the Owner approves it, so implement checks it again at the current head and builds nothing if it no longer holds. `needs-triage` remains the default route.

Rejected:

- Starting a Sweep on the Owner's decision. The Callers forward no `closed` events, so this would need every Caller to change or a `wontfix` step on each decline.
- A Sweep that changes its focus each time. Whether it is needed waits until the Report shows Sweeps pitching the same kind over and over.
- A reviewer subagent that checks each Pitch for slop. It would double what every Pitch costs. The Report's declined counts per kind show whether the skill's own checklist is enough.

## Consequences

- `config/sweep.json` holds `cap`, `usage_threshold` and `skip`. Before a Sweep starts, a gate step takes a fresh Usage reading from one tool-less Haiku call. The Sweep skips its turn when either Usage window is at or above the threshold. If the reading fails, the Sweep runs anyway.
- The two Sweeps run one repo at a time. The security Sweep ignores the cap, so a repo at its cap is still checked for security.
- A Pitch is never pitched again once it is declined, and the Owner's reason in the closing comment teaches the next Sweep. Each Sweep reads open issues, every issue closed as not planned, and the last 30 days of merged PRs as files.
- Pitches carry code facts only, never data from samples, fixtures, logs or a database. Triage has the same limit.
- `factory-implement` gains one rule for issues labelled `pitch`: before it builds anything, it checks the finding again at the current head.
- Both Sweeps are Runs credited to the swept repo, with no Work item. Pitches and Security findings are Work item kinds that wait in Not started for the Owner. The Report counts Pitches filed, approved, parked and declined per kind, and Security findings per severity.
- For the dashboard to collect the public Sweep's Runs, `apps.json` on bosgame lists this repo. For the security Sweep to run, the Board's own workflow gains a weekly schedule.
