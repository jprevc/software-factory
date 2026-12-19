# Handoffs are private local files, verified on resume

A session checkpoints (`session checkpoint`) at a milestone, interruption or handover into one JSON file under `FACTORY_HANDOFF_DIR` (default `~/.factory/handoffs`, owner-only): summary, unresolved decisions, branch, HEAD, uncommitted files, and digests of the rule files and named artifacts. No transcript, no credential.

Why:

- **Offline and off switches.** Files need no network and no dashboard, so `FACTORY_SESSIONS=off` disables registration and claims and leaves every handoff readable, which is the stage 3 rollback.
- **Either provider resumes.** `session takeover` reads the handoff, not the other provider's history, and reports the rules and artifacts that changed since, the open decisions and how the workspace and GitHub differ.
- **A handoff is a claim, not a fact.** The resume checks HEAD, the branch and the PR's head on GitHub. When GitHub is unreachable, or is ahead of what the handoff knew, the handoff is `pending`: the resuming session cannot `claim` until `session settle` verifies it online, or records an outcome for a conflict.
