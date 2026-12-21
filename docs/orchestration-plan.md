# Multi-provider software factory

Owner-approved handoff for [Specification and independent review before handoff](https://github.com/jprevc/software-factory/issues/284). The [design map](https://github.com/jprevc/software-factory/issues/274) indexes the governing decisions. The [review record](orchestration-review.md) tracks critique and revisions. The next step is implementation ticket creation.

## Design for one Owner

Optimize for the Owner’s effort, quality and ability to recover work. Existing ADRs explain past risks. Retain a mechanism only if it serves the new system. External adopters, hosted agent compatibility and release engineering are outside scope. Reconcile superseded ADRs as each responsibility moves.

**Only the Owner merges PRs, including urgent production fixes.** Agents may initiate work, implement and review without prior case-by-case approval. The Owner retains product direction, privileged authorization and final acceptance. The decisions from eight rounds of discussion supersede earlier drafts, the optional advice opt-in and legacy Sweep caps.

## Ownership and configuration

| Authority | Responsibilities |
| --- | --- |
| Django | Task lifecycle, claims, scheduling, assignments, permissions, capacity, budgets, configuration, private evidence, audit, experiments and inbox |
| GitHub | Issues, dependencies, published decisions, commits, PRs, reviews, signed event notifications, authoritative CI on the merge revision and existing deployment workflows |
| Managed repositories | Standards, glossary, ADRs, tests, skills, monitoring definitions and optional short documents covering purpose, users, priorities and exclusions |

One modular Django application runs the dashboard and one supervised scheduler management command sharing SQLite. Use short atomic transactions and bounded telemetry writes. Revisit storage on measured contention. Start with one execution slot and two providers. Add infrastructure or abstractions only for demonstrated needs. No multi-user or generalized plugin platform.

Django owns global operational defaults with repository then task overrides, including execution settings, policies, schedules, priorities and notifications. Overrides require authority and cannot bypass hard restrictions. Audit changes and snapshot effective settings per execution. Flag stale or contradictory project guidance for review.

Retain the signed Ping receiver as the only public ingress. Use verified event identifiers as wakeups and periodic reads for reconciliation. Fetch authoritative state before acting. Repeated events, dashboard actions and polling converge on one claim for the same work. Only Owner instructions and authorized policies initiate work. Before delivering issues, comments, reviews or threads to write-capable agents, filter to verified Owner input and scoped automation records. Keep untrusted public discussion out of their feeds, including on resume. Isolate any necessary analysis of external reports behind a separately validated, sanitized brief. Repository content cannot confer authority. Recheck authorization, dependencies, revision and prior effects. Keep useful GitHub entry points for triage, implementation, answers and feedback. Remove labels and hidden markers used solely for workflow coordination. One issue can generate multiple tasks. Blocked work waits. Support parking and resumption. Closing a planning decision never starts implementation.

## Interactive work and delegation

Expose the same Django operations through the dashboard and a provider-independent CLI. Add MCP only for demonstrated benefit. Use provider hooks where available and shared skill instructions otherwise to register factory work automatically in managed repositories. Capture session ID, repository, directory, provider, model, reasoning settings, associated task, start and activity where available. Interactive work remains usable offline. Reconcile local progress and conflicts before claiming or publishing through the factory on reconnect.

Use renewable exclusive claims for conflicting work, including competing implementations or coordinators for the same decision. Permit independent research, different decisions and reviews of pinned revisions concurrently when resources allow. Expiry triggers reconciliation before reassignment. Mirror Wayfinder claims on GitHub. Either vendor may coordinate, with one writer per decision.

Checkpoint a private structured handoff for substantive interactive and unattended tasks at milestones, interruptions and transfers. Resume from either eligible provider using the handoff, current rules, artifact changes and verified work. Native session continuity is optional. Track asynchronous research, validation and investigation as linked tasks with dependencies, results and delivery to the requesting session or its successor. Preserve results after IDE closure. Bound delegation by parent scope and budget. Yield the local slot before waiting for a queued child.

Request independent opinion, critique or formal review through one operation that checks authorization, independence and capacity, prepares versioned context, schedules an isolated workspace and records delivery and dispositions. Supply both vendors the same rules, skills, glossary, ADRs, map, prior decisions and ticket. Withhold the proposal for independent opinion, include it for critique. Flag changed inputs. The coordinator evaluates disagreements and records Owner decisions. Queue unavailable optional advice or proceed without it. Mandatory reviews wait.

## Initiative and authority

Agents can proceed when evidence establishes a worthwhile objective, the desired outcome is clear, the implementation stays within policy and the Owner can safely assess it by PR. Use requirements, conventions, tests, observed behavior and expressed preferences. Complexity alone does not require approval. Make reversible engineering decisions and explain significant trade-offs in the PR or an ADR. Ask about product direction, substantial commitments, conflicting Owner decisions or unresolved preferences. Investigate missing evidence before asking. Dismiss weak opportunities with reasons.

Task authorization covers ordinary operations, retries, handoffs and supporting work within its scope. Require fresh authorization for material expansion or added privileges. Optional cross-provider advice defaults to Automatic within budget and disclosure policy. Ask first and Disabled are configurable alternatives. Neither suppresses formal review. Enforce policy outside prompts with scoped identities, credentials and execution boundaries.

| Role | Default capabilities |
| --- | --- |
| Research | Read authorized material, run checks and experiment in isolation |
| Planning | Research capabilities and updates to relevant decision tickets |
| Implementation | Local edits and checks, scoped branch pushes and PR creation |
| Review | Inspect a recorded revision, run checks and test hypotheses in isolation |

Allow scoped supporting requests across roles. Deny undeclared capabilities. Agents may prepare and validate workflow changes locally. A trusted operation publishes only the exact change the Owner authorizes separately. Agents never receive workflow-write privileges. Factory improvements use ordinary PRs, independent review, CI and Owner merge. Agents cannot directly alter live permissions, policy, deployments, scheduler or evaluation criteria.

Record consequential actions and grants or denials with initiator, policy version, authorization, task, execution, delegation, handoffs, overrides, artifact references and outcome. Exclude credentials, secrets and raw conversations.

## Dispatch

A profile fixes provider, model and reasoning configuration. The Owner rates eligibility and capability by role. Use common versioned rules and skills. Enforce access and subscription-only restrictions first. Check interactive and unattended eligibility separately per profile and repository. Codex serves public and private repositories alike, unattended or interactive (ADR 0027): a Claude-only public change gets the same unattended Codex review as a private one. Recheck eligibility and capacity at session start. Record the review against the artifact before proceeding. Never time out into approval. Count manual session starts as operational Owner effort. Unattended pairing was first trialled on trusted private closed-source work (stage 2). Never substitute paid API usage.

| Role | Preferred | Minimum |
| --- | --- | --- |
| Triage | Standard | Standard |
| Research | Advanced | Advanced |
| Implementation and review | Expert | Advanced |
| Architectural planning | Expert | Expert |

Defaults are configurable. Agents may raise a task minimum, only the Owner may explicitly lower it. Raise preference to meet the minimum. Reject ineligible requests with reasons. Apply one mode to primary work. Supporting roles always use Automatic subject to review independence.

- Automatic prefers the intended tier and more usable capacity within it. Step down only under capacity pressure, stopping at the floor. After reconciliation switch providers if eligible and affordable, otherwise wait.
- Fixed waits for the requested profile.
- Experiment records role, repository and anticipated difficulty before randomized allocation among eligible group members at Owner proportions. Balance these characteristics without sparse strata. Wait without redrawing. Record explicit Owner overrides in every mode.

For every applicable window require fresh remaining capacity after outstanding reservations to cover estimated attempt cost plus the configurable interactive reserve (initially 15% per provider). Equality passes. Any missing, stale or insufficient window blocks dispatch. Recheck before claiming capacity and a local slot together. Collect fresh evidence independently of the waiting task within provider policy. Measure fresh-reading availability and collection failures per provider. Warn on persistent gaps and keep affected assignments queued. A reset prompts a new check. On migrated routes this policy replaces the legacy Sweep threshold and fail-open behavior (ADR 0018). Include capacity probe consumption in account usage without counting it twice or attributing it to a task (ADR 0019).

Start with one slot. Require CPU, memory and disk headroom. Limit CPU, memory and concurrency and measure impact before expansion. Order eligible queued work by Owner override, urgent incidents and security, active PR feedback/check fixes/reviews, implementation and triage, then routine work. Take oldest first within priority and promote long waits. Allow pause, safety stops and cancellation. Priority never preempts running work.

## Execution and interruption

Run Django and the executor directly on the existing application host. Shared kernel and resource exposure are accepted trade-offs subject to the isolation trial. Exclude production data and deployment credentials. Run a Python executor under a dedicated account with disposable rootless Docker containers. Pin a common image with both CLIs, Git, gh, tools, skills and rules. Control repository extensions and rebuild on dependency changes. Restrict mounts and networking. Deny host shells, internal services, production sockets and unrelated credentials. Require an isolation trial before trusted workloads. Reconsider a VM on failure. Earlier isolated checks established neither security nor safe parallelism.

Give agents direct git and gh access only where the role requires it. Scope short-lived Factory app tokens to one execution, repository and role. Keep signing keys and minting outside agent reach. Implementation may write contents, PRs and issues and read Actions. Exclude Workflows and administration. Separate analysis of sensitive incident data from public publication. Give the analyst no public write access. Pass only a scrubbed brief to a separate implementation workspace. Enforce branch protection and Owner-only merge outside agent instructions. Hosted CI must pass for the revision merged. Keep deployments unchanged.

Keep isolated implementation workspaces through terminal state and retention expiry. Save objectives, constraints, decisions, progress, remaining work, files, commits, checks and problems independently of vendor session state. Give reviewers clean workspaces.

On restart, interruption or token expiry, check surviving processes, workspace, Git history and remote effects against that handoff. Never repeat a confirmed write. Resume safe unfinished work within eligibility, capacity and remaining whole-task budget, using a fresh attempt for expired credentials. Pause affected dispatch during infrastructure failure and reconcile after recovery. Record usage and time without consuming agent-failure retries for infrastructure faults. Configure a finite budget before dispatch. Set numeric defaults during implementation. Bound retries and escalation across providers and resets. Ambiguity or exhaustion requires Owner intervention.

## Review and feedback

Require one advisory pass for each implementation, final specification and migration plan. Track direct editing vendors across all attempts. Feedback alone gives no authorship. Choose a different vendor from all authors. Only when both vendors authored the work may either review, explicitly marked shared. Wait for eligible review. The author evaluates each finding, fixes accepted items, explains rejections and runs final checks. No mandatory repeat. Show the Owner authors, reviewer, counts, severity, disposition and expandable rationale and response for every finding. Highlight rejections and record zero findings explicitly.

Steward Owner and agent PRs. Combine authorized feedback, current-head CI failure and conflicts into one round. Retain the current defaults to limit churn. Leave drafts alone until Owner feedback and escalate after two consecutive unattended rounds. Use the same task budget across rounds.

### Discovery and learning

Run discovery as low-priority work whenever capacity permits. Use configurable schedules, eligibility, workload and cooldowns. Revisit recently explored areas on meaningful changes. Apply **no review backlog or proposal caps initially**. Record volume, acceptance and Owner effort. Within autonomous work, prioritize expected impact, evidence, project goals, risk, reversibility, effort and recurring problems. Explain prioritization and allow Owner override. Keep provider selection independent.

Look for correctness, reliability, security, performance, maintainability, usability, accessibility, missing or unnecessary functionality, monitoring gaps and operational improvements. A Sweep can find nothing. Record investigations privately with evidence, revision and reasons. Implement, ask, investigate or dismiss using the initiative policy. Link cross-repository tasks with separate permissions, validation, PRs and review. Respect shared budgets.

Analyze ordinary Owner reviews, corrections, closed PRs and explicit `factory:` notes once per event. Separate task feedback from inferred repository and shared preferences. Keep inferences distinct from approved rules. Distinguish rejected objectives from rejected solutions. Record unknown reasons and suppress substantially identical repeat work pending new evidence. Periodically audit clarification burden, repeated findings, failures, retries, discovery yield and subscription waste. Link weekly private reports and retrospectives to evidence. Propose or implement improvements through PRs.

### Monitoring

Centralize common infrastructure monitoring where useful. Let each project choose instrumentation, storage and diagnostic tools. Standardize discovery of approved diagnostic operations and access to their sanitized results. A trusted component executes only approved operations with bounded inputs. Agents receive permitted evidence through Django, never direct production access. Prefer aggregates, durations, counts and allowlisted fields. Apply repository-specific disclosure rules before agent or vendor access. Keep raw production records, credentials, personal information and sensitive content out of agent context and public artifacts.

Assess observability during implementation and review. Sweeps actively identify missing measurements. Cover application outcomes as well as technical health. A successful scrape yielding no listings repeatedly may warrant investigation. Add justified instrumentation via PR. Give temporary measurements an investigation, observation period and scheduled follow-up to remove, retain or revise them.

Use inexpensive checks for sustained anomalies, group repeats and investigate with filtered evidence. Dismiss, observe, instrument, diagnose, implement or ask. Reproduce defects where possible. Record expected measurable outcomes, baseline, regression signals and observation window. Schedule verification against actual deployment and record improvement, regression or inconclusive evidence, including confounding changes.

Automatic recovery (preauthorized restarts and similar procedures) is deferred until a real need arises, and then gets its own issue. Until then the Owner responds to an outage by hand, and a permanent fix arrives as a PR the Owner merges. Agents cannot run live commands, merge code or bypass review.

## Dashboard and operations

Use Tailscale Owner identity through a trusted proxy. Prevent direct backend access and reject spoofed identity headers. Authorize each operation server-side. Scope agent access independently of Owner access. Provide all factory controls in Django and link to GitHub for PR review and merge.

Consolidate actionable questions, PRs, failures, incidents, security findings, proposals and experiment decisions in a prioritized inbox. Group related requests and clear resolved items. Keep routine progress, review requests and ordinary questions on the dashboard. Warn there about persistent capacity trouble. Use one configurable external channel for intervention-requiring failures and unresolved production incidents. Alert immediately on serious security concerns. Deduplicate until material change and keep alerts free of sensitive evidence. Choose the channel during implementation.

Keep encrypted automatic backups of the database and configuration off-host from the start. Verify that restoration does not depend on the lost host. Verify restores periodically. Keep a global pause and show recovery status. After restore, reconcile surviving processes, workspaces, GitHub and consequential actions before enabling dispatch. Never blindly replay uncertain operations.

| Configurable retention | Default |
| --- | --- |
| Structured tasks, outcomes, decisions, learning, evaluation, authorization, audit, handoffs and aggregate measurements | Indefinite |
| Detailed execution logs | 30 days |
| Completed workspaces | 7 days after terminal state |
| Temporary diagnostics | 14 days |
| Full transcripts | Off |

Allow explicit preservation for active investigations. Sanitize long-lived records at collection and restrict access to backups.

## Dashboard evidence and comparative evaluation

Show freshness separately from reported or estimated method, source, timestamp, last reliable sample and failure. Apply source-specific thresholds. Show historical unknowns without substituting zero. Show each local resource and slot constraint, heartbeat separately from meaningful activity, and no speculative progress or ETA.

Show mode, assignment, primary and secondary blockers, elapsed wait, next check and resume conditions. Distinguish Recovering, Waiting to resume and Owner action required with confirmed progress and recovery evidence. Keep routine waits on the dashboard, warn on persistent collection trouble and deduplicate intervention notifications until material change. Configure thresholds. Offer valid refresh, reprioritization, cancellation, reassignment and recovery actions with consequences before confirmation. Preserve decision-time evidence separately from live data.

Count each assignment once including support, corrections and retries. Follow [Outcomes for comparing profiles fairly](https://github.com/jprevc/software-factory/issues/279#issuecomment-7838864624) for role evidence and reporting. Assess quality first, then active Owner involvement split into intended, corrective and operational effort. Separate optional time estimates from counts and exclude waits. Track checks, acceptance, defects, reversions and incidents before acceptance, through 30 days and later. Flag missing follow-up and ambiguous attribution. Exclude new requirements.

Retain original groups including overrides and failures. Separate mixed primary execution, recovery and shared reviews. Only valid randomized assignment comparisons support causal claims. Actual execution, pairings, Fixed and Automatic are descriptive. Separate finding disposition, independent validation and Owner judgment. Record configuration versions and deviations. Show comparable periods, sample sizes, distributions, uncertainty, completion states, causes, overlapping durations counted once, reliability and consumption. Keep reported tokens separate from estimated quota impact and flag account-wide activity. Keep measurements private.

Owner controls experiment scope, proportions, checkpoints, pause conditions and optional limits. Default to open-ended. Allow pause, resume and conclusion with reasons. Never declare automatic winners or route using historical performance.

## Incremental migration

**Status (Owner decision, 2026-12-21, #442).** The migration is done: the switch to local execution is established, so the proving step was skipped. Every route and item was cut over at once with the rollout's own cutover (variable, drain, reconcile) and marked proven without waiting for clean runs, and the rollout switch is off ([ADR 0028](adr/0028-the-factory-moves-routes-by-itself.md)). Where this plan says a route is "proven" before the next starts, or lists an order, read it as the design, not as work still in progress. The hosted Router, Callers and workflows are retired and stay only for restore ([`restoring-and-pausing.md`](restoring-and-pausing.md)). Later decisions that changed this plan: [ADR 0027](adr/0027-unattended-codex-serves-public-repos.md) (public Codex is unattended; the Dispatch and acceptance clauses already say so) and ADR 0028's addenda for `update`, `sweep` and the Board.

The migration keeps trusted input filtering, Owner merges, private incident handling, subscription restrictions, bounded stewardship, restricted tokens and signed notifications for their operational value. Replace hosted routing, repository-variable configuration, Board storage and legacy capacity gates. Update affected ADRs with each transfer. Verify the remaining constraints at retirement.

The following checks make the acceptance gates concrete. The isolation trial must show that an agent container cannot access host control sockets, other accounts’ homes, production volumes, the dashboard or the Ping receiver over local or network paths. Limit egress to approved destinations. Any failure blocks the pilot. Verify a restore from encrypted off-host backups before the first live run and again with migrated private history before retiring the Board.

Keep each existing capability operational until its replacement passes validation. Before any live transfer, test with fixtures, pause the affected route, disable old triggers, drain or reconcile queued and running work, then enable local claims and replay missed events once. Group inseparable triggers. Verify one authority per responsibility, including schedules. Roll back by pausing affected dispatch, preserving history, reconciling effects and restoring a known good revision. No automatic hosted fallback.

| Stage | Acceptance gate | Rollback point |
| --- | --- | --- |
| 1. Foundation | Verify Owner identity, denial of bypass, backups, restore, signed event replay, global pause and isolation with disposable fixtures. Check both subscription integrations. Measure fresh sample availability, simulate stale windows and verify queued status, recovery and warnings. | Disable executor and leave existing workflows active. Reconsider VM if isolation fails. |
| 2. First delivery | Trial a trusted private closed-source implementation through independent review, PR, hosted checks and Owner merge. Capture assignment, actual execution, costs, findings and effort immediately. Transfer implementation and review only. Keep hosted triage and stewardship until stage 4, with one writer per PR at a time. Verify restart after a remote write. | Stop pilot. If unattended pairing fails, measure interactive review effort and seek Owner acceptance before expanding. |
| 3. Interactive sessions | Register from both providers, test offline reconnect, conflicting claims, asynchronous delegation, critique and cross-provider resume. | Disable integration and preserve handoffs for manual continuation. |
| 4. Triage and stewardship | First verify signed event pickup before expanding the rollout. Measure GitHub event to local dispatch, verify replay starts no duplicate work and test timer recovery for a missed event. Validate dashboard and GitHub actions, draft handling, escalation, notifications and current-head CI feedback. Verify that a hostile third-party comment is excluded and triggers no action. | Pause affected routes and preserve pending feedback. |
| 5. Discovery and learning | Exercise autonomous implementation, escalation, cross-repository permissions, rejection suppression and self-improvement PRs. Repeat the hostile-comment test for discovery. | Pause discovery and keep existing PRs available. |
| 6. Production feedback | Demonstrate sanitized diagnostics, anomaly grouping, deployment verification and temporary monitoring follow-up. Verify private history migration. | Disable new collectors. Retain prior evidence and manual response. |
| 7. Evaluation | Test balanced allocation, Fixed waits, Automatic handoff, mixed runs, uncertain attribution and small samples against captured records. | Pause experiments and retain original groups and outcomes. |
| 8. Retirement | Verify replacement coverage, independent CI and deployment, restored private records and outage replay. Verify only signed Ping is publicly reachable. Retire obsolete Callers, Router jobs, Board dependency, variables, schedules and credentials. Reconcile ADRs and terminology. | Defer removal where dependencies remain. After removal recover locally from tested backups. |

Set numeric retry budgets, isolation test details and resource thresholds during implementation. Keep further vendors, optimization objectives and implementation outside this planning effort.

## Acceptance examples for implementation tickets

- Dispatch a preferred profile at an exact fit. With one stale window, queue Fixed and Experiment unchanged. Verify Automatic never crosses the minimum or replenishes an exhausted budget.
- For a Claude-only public change, show the pending unattended Codex review. Distinguish a completed clean review from missing evidence. For dual authorship, mark shared review and surface a rejected finding with both rationales.
- Simulate lost telemetry and an ambiguous remote push. Show historical readings, block replay and notify once. Confirm a quiet worker with a healthy heartbeat remains running.
- Replay an overridden experimental assignment. Count one original assignment, preserve both attempts and exclude mixed execution from direct single-profile results.
- Close a PR containing one Owner feedback note and unrelated comments. Replay the close event. Expect one relevant private retrospective entry, one reference in the weekly report, no public disclosure and no automatic rule change.
