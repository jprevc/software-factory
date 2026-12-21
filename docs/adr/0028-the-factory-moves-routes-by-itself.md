[ADR 0029](0029-retire-security-sweep.md) retires the Security Sweep.

Partly superseded by the Owner's decision of 2026-12-21 (#442): the switch to local execution is established, so the **Order** and **Proving** rules below were skipped. Every remaining route and item was cut over at once with this rollout's own cutover (variable, drain, reconcile) and marked proven without waiting for clean runs, and the rollout switch is off. The safe-case settling, rollback, restart and trust rules, and the addenda, still describe how a route moves.

# The factory moves routes to the local executor by itself, and the Owner supervises through the inbox

Moving a route from the hosted router to the local executor was a checklist the Owner worked by hand for each repo and route: set `FACTORY_LOCAL_ROUTES`, run `cutover`, settle the reconcile list, make the first runs, enable the timer. The parts that need judgement are already code (`cutover`, `rollback`, `poll`). A rollout in the dashboard's scheduler now does the rest, and the Owner hears about failures only.

- **Order.** Per repo, `triage`, then `steward`, then `implement`, each starting when the earlier routes are proven or rolled back. lead-finder goes first; any other repo, public ones included (ADR 0027), starts a route only after lead-finder proved that route.
- **Safe cases it settles itself.** A stale `agent-working` label that has no hosted job and no posted verdict or PR is cleared and replayed (`factory-execute release`). An `agent/<n>` branch with no PR is listed and left alone. Anything else in the reconcile list pauses that repo's rollout and goes to the inbox as a fixed sentence; nothing from the list is copied into it.
- **Proving.** A route is proven after N clean local runs (the Config tab, default 3) with no failed poll and no duplicate dispatch. A duplicate is the same ledger key run twice. The executor writes one line per run (ids and counts only) to `outcomes.jsonl`; GitHub event to local dispatch times are stored in the dashboard database.
- **Rollback.** A failed, stuck or duplicated run before the route is proven runs `factory-execute rollback`, drops the route from the variable (the hosted router takes it back, and feedback no local round answered stays pending), posts one inbox entry with the reason, and holds the route on every repo until the Owner resumes it. A stuck run after a route is proven is ordinary work for the Owner's inbox, not a rollback.
- **Owner controls.** One switch on the Tasks tab starts or pauses the rollout. It is off when deployed. Pausing stops new steps and leaves cut-over routes as they are.
- **Restart.** Each step is stored before it runs, and each repeats safely, so a restart in the middle of a step runs it again and skips none.

The rollout reads only the executor's own output and the variable. A third party's comment can wake the executor, never the rollout, and no text from GitHub becomes an instruction here (the #307 hostile-comment decision).

Why: the Owner's time is the scarcest thing in the factory, and the checklist was the same on every repo.

## Consequences

- The scheduler loop calls the rollout between passes, and a `cutover` can wait up to an hour for hosted jobs of the route to drain. The Dashboard app writes the variable (ADR 0016), so it must be installed on every repo in `run-targets`.
- `factory-execute` needs `release` and the outcome file readable by the dashboard's account (`FACTORY_EXECUTE_OUTCOMES`); `FACTORY_EXECUTE_COMMAND` names how the dashboard runs it (for example through `sudo -u factory-exec`).

Supersedes the manual, Owner-run per-route cutover of `host/README.md` and the Owner checklist on #307. The Stage 4 gates in `docs/orchestration-plan.md` still hold; the rollout is how they are met.

## Addendum (#437): the rest of the inventory

The same steps now cover every inventory item marked "to transfer". Per repo, `update` (the branch updater's push trigger) follows `implement`. Once every repo's routes have settled, the factory's own repo takes `sweep` (the nightly pitch sweep and the security sweep, one item because they visit the same repos) and then `board` (the Board's route job with incident triage, implementation, audit and retrospective, which share one trigger). Each item has one authority: `FACTORY_LOCAL_ROUTES` lists it, or it is hosted. A schedule moves with no double run in its hour because the executor keys each run by item and hour (`sweep:<YYYY-MM-DDTHH>`) and the rollout rolls back on the first repeated key. An item the executor does not list in `factory-execute items` waits instead of being cut over and refused. `manage.py rollout_inventory --write` rewrites the statuses in `docs/retirement.md` from the rollout's state.

## Addendum (#475): which unpolled items have a local run

`factory-execute items` now offers `update` and `sweep` besides the three routes; `board` stays out until its audit and retro have a local run.

- **`update`.** The poll and the push wake run the branch updater on each repo the item was cut over on, and report one `update:<hour>` run.
- **`sweep`.** A finished Sweep Task reports `sweep:<hour>` on the repo the item was cut over on (the factory's own). Sweeps of several repos in one hour are one run, so they are never a duplicate. Only the pitch sweep is local: the security sweep keeps running hosted, and the drain ignores its jobs.
- **`board` (the audit).** Once cut over on the Board's repo, the executor audits each open `report` issue the hosted `audit` job would take (the Owner's or the factory's, without `agent-working`) once no hosted `board` job is running: claim, `factory-audit` in the sandbox on `agent/report-<n>` of the factory repo, `factory-audit-check`, the PR on the factory repo and the answer on the report, then the label comes off and the report closes when the agent gave a result. Each run reports `board:<hour>` like `sweep`: two audits in one hour are one `done`, never a duplicate; a crash is always `failed`. `board` stays out of `items` until the last piece adds it.

- **`board` (the retro).** The same poll also takes each open `retro` issue the hosted `retro` job would take. The executor reads the `<!-- factory-repos: [...] -->` line (the factory repo first; every listed repo must be a target), clones each on `agent/retro-<n>` (the app repos under `.factory/`), and runs `factory-retro` in the sandbox. It files the issues the agent wrote under `issues/<repo>/` only in listed repos (`needs-triage`, Claude attribution stripped, links appended to the comment), opens the PR on the factory repo only, releases the label, and closes the retro when the agent gave a result. It reports `board:<hour>` like the audit. Both run an issue once per time its label is added, as the hosted jobs run on the `labeled` event: one that ends without a result stays open but is not run again each tick, and re-adding the label runs it again.
- **`board`'s variable.** `board.yml` is called from the Board's repo, so its `vars` are the Board's. The rollout writes the Board's `FACTORY_LOCAL_ROUTES` there (the repo apps.json names as `board`), and the row stays on the factory's repo. The Dashboard app must be installed on the Board's repo.
