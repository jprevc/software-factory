# Verification starts on deploy and claims only what the data supports

A Task's expected outcome (metric, direction, baseline, observation window, regression signals) is recorded as a `Verification` when the work is handed over. The window opens only when `deploys.jsonl` reports the merged revision as `deployed`, never when the PR opens or merges.

Why:

- **Attribution.** Another deploy of the same app inside the window, fewer than five measurements or no baseline turns an improvement into `inconclusive`. A regression signal past its limit is a regression whatever else happened, marked `shared` when deploys overlap.
- **Once.** `follow_up` sets `followup` under a row lock: `owner` (a regression or inconclusive result, shown in the inbox) or `none` (an improvement). Repeated passes start nothing again.
- **Private.** Only aggregates are stored (counts, mean, change, signal names) and the inbox entry carries no measurement.
- **Rollback.** Stop calling `verification.run`: the rows stay as history and nothing else depends on them.
