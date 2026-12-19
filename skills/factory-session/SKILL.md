---
name: factory-session
description: "Register an interactive session with the factory and claim work before implementing an issue or coordinating a decision. Use at the start of a Codex session, and before implementing an issue in any interactive session."
---

An interactive session tells the factory dashboard it exists, and claims conflicting work, so the scheduler, the local executor and other sessions don't do the same work at the same time. It goes through `factory-session` (the plugin's `bin/factory-session`; put `bin/` on your `PATH`).

The commands never fail the session: with `FACTORY_SESSIONS=off`, or when the dashboard can't be reached, they print a note and exit 0. Carry on. The credential is kept by `factory-session` in a mode-600 file outside the repo. Never print, log or paste it.

## Claude

Hooks in the plugin register the session at its start, report activity (which renews its claims) and end it. You run nothing for those. You still claim, below.

## Codex

Codex has no hooks, so you run the same commands at the same points. Use one session id for the whole session, such as `codex-` and a random suffix.

1. **Start.** `factory-session register <id> --provider codex --repo <owner/name> --directory "$PWD" --model <your model> --reasoning <your reasoning>`.
2. **Activity.** After each milestone (a commit, a test run, a new step of the plan), `factory-session activity <id> "<what you are doing>"`. This renews your claims, which lapse when a session goes quiet. The note holds no transcript, code or personal data.
3. **End.** `factory-session end <id>`, which releases your claims.

## Claiming

Before implementing an issue: `factory-session claim <id> implementation '#<n>'`. Before coordinating a decision: `factory-session claim <id> decision '<name>'`. Use the Claude session id from the hook input for a Claude session (ask the harness; it is the id in the transcript's file name).

When the claim is refused the command exits 1 and names the holder. **Stop**, tell the Owner who holds the work, and don't start. Never retry in a loop, and never work on the issue by another route.

Research and reviews of a pinned revision take no exclusive claim ([ADR 0022](../../docs/adr/0022-work-claims-expire-into-reconciliation.md)): don't claim them.
