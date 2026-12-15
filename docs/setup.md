# Setting up the software factory

This guide sets up the factory for your own GitHub repos, one stage at a time. Each stage works without the ones after it, so you can stop after any of them.

| Stage | Gives you | Needs |
|---|---|---|
| [1. Issues become PRs](#stage-1-issues-become-prs) | Loop 1: triage, implement and the steward, on every repo you connect | GitHub and a Claude subscription |
| [2. The board](#stage-2-the-board) | A private repo where loops 2–5 file what must not be public | Stage 1 and the factory's GitHub App |
| [3. The host](#stage-3-the-host) | Loop 2 (incidents, autodeploy), loop 3 (retros), loop 4 (weekly report) and the dashboard | Stage 2 and an always-on Linux machine |
| [4. Sweeps](#stage-4-sweeps) | Loop 5: pitches and the security sweep | Stage 2 |

What each loop does is in the [README](../README.md#what-it-does), and how each one works in detail is in [How it works](how-it-works.md). The factory grew on one owner's setup. If a step here doesn't match what you see, please [open an issue](https://github.com/jprevc/software-factory/issues).

## Before you start

- A Claude Pro or Max subscription, and [Claude Code](https://docs.claude.com/en/docs/claude-code) installed and logged in. Runs use your subscription, not the API: see [Billing](#billing).
- The [`gh` CLI](https://cli.github.com), logged in to the account that owns your repos.
- The repos you want the factory on (the factory calls them **app repos**). Each needs a check command (tests, linters) and a CI workflow that runs it. The agents run that command before they open a PR.

The factory acts only on issues, comments and reviews by the account that owns the repo, and on its own GitHub App's. On a repo owned by an organization that account is the organization, which no human is, so list the humans the factory should obey with the caller's `allowed_actors` input (see [Repos owned by an organization](#repos-owned-by-an-organization)).

## Stage 1: issues become PRs

### 1. Fork this repo

Fork it to your account and keep the fork **public**: your app repos call its workflows, and GitHub lets a repo call a reusable workflow in another account's repo only when that repo is public.

On the fork's **Actions** tab, enable workflows: GitHub disables them on a new fork.

The workflows call each other by full name (`jprevc/software-factory/...@main`), so point them at your fork, then commit and push:

```sh
git clone git@github.com:<you>/software-factory.git ~/Documents/git/software-factory
cd ~/Documents/git/software-factory
git grep -l 'jprevc/software-factory' -- .github skills scripts \
  | xargs sed -i 's#jprevc/software-factory#<you>/software-factory#g'
git commit -am "Point the factory at this fork" && git push
```

`~/Documents/git/software-factory` is where the host's systemd units in stage 3 expect the clone. Anywhere works for stage 1.

Running from your own fork, rather than calling this repo's `main`, also means a change upstream reaches your repos only when you merge it into your fork.

### 2. Install the Claude GitHub App

Install [the Claude GitHub App](https://github.com/apps/claude) on your account, with **Repository access** set to "All repositories", or with your app repos and your fork selected. The agents push with it when the factory's own app (next step) isn't set up, so that GitHub starts CI on their PRs.

### 3. Create the factory's GitHub App (recommended)

Stage 1 works without it. With it, the agents push as `<app-name>[bot]`, the factory keeps its PRs up to date with the default branch, and stages 2–4 need it.

1. Go to **Settings → Developer settings → GitHub Apps → New GitHub App**. Name it, for example, `<you>-factory`. Turn **Webhook** off for now (the dashboard's live updates use it later; see [`host/README.md`](../host/README.md)).
2. Under **Repository permissions**, set:
   - **Contents**: Read and write
   - **Issues**: Read and write
   - **Pull requests**: Read and write
   - **Actions**: Read
   - **Checks**: Read
   - **Metadata**: Read (GitHub sets this)

   The workflows mint 1-hour tokens with only what each job needs, and never with the Workflows permission ([ADR 0014](adr/0014-agent-tokens-never-carry-workflows.md)).
3. Set **Where can this GitHub App be installed?** to "Only on this account", and create it. Note its **App ID**.
4. Under **Private keys**, generate a key. Your browser downloads a `.pem` file: it's the app's password, so keep it out of every repo.
5. Under **Install App**, install it on your account with "All repositories". The sweeps find your app repos through this installation.

### 4. Save your secrets in your keyring

Each app repo needs up to three Actions secrets. [`bin/factory-token`](../bin/factory-token) keeps them in your desktop keyring and sets them on each repo, so you paste each one once. Run these in a terminal of your own, since `--store` asks for the value without showing it:

```sh
claude setup-token                                         # prints a long-lived token for your subscription
bin/factory-token --store                                  # paste it: saved as CLAUDE_CODE_OAUTH_TOKEN
bin/factory-token --store FACTORY_APP_ID                   # the App ID from step 3
bin/factory-token --store FACTORY_APP_KEY < ~/Downloads/<app>.private-key.pem
```

Put `bin/` on your `PATH` (or link `factory-token` into `~/.local/bin`): the setup skill in step 6 runs it for you. `factory-token --status` shows what is saved and which repos have it. When the token is renewed, `factory-token --all` sets it on every factory repo again.

Your fork runs the factory on itself too (through `.github/workflows/self.yml`) and runs the sweeps, so give it the secrets as well:

```sh
bin/factory-token <you>/software-factory
```

Without `factory-token`, set the secrets with `gh secret set CLAUDE_CODE_OAUTH_TOKEN -R <you>/<repo>` and paste the value at the prompt.

### 5. Install the plugins

In Claude Code:

```sh
claude plugin marketplace add <you>/software-factory
claude plugin install software-factory@software-factory
claude plugin install mattpocock-skills@claude-plugins-official
```

The factory's skills wrap [Matt Pocock's skills](https://github.com/mattpocock/skills), and the setup in the next step needs both plugins. The runners on Actions install their own copies.

### 6. Connect each app repo

Open Claude Code in the app repo and run:

```
/setup-matt-pocock-skills
/software-factory:setup-software-factory
```

The first sets up the issue tracker (GitHub) and the triage labels with their default names: the factory matches `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human` and `wontfix` exactly. The second reads the repo's CI and check command, and drafts:

- `.github/workflows/factory.yml`, the **caller**: one file that forwards the repo's events to the router in your fork. It never needs to change when the factory does;
- `.github/factory-setup.sh`, if the checks need something on the runner, such as a database (the runner already has uv and Node 22);
- a check command in the repo's `CLAUDE.md`, which is the one the agents run;
- for a repo with a web UI, the before/after screenshot setup (see [`agents/screenshots.md`](agents/screenshots.md));
- the factory's own labels: `agent-working`, `needs-grilling` and `later`.

It shows you the draft and waits for your confirmation. Then it opens a PR, sets the secrets with `factory-token`, and ends with a checklist of what is left to you. Merge the PR.

### 7. Run it

1. Open an issue on the app repo yourself: something small with a clear outcome, such as a bug with steps to reproduce.
2. Label it `needs-triage`. Within a few minutes the triage agent comments with one of these:
   - a brief, and `ready-for-agent`: implement starts in the same run, and a PR follows;
   - numbered questions, and `needs-info`: answer in a comment, and triage runs again;
   - a suggestion to close it, or to plan it as more than one PR, and `ready-for-human`.
3. Review the PR as you would a colleague's. To change something, comment or submit a review: the steward answers each point and pushes the fixes.
4. Merge it yourself. The factory never merges.

To skip triage on an issue you've already thought through, label it `ready-for-agent` instead.

### If nothing happens

| What you see | Likely cause |
|---|---|
| No run starts on the app repo's **Actions** tab | The caller isn't on the default branch yet (merge the setup PR), or someone other than the repo owner opened the issue or added the label. |
| The run fails at "Set up job" with a workflow-not-found error | The caller still names `jprevc/software-factory` instead of your fork, or the fork is private. |
| The run fails at the Claude step with an authentication error | `CLAUDE_CODE_OAUTH_TOKEN` is missing or expired: run `claude setup-token`, then `factory-token --store` and `factory-token --all`. |
| The PR opens but CI never runs on it | Neither the Claude GitHub App nor the factory's app is installed on the repo, so the PR was pushed with the workflow's own token, which starts no CI. |
| The steward doesn't wake on a red CI run | The CI workflow names in the caller's `workflow_run` list don't match the repo's CI `name:`. |
| An issue keeps `ready-for-agent` and gets a "waiting on" comment | It has an open issue in its GitHub "blocked by" links. It starts when the blocker closes. |

Each run posts its log link as a comment on the issue or PR. To debug the implement skill on your own machine instead, use [`bin/factory-dispatch`](how-it-works.md#running-locally).

## Stage 2: the board

Loops 2–5 file incidents, retros, weekly reports and security findings. These must not appear on public repos, so they go on a private repo of yours: the **board**.

1. Create a private repo, for example `<you>/factory-board`, with a README so it has a default branch.
2. Create its labels: `incident`, `retro`, `report` and `security`.
3. Give it the secrets: `bin/factory-token <you>/factory-board`.
4. Add the board's caller as `.github/workflows/factory.yml`. It runs `board.yml` from your fork on each labelled issue and on your comments on incidents, and the security sweep every day:

   ```yaml
   name: factory

   on:
     issues:
       types: [labeled]
     issue_comment:
       types: [created]
     schedule:
       - cron: "0 4 * * *"
     workflow_dispatch:
       inputs:
         repo:
           description: "Security-sweep only this app repo (owner/name). Empty: today's repo in the rotation."
           type: string
           default: ""

   jobs:
     board:
       if: >-
         (github.event_name == 'issues' && contains(fromJSON('["incident", "report", "retro"]'), github.event.label.name))
         || (github.event_name == 'issue_comment' && contains(github.event.issue.labels.*.name, 'incident')
             && github.event.comment.user.login == github.repository_owner)
       uses: <you>/software-factory/.github/workflows/board.yml@main
       secrets:
         CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
         FACTORY_APP_ID: ${{ secrets.FACTORY_APP_ID }}
         FACTORY_APP_KEY: ${{ secrets.FACTORY_APP_KEY }}
       permissions:
         contents: read
         issues: write

     security-sweep:
       if: github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'
       uses: <you>/software-factory/.github/workflows/security-sweep.yml@main
       with:
         repo: ${{ inputs.repo || '' }}
       secrets:
         CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
         FACTORY_APP_ID: ${{ secrets.FACTORY_APP_ID }}
         FACTORY_APP_KEY: ${{ secrets.FACTORY_APP_KEY }}
       permissions:
         contents: read
   ```

5. If one of your apps spans more than one repo (such as an app and its plugin), list them in an `apps.json` at the board's root, so a fix can land in whichever repo the bug is in. See [loop 2](how-it-works.md#loop-2-production--incident--pr-and-merge--deploy).

To try it, open an issue on the board describing a bug in one of your app repos, and label it `app:<repo name>` and then `incident`. Triage runs against that repo, and if it reproduces the bug, a fix PR opens there.

## Stage 3: the host

The host is an always-on Linux machine: it watches production, deploys what you merge, files retros and weekly reports, and serves the dashboard. Everything runs as **systemd user units**, so it needs no root after the first setup.

### What the host needs

- Linux with systemd, and `loginctl enable-linger $USER`, so your user units run while you're logged out.
- `git`, `python3`, `jq`, `curl`, and [`uv`](https://docs.astral.sh/uv/) in `~/.local/bin`.
- Docker, if the relay should watch your apps' containers.
- The fork cloned at `~/Documents/git/software-factory`, the path the units expect.
- Optional: [GlitchTip](https://glitchtip.com), or another Sentry-compatible API, for your apps' errors; and an `ntfy` script at `~/.local/bin/notify-ntfy.sh` taking `<title> <message> <priority>`, for alerts (for example to [ntfy.sh](https://ntfy.sh)). The host runs without them, and leaves out what they would add.

### Configure it

Everything the host reads lives in `~/.config/factory-relay/`, mode 600:

| File | What it holds |
|---|---|
| `apps.json` | Your board and your apps. Start from [`host/apps.example.json`](../host/apps.example.json). Each app has its `repo`, and optionally its `glitchtip_project`, `containers`, `health_url`, and a `deploy` script with its `checkout` and `branch`. An app with only `repo` is collected for the dashboard and left alone otherwise. |
| `app.json` | `{"app_id": <App ID>, "owner": "<you>"}`: the host's GitHub token comes from the factory's app (`host/factory-github-token`). |
| `app-key.pem` | The app's private key from stage 1. |
| `glitchtip-token` | A GlitchTip API token, if you use GlitchTip. |

A `deploy` script is yours to write, one per app. Autodeploy runs it after each merge you made, once every check on the new commits is green, with `FACTORY_DEPLOY_SHAS="<repo>=<sha> ..."` naming the exact commits to deploy. It should back up the app's data, build, switch over, and exit non-zero (after rolling back) if the app doesn't come up. Autodeploy never deploys a commit that didn't reach the default branch through a PR you merged.

### Install the services

`deploy-factory-host` installs every host script into `~/.local/bin` and every unit into `~/.config/systemd/user`. Once it is set up, autodeploy re-runs it after each merge to your fork, so the host always runs what you reviewed.

```sh
cd ~/Documents/git/software-factory
install -m 755 host/deploy-factory-host ~/.local/bin/
# add the "factory-host" entry from host/apps.example.json to apps.json, then:
deploy-factory-host
systemctl --user enable --now factory-relay.timer factory-autodeploy.timer factory-report.timer
```

- `factory-relay` (every 5 minutes) files incidents and retros on the board. Run `factory-relay --dry-run` first: it prints what it would file and changes nothing.
- `factory-autodeploy` (every 5 minutes) deploys green merges.
- `factory-failed@.service` alerts through `notify-ntfy.sh` when the relay, autodeploy or report unit fails: one alert per unit, a reminder every 6 hours (`FACTORY_FAILED_WINDOW_HOURS`) while it keeps failing. Deploy installs it and the three services start it through `OnFailure=`, so enable nothing by hand. It also files an incident on the board (`incident` + `app:software-factory`, the `factory-host` entry's labels) with the masked journal lines, using `factory-github-token` and `apps.json`: one per unit + error, at most 6 a day. If filing fails (expired key, no network), the ntfy alert says so.
- `factory-report` (Mondays at 07:00) files the weekly report. `factory-report weekly --dry-run` prints it without filing.

Then the dashboard, and optionally its live updates by webhook:

- the dashboard: [`dashboard/README.md`](../dashboard/README.md#install-on-bosgame);
- the webhook receiver for live updates, the only part reachable from the internet: [`host/README.md`](../host/README.md).

### Names to change

A few names still come from the original host, `bosgame`:

- the dashboard redirects every other host name to `bosgame:8600` (`CANONICAL_HOST` in `dashboard/factory_dashboard/settings.py`): change it to your host's name and port, or browse it under that name with an `/etc/hosts` entry;
- `systemd/factory-sessions.service`, an optional desktop timer, sends your Claude Code session numbers to the host over `ssh bosgame` for the weekly report;
- `.factory/shots.toml` names the same host for the dashboard's screenshots;
- `FACTORY_REPO` in `dashboard/core/local.py` names the factory repo, which the dashboard treats apart from your apps.

## Stage 4: sweeps

The daily sweep runs from your fork's own Actions (`.github/workflows/sweep.yml`, every day at 03:00 UTC). It needs:

- the factory's app installed on your app repos, since that is how it finds them;
- the three secrets on your fork (stage 1, step 4).

[`config/sweep.json`](../config/sweep.json) sets how many undecided pitches a repo may have (`cap`), the usage level above which sweeps skip their turn (`usage_threshold`, in percent), and repos to leave out (`skip`). To try it at once, run **factory-sweep** from the fork's Actions tab with one repo.

The security sweep runs from the board's caller (stage 2), so its logs stay private.

## Repos owned by an organization

`github.repository_owner` is the organization on such a repo, so the factory would ignore everyone. In the repo's `.github/workflows/factory.yml`, name the humans it obeys:

```yaml
jobs:
  factory:
    uses: <you>/software-factory/.github/workflows/factory.yml@main
    with:
      allowed_actors: "alice,bob"
    secrets:
      # ...as before
```

- The value is comma-separated logins. A space after a comma is fine, and case doesn't matter. Empty or unset means the repo owner, as on a personal account.
- Only those logins (and the factory's own app, `<org>-factory`, which you create under the organization) start runs or reach an agent: their issues, comments, reviews and PRs. The organization's name, other members and strangers on a public repo are ignored, so list only people you trust with the agent's access to the repo.
- Organization secrets work: set `CLAUDE_CODE_OAUTH_TOKEN`, `FACTORY_APP_ID` and `FACTORY_APP_KEY` once as organization secrets and every repo that is allowed to see them gets them. `bin/factory-token` sets repo secrets and isn't needed then.
- The board, the sweeps and the dashboard still run for the account that owns this fork.

## Billing

On Actions, runs use the `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, so they count against your subscription's usage limits like your own sessions do. Never set `ANTHROPIC_API_KEY` as a secret or in your shell: runs would then bill the API instead. The dollar figures in logs and on the dashboard are Claude Code's estimate of what the tokens would cost at API prices. Each run's budget only stops a runaway run, and nothing is charged.
