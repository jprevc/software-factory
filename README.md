# Software factory

Loops around [mattpocock/skills](https://github.com/mattpocock/skills) so that the human's work is: planning with wayfinder/prototype, and reviewing PRs.

```
LOOP 1  wayfinder / prototype (human) ─► ready-for-agent issues
        factory-dispatch ─► factory-implement (headless, own worktree) ─► PR
        human reviews on GitHub (docs/review-conventions.md) and merges
LOOP 2  prod errors / health / domain failures ─► triage agent ─► issues        (todo)
LOOP 3  merged PRs' `factory:` comments ─► retro ─► PRs to this repo            (todo)
LOOP 4  weekly session audit ─► token-waste findings ─► issue on this repo      (todo)
```

## Loop 1: ticket → PR

- `skills/factory-implement`: the headless contract. Ends with a PR, with `needs-info` (questions on the issue), or with `ready-for-human` (stuck).
- `bin/factory-dispatch`: for each repo in `config/repos`, takes the oldest open `ready-for-agent` issue that has no blocking label. It claims it with `agent-working`, makes the worktree `<repo>-agent-<n>` on branch `agent/<n>`, and runs `claude -p` in it. Each run has a dollar cap and a timeout.
- `config/headless-settings.json`: what a headless session may never do: merge, close issues, force-push or push to main, ask questions.

Labels: `ready-for-agent` → `agent-working` → PR (both labels removed) | `needs-info` | `ready-for-human`. The dispatcher, not the agent, changes labels, based on the run's `FACTORY_RESULT` line. To retry, put `ready-for-agent` back.

```sh
bin/factory-dispatch --dry-run                       # what would run
bin/factory-dispatch --issue ~/git/pursegraph#241   # one issue, now
touch ~/.local/state/software-factory/paused         # kill switch
```

Logs: `~/.local/state/software-factory/` (`dispatch.log`, `runs/*.jsonl`).

### Unattended

```sh
ln -s ~/git/software-factory/systemd/software-factory.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now software-factory.timer
```

The machine must be awake and logged in to `claude` and `gh`.

### Billing

Runs use whatever `claude` is logged in with: the Claude subscription (`claude auth status` → `authMethod: claude.ai`), not an API key. Keep `ANTHROPIC_API_KEY` out of the environment, or the runs bill the API instead. The `$` figures in logs and `FACTORY_BUDGET_USD` are Claude Code's API-price estimate of the tokens a run used. Nothing is charged; the cap only stops runaway runs. Factory runs count against the same subscription usage limits as interactive sessions.
