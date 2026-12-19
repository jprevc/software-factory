# Recovery runs only what a project declared, and never replays a guess

A project's merged `.factory/recovery.json` declares each recovery procedure: the diagnostic and condition that authorize it, one action from a fixed list (`restart_unit`), the targets it may touch and the check that proves health is back. Only the `recover` command, run by trusted automation, executes one (`dashboard/core/recovery.py`).

Why:

- **No invented commands.** The caller sends a procedure name and a target, both checked against the definition at execution. The command line comes from a template, with no shell. Agents get no production shell, and an undeclared name, target or malformed definition runs nothing.
- **Verified.** The condition is re-read from fresh diagnostic evidence just before the action. Success needs evidence newer than the action that shows health. Anything less is `ambiguous`.
- **No blind replay.** The row is written as `started` before the action runs. An open `started` or `ambiguous` row blocks that procedure and target until the Owner acknowledges it (`recover --acknowledge ID`). A restored or failed run starts a cooldown.
- **History.** Every request, refusals included, is a `RecoveryAction` on the dashboard's Recovery tab, with fixed reasons and numbers only (ADR 0008). A restart restores service; the code fix still goes through a PR the Owner merges.
- **Rollback.** `FACTORY_RECOVERY=off` records refusals and runs nothing, so manual response stays open. Stop calling `recover` and the rows remain as history.
