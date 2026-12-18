# Work claims expire into reconciliation, never straight to the next holder

A session or scheduler claims conflicting work (an implementation, or a decision's coordinator) with one INSERT guarded by a partial unique index on the open claims for a repo and subject. Research, reviews of a pinned revision and different decisions take no exclusive claim.

Why:

- **One statement, one winner.** Interactive sessions and the scheduler race through the same index, so exactly one gets the claim.
- **A lapsed claim is not a free one.** The holder may have pushed or commented before it went quiet. Expiry moves the claim to `reconciling`, where it still blocks everyone, including the old holder, until the Owner or scheduler records what was left behind.
- **Sessions carry their own credential.** Only a hash is stored, and it opens only that session's claims; reconciling and expiring are not session operations.
