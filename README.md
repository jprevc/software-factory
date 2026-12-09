# Software factory

Loops around [mattpocock/skills](https://github.com/mattpocock/skills) so that the human's work is: planning with wayfinder/prototype, and reviewing PRs.

```
LOOP 1  wayfinder / prototype (human) ─► ready-for-agent issues
        factory-dispatch ─► factory-implement (headless, own worktree) ─► PR
        human reviews on GitHub (docs/review-conventions.md) and merges
LOOP 2  GlitchTip errors / restarts ─► factory-relay ─► incident issue ─► factory-triage
        ─► red test ─► factory-implement ─► PR   (or ready-for-human with the diagnosis)
        merged ─► CI green on the default branch ─► factory-autodeploy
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
  - uploads `factory-metrics-implement-<n>` (numbers only, for loop 4; `.github/actions/run-metrics`).
  
  What a run may never do (merge, close issues, push to main, read the environment, ask questions) is in its `settings` deny list.
- `skills/setup-software-factory`: wires an app repo to the factory (below), for loops 1 and 2.

Labels: `ready-for-agent` → `agent-working` → PR (both removed) | `needs-info` | `ready-for-human`. To retry, remove `needs-info`/`ready-for-human` first, then add `ready-for-agent` again.

Only issues opened by the repo owner run, because on a public repo anyone can open an issue and its text reaches the agent. The loop 2 relay files with the owner's token, so its issues pass.

## Loop 2: production → incident → PR, and merge → deploy

Two parts: a host side on the machine that runs the apps (bosgame), and a GitHub side.

**Host** (`host/`, installed into `~/.local/bin` and `~/.config/systemd/user` there; config in `~/.config/factory-relay/apps.json`, from `host/apps.example.json`):
- `factory-relay`, every 5 min. For each new unresolved GlitchTip issue at level error or fatal, and each container that restarted on its own, it files an `incident` issue. The issue holds a scrubbed digest: exception types, messages with emails, numbers and query strings masked, in-app frames, counts and the release. Variables, breadcrumbs, request data and logs never leave the host. A closed issue resolves its GlitchTip issue. If the error returns more than 2 h after the close, it files a regression issue. At most 2 issues per app per run and 6 a day. Downtime (HTTP or a stopped container) goes to ntfy, not to an issue.
- `factory-autodeploy`, every 5 min. When an app's default branch has moved and every check run on that commit is green, it runs the app's deploy script under a lock (the relay skips its container checks meanwhile) and sends the result to ntfy. A red or failed commit is not retried; the next merge is. Pause: `touch ~/.config/factory-relay/autodeploy-paused[-<app>]`.
- Each app's deploy script (`deploy-<app>` on the host) backs up the data, builds, swaps and rolls back if the app doesn't answer within 90 s.

**GitHub:** `.github/workflows/triage.yml` runs `skills/factory-triage` on an `incident` issue. If it reproduces the incident with a red test, it pushes the test to `agent/<n>` and comments the ticket; `implement.yml` then runs on the same issue and branch, and a PR comes back. Otherwise the issue gets `ready-for-human` with the diagnosis. Closing a handled incident is up to you.

### Adding an app repo

Install the plugin once (`claude plugin marketplace add jprevc/software-factory`, then `claude plugin install software-factory@software-factory`). Then, in the app repo, after `/setup-matt-pocock-skills`, run:

```
/software-factory:setup-software-factory
```

It reads the repo's CI and checks, then drafts `.github/workflows/factory.yml` (a copy of `skills/setup-software-factory/factory.yml`), a `.github/factory-setup.sh` if the checks need one, and a check command in `CLAUDE.md`. After you confirm, it creates the labels, opens a PR and lists what's left for you:
- the `CLAUDE_CODE_OAUTH_TOKEN` secret, from `claude setup-token`. This is your subscription's token, so runs use the subscription, not the API;
- the Claude GitHub App on the repo (https://github.com/apps/claude), so the factory's PRs start CI;
- merging the PR.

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
