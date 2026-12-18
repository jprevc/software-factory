# Delegated results belong to the Task and are delivered once to a chain of sessions

A session delegates research or review as a child Task ([ADR 0023](0023-dispatch-reserves-capacity-and-the-slot-under-one-write-lock.md) schedules it like any other). The result is stored on that Task, not in a transcript, and `collect` hands it over with one conditional `UPDATE` on `delivered_at`, so it is delivered once even when two sessions ask together.

Why:

- **The requester may be gone.** A session that closed before the work finished is succeeded by one registered with `--continues <old id>`. Collection walks that chain, so the successor receives what the predecessor asked for. Nobody else does.
- **Failure and cancellation are results.** A failed, cancelled or orphaned child (its dependency failed, or its parent was cancelled) stores the reason as its result, so a requester is never left waiting for something that will not come.
- **One slot is enough.** A running parent that waits on an open child sets `yielded`, which takes it out of the slot count. It sets it back with the write first and the count after, rolling back if that overbooks, as dispatch does.
- **Authority only narrows.** Delegation is limited to the supporting roles, to the parent's `budget_runs`, and to the parent's permissions. Supporting work resolves to Automatic whatever a layer sets. Every grant and denial is an `AuditEntry`.
