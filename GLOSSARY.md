# Software factory

A Claude Code plugin and a set of GitHub workflows that run Matt Pocock's skills unattended, so that the owner only plans and reviews PRs.

## Repos and identities

**App repo**:
A repo the factory works on. It holds a **Caller** and runs the factory's workflows from this repo's `main` or from a **Release**.
_Avoid_: client repo, target repo

**Local executor**:
`host/factory-execute` and the scheduler on the factory host. It runs every route (triage, implement, the steward, branch updates, the pitch sweep, the Board's audit and retro) for each repo listed in `run-targets`, in isolated containers. It replaced the hosted Router for every route on every App repo (ADR 0028; [`docs/retirement.md`](docs/retirement.md)).
_Avoid_: runner, worker (a worker is one Task's process)

**Router** (retired, kept for restore):
`.github/workflows/factory.yml` in this repo. It receives every forwarded event and decides which job runs.
_Avoid_: dispatcher (that is `bin/factory-dispatch`, the local runner)

**Caller** (retired, kept for restore):
An App repo's `.github/workflows/factory.yml`, a copy of `skills/setup-software-factory/factory.yml` that forwards events to the Router with the most permissions any job needs. This repo's Caller is `self.yml`.
_Avoid_: wrapper, trigger workflow

**Board**:
The private repo `jprevc/factory-board`, where Incidents, Retros and Reports live.
_Avoid_: tracker, private repo

**Owner**:
The person who owns the App repos, plans, reviews and merges. Only the Owner's issues, comments and reviews start runs, and the Factory app's count as the Owner's.
_Avoid_: user, maintainer

**Adopter**:
Someone other than this repo's Owner who runs the factory on their own App repos. They are the Owner of those repos.
_Avoid_: user, customer

**Release**:
A `vX.Y.Z` tag of this repo whose workflows, actions and skills all name that same tag. The **major tag** `vN` points at the latest Release a Caller written for `vN` still works with: same inputs, secrets, permissions and labels.
_Avoid_: version (that is ambiguous with the plugin's version), deploy

**Factory app**:
The GitHub App `<owner>-factory`. The host and the workflows mint 1-hour tokens from it, and its pushes start CI.
_Avoid_: bot, PAT

**Dashboard app**:
The dashboard's own GitHub App. It can only write repository variables, and its key never leaves bosgame.
_Avoid_: second Factory app

**Claude app**:
The Claude GitHub App that `claude-code-action` uses when no token is passed. It may not change workflow files.

## Loop 1: issue to PR

**Brief**:
The agent brief a ready Verdict carries: current and desired behaviour, interfaces, acceptance criteria, out of scope.
_Avoid_: spec, plan

**Verdict**:
Triage's outcome on an issue: `ready`, `large`, `needs-info`, `grill` or `close`.
_Avoid_: result (that is the `FACTORY_RESULT` line a run prints)

**Claim**:
The first thing a run does on its issue or PR: a label or 👀 reaction, and a hidden marker that says which agent last spoke.

**Agent PR**:
A PR from an `agent/*` branch, opened by implement in loop 1 or loop 2.
_Avoid_: bot PR, factory PR

**Other PR**:
A PR in a collected repo from any branch but `agent/*`, such as one the Owner or an interactive session opened. The dashboard shows it as a Card of its own so it waits for review where the Owner looks; it has no origin, the Steward keeps it only when the Owner opened it, and the metrics leave it out.
_Avoid_: human PR, manual PR

**Steward**:
The agent that keeps a PR until it is merged or closed: an Agent PR, or the Owner's own PR from a branch of the repo. It answers the Owner, fixes red CI and resolves conflicts.
_Avoid_: babysitter, reviewer

**Round**:
One steward run on a PR. It handles everything open on the PR, not only its trigger.

**Parking**:
The `later` label: an issue stays open but every factory loop ignores it until `needs-triage` or `ready-for-agent` is added.
_Avoid_: backlog, snooze

## Loop 2: production to fix

**Incident**:
A Board issue the Relay files for an unresolved production error or an unplanned container restart.
_Avoid_: bug, alert

**Relay**:
`host/factory-relay` on bosgame: it files Incidents and Retros and is the only thing that reads production data.

## Loop 3: feedback to rules

**`factory:` note**:
An Owner comment on a PR that starts with `factory:` and says how work should be done from now on. The Steward leaves it alone.
_Avoid_: process comment, meta comment

**Retro**:
A Board issue quoting a closed PR's `factory:` notes, which `factory-retro` turns into Rules.

**Rule**:
What a `factory:` note becomes: a **check** (a linter or CI setting), a **standard** (an entry in `CODING_STANDARDS.md`) or a **factory** change (a skill or workflow here).

**Convention**:
A Rule that binds every App repo it fits. Its template lives in `conventions/`; each repo keeps its own copy.
_Avoid_: global rule, policy

## Loop 4: report and audit

**Report**:
The weekly Board issue of numbers about factory runs and the Owner's sessions.
_Avoid_: digest, metrics

**Audit**:
The run that reads a Report and changes at most two lines in this repo where a number has a cause there.

## Loop 5: code to pitches

**Investigation**:
The private record of one Sweep looking at one area of an App repo: the evidence it saw (only the Owner's and trusted words), the revision, and the outcome (proposed, probe, asked, dismissed or nothing useful). The same evidence is not investigated again at the same revision; changed evidence is, and a newer revision is revisited after the cooldown. The Owner can name an area to go first, but never past an exclusion.

**Initiative policy**:
How the dashboard routes what a Sweep found: implement it as a reviewed PR when the evidence is clear and the change reversible, investigate when the evidence is thin, ask the Owner (in the inbox) for an open product choice, a conflicting commitment or a one-way door, or dismiss it, always with a recorded reason. Complexity alone never asks. Work in another repo is a separate Task there with its own permissions, tests and PR. Discovered work draws on one shared budget, never starts more discovery, links at most two deep, and stops entirely while the Owner has paused discovery (existing Tasks and PRs carry on). Code: `dashboard/core/initiative.py`.

**Sweep**:
One Run that reads an App repo the way its maintainer would, ranks what it would change (bugs, docs, features, standards, refactors, names, dead code, slop) and files the best as Pitches, at most as many as the repo has free slots under its cap. Filing nothing is a good result. A **security Sweep** is a separate Run on the Board that looks only for Security findings.
_Avoid_: audit (that is loop 4), scan, review

**Pitch**:
An issue a Sweep files that argues for one verified change. The Owner approves it with `needs-triage` (loop 1 triages it) or `ready-for-agent` (built as pitched), parks it with `later`, or declines it by closing it as not planned; later Sweeps don't pitch a declined change again. Only undecided Pitches count toward the cap.
_Avoid_: suggestion, proposal, finding

**Security finding**:
A Board issue a security Sweep files for a weakness that could help someone other than the Owner attack an app, its data or its users. It is never a Pitch and never an Incident until the Owner makes it one.
_Avoid_: vulnerability Pitch, security Incident

## The dashboard

**Work item**:
Anything the dashboard shows the factory working on: an App repo issue, a Pitch, an Agent PR, an Other PR, an Incident, a Security finding, a Retro or a Report. An Agent PR comes from one of the others, its origin; an Other PR has none. Each kind has its own badge, so the kinds are never confused. A Pitch's badge also shows its kind label (`bug`, `naming`, …), and a Security finding's badge shows its severity.
_Avoid_: ticket, item, link

**Run**:
One execution of a factory skill (triage, implement, steward, audit or retro) on one Work item, with its duration, turns, cost estimate and result. A Sweep or a security Sweep is a Run on a whole App repo instead: it has no Work item, it is credited to the swept repo, and it never appears on the Kanban.
_Avoid_: job, session

**Deploy**:
One attempt by autodeploy to roll an app's merged change out on bosgame: deployed, failed, or held back by red CI.
_Avoid_: release (that is a factory tag), rollout

**Event**:
One dated thing that happened to a Work item or an app (opened, Run, comment, merged, closed, Deploy), as the dashboard's activity lists it.
_Avoid_: log line, action

**Kanban**:
The view on Now of every origin Work item in flight, as Cards in Columns by pipeline stage.
_Avoid_: board (that is the Board), line map

**Card**:
One origin Work item on the Kanban (an App repo issue, Pitch, Incident, Security finding, Retro or Report), with its Agent PR shown inside it, or one Other PR on its own. A Card that needs the Owner looks different from the rest. An undecided Pitch and an open Security finding wait in Not started as Cards that need the Owner. An approved Pitch moves on like any issue and keeps its badge. A parked Pitch leaves the Kanban.
_Avoid_: ticket, train, tile

**Column**:
One step of the Kanban (Not started, Building, On the PR or Shipped) that groups one or more pipeline stages; a Card sits in exactly one.
_Avoid_: lane, station

**Model setting**:
The one model choice every Run started after a change uses: Opus, Sonnet, Haiku or the account default. The Owner changes it on the Config tab.
_Avoid_: model config, default model (that means the account default)

**Usage window**:
One of the Claude subscription's allowances that every Run and all of the Owner's own Claude use draw on: the five-hour window or the weekly one. Each resets at a fixed time.
_Avoid_: quota, rate limit, budget (that is a Run's cost cap)

**Usage reading**:
How much of each Usage window was used at one moment, with when each resets.
_Avoid_: usage stats, utilization

**Ping**:
A signal that a Work item, or one of its Runs, changed on GitHub. It only starts a collection for that Work item or Run; its content is never stored.
_Avoid_: webhook (that is one way a Ping arrives), notification

**Experiment**:
A randomized comparison the Owner runs between groups of profiles. A Task in Experiment mode is drawn into one group once, after its role, repository and anticipated difficulty are recorded, and waits for that group's profile without being redrawn. The original group, the profile that actually ran and any Owner override are all kept. It never declares a winner or routes by past results.
_Avoid_: A/B test, trial

**Evaluation**:
The dashboard's private comparison of whole-task outcomes by original group, profile that ran or mode. One assignment is counted once with its support, retries and corrections. Quality comes first, then Owner effort (intended, corrective, operational; waits excluded), review evidence, elapsed time and consumption. Only the original groups of one Experiment configuration support a causal reading; everything else is descriptive. It never ranks profiles or routes work.

**Task**:
One request the Owner made on an issue (the issue itself, or a later `factory:` comment), queued in the dashboard with the reason it waits: eligible, blocked by open dependencies, or parked. The scheduler claims one at a time and runs it in a disposable worker, unless the Owner has paused it. An agent reads only the Owner's words in it.
_Avoid_: job (that is a workflow's), ticket

**Delegated work**:
Supporting research or review an interactive session queues as a child Task of the Task it works on, always Automatic and within the parent's permissions and run budget. A running parent yields its execution slot while it waits on the child, so one slot is enough. The result is kept on the child and delivered once, to the requesting session or the session that continues it, whether the child finished, failed or was cancelled.
_Avoid_: sub-agent, background job

**Needs you**:
The list at the top of Now that gathers everything waiting on the Owner: the Cards that wait on them plus questions, green or failing PRs, failures, incidents, security concerns, proposals, experiment decisions and Tasks held for them. One group per issue or PR, urgent first; an item found two ways shows once, and the count is the number of groups. An item clears when what raised it stops being true. Routine progress, review requests, a recovery that finished and trouble with collection stay off it.
_Avoid_: inbox (there is no second list), notifications (that is the one outside channel, which carries only failures that need intervention, incidents left open and serious security concerns)
