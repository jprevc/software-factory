# Setting up the software factory

This guide sets up the factory for your own GitHub repos, one stage at a time. **Where it runs.** The Owner's factory runs its routes on the local executor on the host (stage 3; [`host/README.md`](../host/README.md), and `host/factory-onboard OWNER/REPO` for a repo). Stage 1 as written wires the hosted path, GitHub Actions through a Caller in each repo. That path is the one an Adopter without a host starts with, and the one a [restore](restoring-and-pausing.md) falls back on. On the Owner's repos its routes are retired: they only run for a route not listed in `FACTORY_LOCAL_ROUTES`. Each stage works without the ones after it, so you can stop after any of them.

| Stage | Gives you | Needs |
|---|---|---|
| [1. Issues become PRs](#stage-1-issues-become-prs) | Loop 1: triage, implement and the steward, on every repo you connect (hosted on Actions; local once the host in stage 3 runs the routes) | GitHub and a Claude subscription |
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

`~/Documents/git/software-factory` is where the host's systemd units in stage 3 expect the clone unless `FACTORY_CHECKOUT` in `host.env` says otherwise. Anywhere works for stage 1.

Running from your own fork, rather than calling this repo's `main`, also means a change upstream reaches your repos only when you merge it into your fork.

### 2. Install the Claude GitHub App

Install [the Claude GitHub App](https://github.com/apps/claude) on your account, with **Repository access** set to "All repositories", or with your app repos and your fork selected. The agents push with it when the factory's own app (next step) isn't set up, so that GitHub starts CI on their PRs.

### 3. Create the factory's GitHub App (recommended)

Stage 1 works without it. With it, the agents push as `<app-name>[bot]`, the factory keeps its PRs up to date with the default branch, and stages 2–4 need it.

1. Run `bin/factory-token --create-app` in a terminal of your own. It opens GitHub in your browser with the app already filled in: click **Create GitHub App**. It is named `<you>-factory`, has the webhook off (the dashboard's live updates use one later; see [`host/README.md`](../host/README.md)), can be installed only on your account, and has these repository permissions:
   - **Contents**, **Issues**, **Pull requests**: Read and write
   - **Actions**, **Checks**: Read
   - **Metadata**: Read (GitHub sets this)

   The workflows mint 1-hour tokens with only what each job needs, and never with the Workflows permission ([ADR 0014](adr/0014-agent-tokens-never-carry-workflows.md)). The command saves the App ID and private key in your keyring (the key never touches disk), so there is nothing to copy or download.
2. It then opens the app's install page: install it on your account with "All repositories". The sweeps find your app repos through this installation.

### 4. Save your secrets in your keyring

Each app repo needs up to three Actions secrets. [`bin/factory-token`](../bin/factory-token) keeps them in your desktop keyring and sets them on each repo, so you paste each one once. Run these in a terminal of your own, since `--store` asks for the value without showing it:

```sh
claude setup-token                                         # prints a long-lived token for your subscription
bin/factory-token --store                                  # paste it: saved as CLAUDE_CODE_OAUTH_TOKEN
```

The setup skill in step 6 finds `factory-token` in the plugin and runs it for you. To use it in a terminal as above without the repo's path, put `bin/` on your `PATH`, or use the plugin's copy at `~/.claude/plugins/cache/software-factory/software-factory/<version>/bin/factory-token`. `factory-token --status` shows what is saved and which repos have it. When the token is renewed, `factory-token --all` sets it on every factory repo again.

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

The factory's skills wrap [Matt Pocock's skills](https://github.com/mattpocock/skills), and the setup in the next step needs both plugins (it stops and tells you if the second is missing). The runners on Actions install their own copies.

### 6. Connect each app repo

Open Claude Code in the app repo and run:

```
/software-factory:setup-software-factory
```

It checks that `mattpocock-skills` is installed, then reads the repo's CI and check command, and drafts:

- the issue tracker docs (GitHub Issues) and the triage labels with their default names, when the repo has none: the factory matches `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human` and `wontfix` exactly. (`GLOSSARY.md` and `docs/adr/` stay with Matt Pocock's `/setup-matt-pocock-skills`, which you can run any time);
- `.github/workflows/factory.yml`, the **caller**: one file that forwards the repo's events to the router in your fork. It never needs to change when the factory does;
- `.github/factory-setup.sh`, if the checks need something on the runner, such as a database (the runner already has uv and Node 22);
- a check command in the repo's `CLAUDE.md`, which is the one the agents run;
- for a repo with a web UI, the before/after screenshot setup (see [`agents/screenshots.md`](agents/screenshots.md));
- the labels: the five triage labels, and the factory's own `agent-working`, `needs-grilling` and `later`.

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

Run `bin/factory-doctor <owner/repo>` first: it checks the caller, secrets, labels, CI names and apps below, and prints the fix for each failure.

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

Run, in a terminal where `gh` is logged in and `bin/factory-token --store` has saved your secrets (stage 1, step 4):

```sh
bin/factory-board init                 # <you>/factory-board, calling your fork's board.yml and security-sweep.yml from main
bin/factory-board init me/my-board --factory me/software-factory   # or name them
```

It creates the private repo (with a README), the labels `incident`, `retro`, `report` and `security`, and the caller `.github/workflows/factory.yml`, which runs `board.yml` from your fork on each labelled issue and on your comments on incidents, and the security sweep every day. It sets the secrets with `factory-token`. It prints one line per step: created, repaired or already fine. Run it again any time to repair the board: it refuses a public repo, leaves existing labels alone, and rewrites the caller only when it differs from the template in [`bin/factory-board`](../bin/factory-board).

Optionally, if one of your apps spans more than one repo (such as an app and its plugin), list them in an `apps.json` at the board's root, so a fix can land in whichever repo the bug is in. See [loop 2](how-it-works.md#loop-2-production--incident--pr-and-merge--deploy).

To try it, open an issue on the board describing a bug in one of your app repos, and label it `app:<repo name>` and then `incident`. Triage runs against that repo, and if it reproduces the bug, a fix PR opens there.

## Stage 3: the host

The host is an always-on Linux machine: it watches production, deploys what you merge, files retros and weekly reports, and serves the dashboard. Everything runs as **systemd user units**, so it needs no root after the first setup.

### What the host needs

- Linux with systemd, and `loginctl enable-linger $USER`, so your user units run while you're logged out.
- `git`, `python3`, `jq`, `curl`, and [`uv`](https://docs.astral.sh/uv/) in `~/.local/bin`.
- Docker, if the relay should watch your apps' containers.
- The fork cloned at `~/Documents/git/software-factory`, the path the units expect by default (`FACTORY_CHECKOUT` in `host.env` changes it).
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

### Set these in host.env

Everything that names your host lives in one file, `~/.config/factory-relay/host.env`, so no tracked file needs editing and autodeploy has nothing to overwrite. `deploy-factory-host` creates it with the original host's values if it is missing and never overwrites it. Plain `KEY=value` lines, absolute paths (systemd doesn't expand `~`):

| Variable | Default | What it is |
| --- | --- | --- |
| `FACTORY_CANONICAL_HOST` | `bosgame:8600` | the only host name the dashboard answers to; any other is redirected there. Behind `tailscale serve` set it to the name Serve answers on (`<host>.<tailnet>.ts.net`, plus `:<port>` if not 443): otherwise a request through Serve is redirected to `:8600` directly and refused there with `403` |
| `FACTORY_OWNER_LOGIN` | none | the Owner's Tailscale login (e.g. `you@example.com`). The dashboard lets in only a request from a trusted proxy that carries this login in `Tailscale-User-Login`, as `tailscale serve` sets it, and answers `403` with no body to everyone else. Unset, nobody gets in. Put the dashboard behind `tailscale serve` and unset this only by leaving the dashboard down. Serve it on HTTPS only (`tailscale serve --bg --https=443 http://127.0.0.1:8600`): a plain `--http=8600` entry takes the dashboard's own port on the tailnet address, so the next restart fails with `Address already in use` and Serve answers `502` |
| `FACTORY_TRUSTED_PROXIES` | `127.0.0.1,::1` | the peer addresses allowed to vouch for that login; a request from any other address is refused whatever headers it sends, so a direct request to :8600 cannot pose as the Owner. `/healthz` and, from loopback only, the host's own `/api/report` read need no login. The signed Ping receiver is a separate service and is not behind this gate (ADR 0013) |
| `FACTORY_CHECKOUT` | `$HOME/Documents/git/software-factory` | where the host's clone lives; the units and deploy scripts run from it |
| `FACTORY_SSH_HOST` | `bosgame` | what `systemd/factory-sessions.service` (the optional desktop timer) sends your Claude Code session numbers to |
| `FACTORY_REPO` | `jprevc/software-factory` | the factory repo, which the dashboard treats apart from your apps |
| `FACTORY_NOTIFY_URL` / `FACTORY_NOTIFY_URL_FILE` | none | the one outside channel: an [ntfy](https://ntfy.sh)-style URL the dashboard POSTs to. The URL is a secret, so prefer `_FILE` (a path holding it). Unset, Now → Needs you still fills but nothing is sent |

Run `manage.py inbox` (it refreshes Now → Needs you, then sends) from a one-minute timer on the host so a serious concern reaches you with the dashboard closed. It sends a message only for a failure that needs you, an incident open over an hour, or a serious security concern (immediately), once per material change. The message names the kind and the issue and nothing else: no title, summary or evidence. Trouble with collection is a dashboard warning and is never sent.

Edit the file, then `systemctl --user restart factory-dashboard`. The desktop's `factory-sessions.service` reads its own `~/.config/factory-relay/host.env` for `FACTORY_SSH_HOST` and `FACTORY_CHECKOUT` (default `~/git/software-factory`); create it by hand there.

### Interactive sessions register and claim work

Install the plugin where you run Claude (`claude plugin install software-factory@software-factory`). Its hooks run `bin/factory-session` at session start, on activity (at most once a minute; it renews the session's claims) and at session end. They register the provider, repo, directory and model, never transcript content, and keep the session's credential in a mode-600 file under `~/.local/state/factory-sessions` (`FACTORY_SESSION_DIR`), outside every repo. Codex has no hooks: the `factory-session` skill tells it to run the same `factory-session register|activity|end` commands. Before implementing an issue the skill runs `factory-session claim <id> implementation '#<n>'`; a refused claim exits 1 and names the holder, and the session stops. On any other machine, such as your laptop, `factory-session` runs the same command on `FACTORY_SSH_HOST` (from the environment or `~/.config/factory-relay/host.env`, default `bosgame`) over ssh in batch mode, as `factory-sessions.service` does; the credential goes on ssh's stdin, never in an argument, so that host needs only your ssh key. When that host can't be reached, or with `FACTORY_SESSIONS=off`, every hook does nothing, prints nothing and exits 0. `scripts/test-session-hooks` (part of `scripts/check`) covers this with a stubbed `session` command.

## Stage 4: sweeps

The daily pitch sweep runs on the factory host: the scheduler's Sweep Task (`factory-scheduler.service`, `factory-execute sweep`) visits each App repo in `run-targets` and reports each run as `sweep:<hour>`.

[`config/sweep.json`](../config/sweep.json) sets how many undecided pitches a repo may have (`cap`), the usage level above which sweeps skip their turn (`usage_threshold`, in percent), and repos to leave out (`skip`).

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

On the local executor, runs use the host's own Claude login, a subscription. On Actions, runs use the `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, so they count against your subscription's usage limits like your own sessions do. Never set `ANTHROPIC_API_KEY` as a secret or in your shell: runs would then bill the API instead. The dollar figures in logs and on the dashboard are Claude Code's estimate of what the tokens would cost at API prices. Each run's budget only stops a runaway run, and nothing is charged.
