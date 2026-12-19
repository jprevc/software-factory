# Earlier orchestration reviews

These drafts predate the eight rounds of Owner decisions. See the [final review](orchestration-review.md) for current dispositions.

## Earlier review for a single Owner

Codex authored the specification and migration plan. Claude independently reviewed both with tools disabled and the updated Owner scope. The same project snapshot and decision sources described below were supplied with the updated map. Combined input SHA-256 was `624914cbe2459eaef698470b0e29db0cc3fd33381f0a61250ff3d1ef693ec0e1`. The findings refer to the draft before these corrections.

| Finding | Severity | Codex disposition |
| --- | --- | --- |
| Migration complexity | High | Accepted |
| Pairing risk | High | Accepted |
| Private feedback | Medium | Accepted |
| Evaluation sequence | Medium | Partly accepted, **rejected changing allocation** |
| Execution and identity | Medium | Accepted |

<details>
<summary>Finding 1 and response</summary>

**1. Migration plan has more machinery than a clean cutover needs (High)**
With all legacy discardable, five phases, per-responsibility one-way transfers, trigger inventories, "hand work back to the prior route" and per-loop reversal rebuild the compatibility the Owner waived. They also contradict "no hosted failover". The Phase 1 shadow observer is a test, not a phase.
*Change:* Use three steps: build and isolation-test on fixtures, pilot on one private repo, then cut over everything and delete the Callers, Router and hosted agent jobs. Keep rollback as git revert plus pausing dispatch.

**Codex response**

Simplify to three stages and use local rollback. Keep the pilot separate to limit disruption. Deliberate rollback and automatic failover are distinct, but maintaining two routes adds work.

</details>

<details>
<summary>Finding 2 and response</summary>

**2. The central premise is verified too late (High)**
Unattended Claude and Codex pairing is the plan's basis, yet it is only proven in Phase 3, after the observer and isolation work. Research (#275) left Codex's unattended login unresolved. There is no stated outcome if it fails.
*Change:* Run a cheap spike first (one private repo, one review). Define the fallback up front: Claude-authored work gets an Owner-started Codex review, with the Owner effort that implies, or the design narrows. The Owner-notified interactive review path for public repos also works against the stated priority of reducing Owner effort. State that cost explicitly.

**Codex response**

Move the trial directly after isolation checks. Record manual effort and require an Owner decision if unattended pairing fails.

</details>

<details>
<summary>Finding 3 and response</summary>

**3. Board removal and loop 3/4 changes are undecided (Medium)**
"No dedicated Board repository", private Django storage, "collect Owner feedback" and "cap unsolicited proposals" appear nowhere in the map's decisions. They quietly replace `factory:` notes, Retros and Reports. The privacy intent is sound, but "collect feedback" is vague and has no acceptance example.
*Change:* Mark this as an explicit Owner decision with the loop 3/4 behaviour spelled out, or keep the Board until it is decided.

**Codex response**

Propose private Django records, a concrete feedback trigger, weekly reporting and replay checks. Subject to Owner approval.

</details>

<details>
<summary>Finding 4 and response</summary>

**4. Evaluation scope is large and has no build phase (Medium)**
Stratified randomization, three-dimension finding tracking, 30-day attribution, confidence intervals and period comparability are specified in depth. No phase builds them, and Phase 5 only "verifies" them. At one Owner's volume most of this will have tiny samples.
*Change:* Capture raw records from day one (assignment, execution, findings, effort counts). Start with simple random allocation. Defer the analysis views until data exists. The decisions stay intact.

**Codex response**

Capture evidence immediately and stage reporting. **Decline simple random allocation** because the Owner chose balanced randomized assignment. Keep sample size and uncertainty visible.

</details>

<details>
<summary>Finding 5 and response</summary>

**5. Execution placement and dashboard auth are unspecified (Medium)**
The spec never says where the executor runs. The scheduler shares a production host. The isolation trial showed live config can be discovered. "Verified Owner identity" for dashboard writes names no mechanism. The Owner deferred detailed safety gates, but the host boundary is architecture.
*Change:* Name the host, and require that the executor account cannot reach production data or deploy credentials (or place it elsewhere). Pick the auth mechanism (for example GitHub OAuth restricted to the Owner) before the dashboard gains write controls.

**Codex response**

Propose a separate local executor machine or VM and Owner-restricted GitHub OAuth. Require isolation before trusted work.

</details>

## Original review under the former assumptions

The Owner subsequently removed external compatibility from scope and authorized replacing existing infrastructure. The responses below document the original draft only. The current proposal drops compatibility work and reconsiders the Board, Ping, token policy and shared routing. Privacy, verified authority and duplicate prevention remain design goals.

Codex authored both artifacts. Claude reviewed both in one advisory pass with tools disabled. Codex assessed and revised the [plan](orchestration-plan.md).

The review used project rules, glossary, ADRs and loop documentation at 350339bfab6f2d63401ec071777211acdb925c62, Wayfinder 1.3.1, the design map, current ticket and nine decision comments. The two research summaries came from the map. SHA-256 fingerprints identify the supplied context and original draft respectively.

- `a585384973ddc785fc9c188d5c67c9f507e65c36c1f385bdaaaae97fd4511f91`
- `2399f6474b0653e6cc2e289540f395529210f570bbbcfd24d731f26218fdc5c6`

Claude recommended resolving or explicitly accepting all four high findings before ticket creation. All four have proposed fixes. Of 11 findings, 10 were accepted and one was deferred.

| Finding | Severity | Disposition |
| --- | --- | --- |
| Public review deadlock | High | Accepted |
| Board and host isolation | High | Accepted |
| Dashboard authority | High | Accepted |
| Duplicate dispatch | High | Accepted |
| Legacy capacity gates | Medium | Accepted |
| Release compatibility | Medium | Accepted |
| Token boundaries | Medium | Accepted |
| Pilot eligibility | Medium | Accepted |
| Retry defaults | Low | Accepted |
| Glossary edits | Low | **Deferred to implementation** |
| Acceptance examples | Low | Accepted |

<details>
<summary>Public review deadlock</summary>

**Claude’s finding**

Public-repo review can deadlock.

- Approved decisions keep public Codex work interactive, and review must come from a different vendor than every author.
- A Claude-implemented public PR therefore needs a Codex reviewer, and unattended Codex is not allowed. The spec says "wait for eligible review" but never says what unblocks it.
- **Fix:** state that public-repo reviews queue for an interactive Codex session, or that the Owner must decide. Encode "unattended-eligible" as a profile attribute in the dispatch section.

**Codex response**

Queue interactive review and notify the Owner. Distinguish unattended eligibility.

**Later:** superseded by ADR 0027. Unattended Codex is allowed on public repos, so the review never waits on an interactive session.

</details>

<details>
<summary>Board and host isolation</summary>

**Claude’s finding**

ADR 0010 and ADR 0003 are contradicted silently.

- ADR 0010 says no agent ever gets a shell on the production host, because applications process untrusted text. The spec runs agents in containers on that host.
- ADR 0003 and the Board design say the agent has no GitHub access in Board runs. The spec says agents use `git` and `gh` directly.
- The spec preserves "offline triage with mediated publication" but does not say whether Board and Incident work gets tokens.
- **Fix:** add a "supersedes or amends" list: 0002, 0003, 0010 and 0013. State that Board and Incident executions remain tokenless with mediated publication.

**Codex response**

Preserve tokenless Board work and host isolation. Container execution gives no host shell. Existing privacy ADRs remain in force.

</details>

<details>
<summary>Dashboard authority</summary>

**Claude’s finding**

Owner controls on an unauthenticated dashboard.

- ADR 0013 describes the original dashboard access model. The spec adds cancel, reprioritize, reassign and recovery actions.
- The Config tab writes variables, but another network user could now cancel work or override assignments.
- **Fix:** require authentication or an equivalent control for write actions. State that the Ping receiver stays content-free and that signed events only trigger reads. Any new public endpoint still needs an ADR.

**Codex response**

Require verified Owner authorization for writes and preserve the existing Ping boundary.

</details>

<details>
<summary>Duplicate dispatch</summary>

**Claude’s finding**

No per-route authority switch.

- ADR 0002 says a Router change reaches every Caller at once, and Callers are verbatim copies. The migration moves one route or repo at a time.
- The spec mentions this risk only in phase 5. Phases 1–4 have no mechanism for "pause intake for the affected route", and no defence against double claims between the Router and Django.
- **Fix:** define the switch before phase 1, for example a per-repo variable the Router checks via the Dashboard app, plus claim-marker compatibility with `agent-working` and the hidden markers. Add a per-repo Router-change test to every phase.

**Codex response**

Require shared route authority and a paused transfer state. Storage choice remains open to implementation.

</details>

<details>
<summary>Legacy capacity gates</summary>

**Claude’s finding**

Capacity rules conflict with existing gates.

- ADR 0018's Usage gate uses `usage_threshold` and runs the Sweep anyway if the reading fails. The spec blocks on unknown or stale windows and uses a 15% reserve.
- ADR 0019's dashboard reading is itself a Haiku call that consumes the windows it measures.
- **Fix:** say which mechanism wins, retire `usage_threshold` and the fail-open behaviour, and account for the reading's own cost.

**Codex response**

Replace the legacy gate on migrated routes and account for probes.

</details>

<details>
<summary>Release compatibility</summary>

**Claude’s finding**

Adopters and Releases are not addressed.

- ADR 0020 gives Adopters a pinned `@v1` and no local executor. "No hosted failover" and "remove obsolete Router jobs" would break them or force a `v2`.
- **Fix:** say whether Adopters stay on the hosted route, which Router jobs are frozen for `v1`, and when a `v2` is cut.

**Codex response**

Keep hosted v1 compatibility. There is no approved date for a breaking release.

</details>

<details>
<summary>Token boundaries</summary>

**Claude’s finding**

Token wording is ambiguous. "Keep signing keys outside containers" does not say that the Factory and Dashboard app private keys, and the minting service, stay out. Add that explicitly. Also restate ADR 0014's behaviour when a push is refused for touching workflows: leave the file unchanged and put the diff in the PR text.

**Codex response**

Name both keys, isolate minting and preserve the workflow diff procedure.

</details>

<details>
<summary>Pilot eligibility</summary>

**Claude’s finding**

Phase 3's pilot route is unnamed. Given the Codex restriction, it must be a trusted private closed-source route. Say so, and require the unattended-Codex trial as an exit criterion. Otherwise "independent review" in the pilot is untestable.

**Codex response**

Require an unattended private pairing trial. Keep repository identity private.

</details>

<details>
<summary>Retry defaults</summary>

**Claude’s finding**

Budget defaults are missing. The whole-task retry and escalation budget has no initial value, unlike the 15% reserve. Provide a configurable default or mark it as deferred.

**Codex response**

Require a finite configured budget and defer numeric values explicitly.

</details>

<details>
<summary>Glossary edits</summary>

**Claude’s finding**

The glossary is not updated. Profile, Assignment, Task, Executor and mode names need `GLOSSARY.md` entries, since the repo has a single-context glossary.

**Codex response**

**Deferred.** Update the live glossary when introducing these concepts into the running factory. The plan defines the proposed behavior in context.

</details>

<details>
<summary>Acceptance examples</summary>

**Claude’s finding**

Acceptance criteria are thin outside the phase table. Dispatch, review and dashboard sections have no testable criteria. A short checklist per section would let ticket creation map one-to-one.

**Codex response**

Add dispatch, review, recovery and evaluation acceptance examples.

</details>
