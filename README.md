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

Label one of **your own** issues `ready-for-agent`. A GitHub Actions run picks it up and opens a PR, or puts questions on the issue, or hands it back to you. None of your machines need to be on.

- `skills/factory-implement`: the headless contract. It ends with a PR, with `needs-info` (questions on the issue) or with `ready-for-human` (stuck).
- `.github/workflows/implement.yml`: the shared workflow. It:
  - claims the issue (`agent-working`) and branches `agent/<n>`;
  - runs the repo's `.github/factory-setup.sh`;
  - runs Claude with this plugin and mattpocock-skills;
  - sets the labels from the run's `FACTORY_RESULT` line;
  - uploads `factory-metrics-<n>` (numbers only, for loop 4).
  
  What a run may never do (merge, close issues, push to main, read the environment, ask questions) is in its `settings` deny list.
- `templates/factory.yml`: the caller each app repo copies to `.github/workflows/factory.yml`.

Labels: `ready-for-agent` → `agent-working` → PR (both removed) | `needs-info` | `ready-for-human`. To retry, remove `needs-info`/`ready-for-human` first, then add `ready-for-agent` again.

Only issues opened by the repo owner run, because on a public repo anyone can open an issue and its text reaches the agent. (Loop 2's triage bot will need adding to that guard.)

### Adding an app repo

1. Copy `templates/factory.yml` to `.github/workflows/factory.yml`. If its checks need anything beyond uv and Node 22, add an executable `.github/factory-setup.sh`.
2. Make sure its `CLAUDE.md` names its check command: the skill runs it.
3. Run `claude setup-token`, then `gh secret set CLAUDE_CODE_OAUTH_TOKEN -R <owner>/<repo>`. The token is your subscription's, so runs use the subscription, not the API.
4. Install the Claude GitHub App on the repo (https://github.com/apps/claude). Without it, the PR is opened with the workflow's own token, and GitHub doesn't start CI for it.

### Running locally

`bin/factory-dispatch` does the same on this machine, in worktrees next to each clone in `config/repos`. Use it for debugging the skill:

```sh
bin/factory-dispatch --dry-run                       # what would run
bin/factory-dispatch --issue ~/git/pursegraph#241   # one issue, now
touch ~/.local/state/software-factory/paused         # kill switch
```

Logs: `~/.local/state/software-factory/` (`dispatch.log`, `runs/*.jsonl`). `systemd/` has a timer for unattended local runs; Actions makes it unnecessary.

### Billing

On Actions, runs use the `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`: your subscription. Locally, they use whatever `claude` is logged in with (`claude auth status` → `authMethod: claude.ai`). Never set `ANTHROPIC_API_KEY` in either place, or the runs bill the API instead. The `$` figures in logs and `FACTORY_BUDGET_USD` are Claude Code's API-price estimate of the tokens a run used. Nothing is charged; the cap only stops runaway runs. Factory runs count against the same subscription usage limits as interactive sessions.
