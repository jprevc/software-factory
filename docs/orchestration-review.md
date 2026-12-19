# Final independent review

Codex authored the [specification and migration plan](orchestration-plan.md). Claude reviewed both in one read-only pass after eight rounds of Owner decisions. Codex assessed all nine findings and revised the plan. Seven accepted, one partly accepted and one declined. The Owner approved the revised specification and migration plan.

The [earlier reviews](orchestration-review-history.md) cover superseded drafts. This pass used the same repository snapshot, Wayfinder skill and decision sources, the updated map and ticket, an Owner decision summary and the consolidated plan. SHA-256 identifies the exact pre-correction inputs.

- Draft `300e8f65e051a34d9668c618fc7dbcfc103208cb178901bfe8e2f0b3da0f1831`
- Combined review input `1440ae6cd4a2d383b1dfd1d018617b064e30df60a2d03e401ba76c317e65fe85`

| Finding | Severity | Disposition |
| --- | --- | --- |
| Container isolation | High | Accepted |
| Loss of host | High | Accepted |
| Untrusted input | High | Accepted |
| Interactive review queue | Medium | Partly accepted; superseded by ADR 0027 |
| Missing capacity | Medium | Accepted |
| System complexity | Medium | Declined |
| Recovery and ingress | Medium | Accepted |
| Pilot stewardship | Low | Accepted |
| Inherited safeguards | Low | Accepted |

<details>
<summary>Container isolation — Accepted</summary>

**Claude’s finding**

**The Stage 1 isolation gate has no pass criteria.** Agents share a host with production applications. The gate says only "isolation with disposable fixtures", and detailed test plans are deferred. The Owner deferred those details, but a gate with no pass condition cannot block anything. **Fix:** list a few pass/fail negatives that need no detailed plan. From inside a container, the executor must not reach the docker socket, other accounts' homes, production volumes, the dashboard or the notification receiver, and egress must be limited to an allowlist. State that failing any of them stops Stage 2.

**Codex response**

Defined unreachable host resources and approved egress. A failed trial blocks live work. Detailed test design stays with implementation.

</details>

<details>
<summary>Loss of host — Accepted</summary>

**Claude’s finding**

**Backups can be lost with the host.** The Board is retired and Django becomes the only copy of the evaluation, audit and security-finding history, kept indefinitely. The spec requires automatic backups and periodic restore checks but never says they are stored off-host. Stage 8's rollback is "recover locally". **Fix:** make an encrypted off-host backup plus one successful restore a Stage 1 gate and a precondition for retiring the Board in Stage 8.

**Codex response**

Require encrypted off-host backups and successful restores before the pilot and Board retirement. Storage destination remains an implementation choice.

</details>

<details>
<summary>Untrusted input — Accepted</summary>

**Claude’s finding**

**Untrusted public text can still reach a push-capable agent.** The spec says "treat other input as evidence". ADR 0005's filtered feed (`steward-feed`) was what actually kept non-Owner text away from agents. Discovery and stewardship now read public repos autonomously. **Fix:** carry the filtered-input rule forward explicitly, and add an injection test (a hostile non-Owner comment must not influence an agent's actions) to the Stage 4 and Stage 5 gates.

**Codex response**

Filter feeds before delivery and test hostile comments in stewardship and discovery. Untrusted content cannot grant authority.

</details>

<details>
<summary>Interactive review queue — Partly accepted</summary>

**Claude’s finding**

**Public Claude-authored work stalls on the Owner.** Each such PR needs a manual interactive Codex review. Discovery has no backlog caps, so an unbounded review queue builds up on the Owner's own session time. That conflicts with the goal of minimizing Owner effort. **Fix:** add a Stage 4 gate that measures this queue. Until unattended Codex login is clarified, have Automatic assign Codex as author on public repos, so Claude can review it unattended. Otherwise batch manual reviews.

**Codex response**

Measure waits and group interactive reviews. **Declined automatic Codex authorship.** Public Codex implementation would also require interactive use and would override the approved selection policy. No review backlog cap.

**Later:** superseded by ADR 0027. Unattended Codex login on public repos is allowed, so there is no interactive queue; public PRs get the unattended Codex review.

</details>

<details>
<summary>Missing capacity — Accepted</summary>

**Claude’s finding**

**Capacity gating can deadlock Claude.** Any missing or stale window blocks dispatch, and the capacity research says Claude can lack a fresh sample. Probes also consume quota. **Fix:** add a Stage 1 acceptance measure, such as the share of time a fresh Claude reading exists. Name the degraded behaviour: stay queued and warn, never fail open.

**Codex response**

Measure sample availability and test independent collection, warnings and recovery without dispatch on stale data.

</details>

<details>
<summary>System complexity — Declined</summary>

**Claude’s finding**

**Excess complexity for one Owner and two providers.** The overbuilt parts are:
   - renewable exclusive claims and leases for interactive sessions, with GitHub mirroring;
   - a separate trusted workflow-publish operation;
   - stratified balanced randomization with three-dimension finding tracking.

   Low volume will rarely support causal claims. **Fix:**
   - Use advisory conflict warnings first, and add leases only after a real collision.
   - Drop the publisher. Follow ADR 0014, where the Owner pushes workflow files by hand.
   - Use simple randomization, and gate Stage 7's sophistication on observed task volume.

**Codex response**

**Keep all three Owner decisions.** Advisory warnings cannot prevent conflicting claims. Manual workflow publication restores the manual step the Owner removed. Balanced allocation and separate validation evidence remain useful even when low volume leaves results inconclusive. Use existing claims for renewal and defer reporting views to stage 7.

</details>

<details>
<summary>Recovery and ingress — Accepted</summary>

**Claude’s finding**

**Stage 6 and Stage 8 gates lack negative tests.** Recovery authorization needs failure-injection tests: an agent-invented command is rejected, and an ambiguous outcome escalates. Stage 8 should also verify that no public endpoint remains other than the signed Ping receiver. ADR 0013 requires an ADR for any new public path. **Fix:** add both tests to the gates, and state whether the receiver is retained or replaced.

**Codex response**

Reject unauthorized commands, escalate ambiguous effects and verify public exposure. Retain the signed Ping receiver.

</details>

<details>
<summary>Pilot stewardship — Accepted</summary>

**Claude’s finding**

**Stage 3 comes before Stage 4, but the Stage 2 pilot already needs stewardship.** Say that hosted stewardship covers PR feedback during the pilot, and name when each route is cut over.

**Codex response**

Hosted triage and stewardship remain through the pilot until stage 4. Reconcile before each transfer.

</details>

<details>
<summary>Inherited safeguards — Accepted</summary>

**Claude’s finding**

**Contradiction to reconcile.** The stewardship defaults (drafts left alone, two rounds, escalate to the Owner) come from ADRs 0008 and 0015, while the "retire ADRs" statement implies all older constraints are void. List which ADR constraints are deliberately carried over, so the Stage 8 reconciliation is mechanical.

**Codex response**

List retained outcomes and replaced mechanisms. Legacy ADRs are evidence. The two-round limit is described in ADR 0011.

</details>
