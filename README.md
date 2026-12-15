# Software factory

**A software factory for your GitHub repos: you plan the work and review the PRs, and AI agents do everything in between.**

The software factory is a set of GitHub Actions workflows and a [Claude Code](https://docs.claude.com/en/docs/claude-code) plugin that run coding agents unattended across your repositories. They triage issues, implement them test-first, keep their PRs mergeable, turn production errors into fixes, and propose improvements of their own. Your part is two things: **planning the work and reviewing the PRs.** Nothing merges without you.

[![check](https://github.com/jprevc/software-factory/actions/workflows/check.yml/badge.svg)](https://github.com/jprevc/software-factory/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/now-light.png">
  <img alt="The factory dashboard's Now tab: a Kanban of work items per repo, with the cards that need the owner marked 'You'" src="docs/images/now-dark.png">
</picture>

<sub>The dashboard's Now tab, with one lane per repo. Cards marked "You" need the owner; Shipped holds what merged in the last day. Synthetic demo data from <code>scripts/demo_data.py</code>.</sub>

The factory builds itself. In its first week (8–15 December 2026), this repository merged 114 pull requests, and the factory's own agents opened 74 of them from issues and review comments.

## What it does

The factory runs five feedback loops. Each one starts from an event on GitHub or on the host, and each ends with an issue or a PR for you.

| Loop | Starts from | Ends with |
|---|---|---|
| **1. Issue → PR** | You label an issue `needs-triage` or `ready-for-agent` | An agent checks the issue against the code, writes a brief, reproduces bugs with a red test, implements, and opens a PR. A **steward** then answers your review comments, fixes red CI and resolves conflicts until you merge. |
| **2. Production → fix** | An error in [GlitchTip](https://glitchtip.com) or a container restart | A scrubbed incident on a private board, a diagnosis, a red test and a fix PR. After you merge and CI is green, the app is deployed with automatic rollback. |
| **3. Review → rules** | A PR comment that starts with `factory:` ("factory: always sort imports with ruff") | The note becomes a lint check or a coding standard in every repo it fits, through the same issue → PR path. |
| **4. Weekly report → tuning** | A Monday timer | A numbers-only report on cost, outcomes and waste. An audit agent traces the numbers to the skill or workflow line that caused them and opens a PR on the factory itself. |
| **5. Code → pitches** | A daily sweep, capped by how many pitches await your decision | Verified improvement proposals you approve, park or decline. A private weekly security sweep files weaknesses where only you can see them. |

Under the hood, the factory wraps [Matt Pocock's skills](https://github.com/mattpocock/skills) (`triage`, `tdd`, `implement`, `code-review`, `pr`, …) rather than forking them. A factory run produces what a live session would, with its inputs given as files, no questions to a person, and a machine-readable `FACTORY_RESULT` line at the end.

## Design highlights

Each of these is recorded with its reasons as an [architecture decision record](docs/adr/).

- **One file per app repo.** An app repo holds a single caller workflow that forwards events to a router in this repo. A new job or even a new loop is a change here only, and it reaches every repo at once ([ADR 0002](docs/adr/0002-one-router-pass-through-callers.md)).
- **Agents hold no credentials.** In triage and in loops 2–5, the agent's step has no GitHub token. It writes files; a later step publishes them, with a script copied before the agent started, from a fresh clone, so nothing the agent leaves behind runs with a token ([ADR 0014](docs/adr/0014-agent-tokens-never-carry-workflows.md)). Agent tokens never carry the Workflows permission.
- **Safe on public repos.** Only the owner's issues and comments start runs, because anyone can open an issue on a public repo and its text reaches the agent ([ADR 0005](docs/adr/0005-only-the-owner-starts-runs.md)). Incidents, security findings and session data stay on a private board ([ADR 0003](docs/adr/0003-incidents-on-a-private-board.md), [ADR 0010](docs/adr/0010-what-leaves-bosgame.md)).
- **The human merges.** Agents can't merge, close issues, push to `main` or force-push. Autodeploy ships only merge commits of PRs the owner merged ([ADR 0004](docs/adr/0004-the-owner-merges.md)).
- **Bounded autonomy.** The steward hands a PR back after two rounds with no word from you ([ADR 0011](docs/adr/0011-steward-stops-after-two-rounds.md)). Sweeps pitch only while fewer than three pitches await you, so the backlog grows at the rate you decide.
- **It improves itself.** Your review comments become rules (loop 3), and the weekly audit tunes the factory's own skills (loop 4), measured against the next week's numbers.
- **Runs on a subscription.** Runs use a Claude subscription token, not the pay-per-token API ([ADR 0007](docs/adr/0007-subscription-not-api.md)). Sweeps skip their turn when the subscription's usage is high.

## The dashboard

A small Django app (server-rendered, htmx, hand-written CSS and SVG charts, no JavaScript build step) shows what needs you across every repo, what the agents are doing, and how the host is. It updates within seconds from GitHub webhooks.

### Activity

Each work item's path from issue to PR to merge, newest first, across every repo. Filter it by kind, repo or time window.

![The Activity tab: a timeline per work item, each showing filed, PR opened and merged, across the blog, shop, store and software-factory repos](docs/images/activity-dark.png)

### Metrics

Runs per day and their outcomes, agent PR outcomes, lead time from issue to deploy, estimated cost, steward rounds, and deploys against incidents.

![The Metrics tab: charts of runs per day, agent PR outcomes, lead time and estimated cost](docs/images/metrics-dark.png)

### On a phone

<img align="right" width="220" alt="The Now tab on a phone: a list of what needs the owner, each with a button that opens it on GitHub" src="docs/images/now-phone-dark.png">

On a phone, Now becomes a list of what needs you, each with one tap through to GitHub to review or merge.

<br clear="right">

### Try it

All screenshots come from `scripts/demo-server`, which runs the dashboard on invented repos and numbers. To see it yourself:

```sh
scripts/demo-server 8600 /tmp/demo.sqlite3
curl -H 'Host: bosgame:8600' localhost:8600/healthz   # the dashboard answers only to its own host name;
                                                      # map bosgame to 127.0.0.1 in /etc/hosts to browse it
```

## Use it for your own repos

You can adopt the factory one loop at a time. **Loop 1 needs only GitHub and a Claude subscription.** Loops 2–4 and the dashboard also need an always-on Linux machine.

### Loop 1: issues become PRs

You need:

- a Claude Pro or Max subscription and [Claude Code](https://docs.claude.com/en/docs/claude-code);
- the [`gh` CLI](https://cli.github.com), logged in;
- app repos on GitHub, each with a check command its CI runs.

Steps:

1. **Fork this repo.** The workflows refer to each other as `jprevc/software-factory/...@main`, so point them at your fork:

   ```sh
   git grep -l 'jprevc/software-factory' -- .github skills scripts \
     | xargs sed -i 's#jprevc/software-factory#<you>/software-factory#g'
   ```

   Running from your fork, rather than calling this repo's `main`, also means upstream changes reach your repos only when you merge them.

2. **Install the Claude GitHub App** ([github.com/apps/claude](https://github.com/apps/claude)) on your app repos, or on all of them.

3. **Optional: create your own GitHub App** for the factory with Contents, Issues and Pull requests set to read and write, and Actions set to read. With its ID and key as `FACTORY_APP_ID` and `FACTORY_APP_KEY`, agents push as `<app>[bot]`, and the factory keeps its PRs up to date with the default branch. Without it, the agents push with the Claude app.

4. **Install the plugins** in Claude Code:

   ```sh
   claude plugin marketplace add <you>/software-factory
   claude plugin install software-factory@software-factory
   ```

   You also need [mattpocock-skills](https://github.com/mattpocock/skills) from the official marketplace (`claude plugin install mattpocock-skills@claude-plugins-official`).

5. **In each app repo**, open Claude Code and run `/setup-matt-pocock-skills`, then:

   ```
   /software-factory:setup-software-factory
   ```

   It reads the repo's CI and checks, drafts the caller workflow, a setup script if the checks need services, and the labels, then asks you to confirm. It opens a PR and lists what's left, mainly the `CLAUDE_CODE_OAUTH_TOKEN` secret from `claude setup-token`. [`bin/factory-token`](bin/factory-token) keeps that token in your keyring and sets it on each repo for you.

6. **Merge the setup PR, then file an issue and label it `needs-triage`.** The triage comment and, if it's ready, the PR arrive within minutes. Review the PR on GitHub as you would a colleague's. To have the steward act on your review, just comment.

Never set `ANTHROPIC_API_KEY` in Actions or locally: runs would then bill the API instead of your subscription. See [Billing](docs/how-it-works.md#billing).

### Loops 2–5 and the dashboard

These need more of your own infrastructure:

- **A private board repo** for incidents, retros, reports and security findings. It calls [`.github/workflows/board.yml`](.github/workflows/board.yml) from its own workflow, and needs the factory app's secrets.
- **An always-on host** running systemd user units: the relay (GlitchTip → board, and `factory:` notes → retros), autodeploy, the weekly report, the dashboard and the webhook receiver. Copy [`host/apps.example.json`](host/apps.example.json) to `~/.config/factory-relay/apps.json` and describe your apps there. [`host/README.md`](host/README.md) and [`dashboard/README.md`](dashboard/README.md) have the install steps.
- **The factory's GitHub App** (step 3 above) for loop 5: the sweeps find your repos through its installations.
- **Optional services:** [GlitchTip](https://glitchtip.com) for errors and [ntfy](https://ntfy.sh) for alerts.

Some names still come from the original setup and need changing for yours: the host name `bosgame` (the dashboard's allowed host, in `dashboard/factory_dashboard/settings.py`, and the host scripts), and `FACTORY_REPO` in `dashboard/core/local.py`.

## Repository layout

| Path | What it holds |
|---|---|
| [`skills/`](skills/) | The agent skills: `factory-triage-issue`, `factory-implement`, `factory-steward`, `factory-triage`, `factory-retro`, `factory-audit`, `factory-sweep`, `factory-security-sweep`, and `setup-software-factory` |
| [`.github/workflows/`](.github/workflows/) | The router (`factory.yml`) and the jobs it calls: triage, implement, steward, update, board, sweeps |
| [`.github/actions/`](.github/actions/) | Shared steps: minting app tokens, running the agent, publishing from the board, collecting run metrics |
| [`host/`](host/) | The host services: relay, autodeploy, weekly report, webhook receiver, and their systemd units |
| [`dashboard/`](dashboard/) | The Django dashboard |
| [`conventions/`](conventions/) | Rules that loop 3 learned and that new repos adopt at setup |
| [`tools/`](tools/) | `factory-shots`, the before/after screenshot tool that every repo with a web UI uses for its PRs |
| [`bin/`](bin/) | `factory-token` (sets the secrets on each repo) and `factory-dispatch` (runs loop 1 on your own machine, for debugging) |
| [`docs/adr/`](docs/adr/) | Architecture decision records |

## Documentation

- [How it works](docs/how-it-works.md): each loop in detail, with its labels, limits and failure handling.
- [Glossary](GLOSSARY.md): the factory's terms (Owner, Router, Caller, Board, Steward, Pitch, …).
- [Architecture decisions](docs/adr/): why it's built this way, and what was rejected.
- [Review conventions](docs/review-conventions.md): how to review an agent's PR.
- [Coding standards](CODING_STANDARDS.md) and [dashboard design](DESIGN.md).

## Development

`scripts/check` runs every check (ruff, mypy, pytest, shellcheck, the dashboard's Django checks) in seconds. CI runs it plus `actionlint`. The factory works on this repo the same way as on any app repo, so most changes here start as an issue labelled `needs-triage`.

## License

[MIT](LICENSE)
