# The dashboard takes its own Usage reading, so it calls Claude

The Status band's Usage block used to show the last `rate_limit_event` from a Run's stream, so it went stale between Runs. The dashboard now takes its own reading every 30 minutes on bosgame: `manage.py usage` runs `.github/actions/usage-gate/usage-reading` (one tool-less Haiku call, the same script the Usage gate uses, see [0018](0018-sweeps-pitch-from-this-repos-actions.md)) and saves a `UsageReading` row. Rows older than about 8 days are pruned. A Usage reading describes the whole subscription, not one Run, so `Run.usage` and the per-Run path in `factory-report` and `collect` are gone.

Until now the dashboard only called GitHub. Now it also calls Claude, about 48 small Haiku calls a day, each of which counts toward the windows it measures.

## Where the token lives

`claude setup-token` on bosgame writes a subscription token to `~/.config/factory-dashboard/claude-token` (mode 600). The service loads it with systemd `LoadCredential` and passes it to the script as `CLAUDE_CODE_OAUTH_TOKEN`. It is never put in the repo, the database or the unit file. `ANTHROPIC_API_KEY` is never set ([0007](0007-subscription-not-api.md)).

## Consequences

- If the token or the timer fails, the block keeps its stale and reset handling and says the reading is old.
- The jq parser for the rate-limit event exists once, in `usage-reading`.

Capacity update: the same command now refreshes Codex too, every 10 minutes, and stores sanitized per-window samples and failed attempts (`CapacityAttempt`, `CapacitySample`). Eligibility, freshness and the persistent-gap warning come from `core/capacity.py`; stale, failed or missing Claude windows stop the scheduler from starting a Task.
