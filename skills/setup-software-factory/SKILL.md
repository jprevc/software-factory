---
name: setup-software-factory
description: "Connect this repo to the software factory, so its ready-for-agent issues come back as PRs. Run once, after setup-matt-pocock-skills."
disable-model-invocation: true
---

# Setup the software factory

The factory's loop 1 runs on GitHub Actions. When the repo owner labels one of their own issues `needs-triage`, the shared `triage.yml` checks it and writes an agent brief. When they label one `ready-for-agent`, the shared workflow `jprevc/software-factory/.github/workflows/implement.yml` runs `factory-implement` on a disposable runner and opens a PR. The shared `steward.yml` then keeps that PR mergeable and answers the owner's reviews until they merge it. This skill wires one repo to all three:

- `.github/workflows/factory.yml`: the caller, copied from `factory.yml` in this skill's directory, **verbatim** except for `CI_WORKFLOW_NAME`. It forwards the repo's events to the factory's router (`.github/workflows/factory.yml` in the factory repo) and never needs to change. In jprevc/software-factory itself, that path is the router, so the copy there is `.github/workflows/self.yml`;
- `.github/factory-setup.sh`, only when the repo's checks need something the shared workflow doesn't already provide (it provides uv and Node 22);
- a check command named in `CLAUDE.md`, because `factory-implement` runs the one it finds there;
- for a repo with a web UI, the screenshot shims and adapter (see step 3);
- the labels the factory moves issues through.

Explore, present a draft, confirm with the user, then write. The user handles the secrets: the subscription token, and the factory app's ID and key. Never ask for them or read them. The one way you set them is `factory-token`, which moves every secret saved in the user's keyring to the repo without showing it to you.

## 1. Explore

Read; change nothing yet.

- **Prerequisite.** `CLAUDE.md` (or `AGENTS.md`) has an `## Agent skills` section, and `docs/agents/issue-tracker.md` says GitHub. If either is missing, stop and tell the user to run `/setup-matt-pocock-skills` first.
- **Label names.** `docs/agents/triage-labels.md` must map every role to its default name (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`), because the shared workflow matches those exact strings. If the repo uses other names, stop and say so: the factory doesn't support renamed labels yet.
- **Repo.** `gh repo view --json nameWithOwner,visibility,defaultBranchRef`. On a private repo, Actions minutes count against the owner's plan; mention it.
- **Earlier setup.** If `.github/workflows/factory.yml` or `.github/factory-setup.sh` already exists, this run updates them. Diff them against what you would write.
- **CI workflow names.** The `name:` of each workflow that runs the repo's checks on a push or PR. They replace `CI_WORKFLOW_NAME` in `factory.yml`, so the steward wakes when they fail.
- **What the checks need.** Read every workflow in `.github/workflows/`, plus the check command or script the repo's `CLAUDE.md` and README name. List the job's services (databases, queues), language setup beyond uv and Node 22, dependency installs, and browsers for screenshot or e2e scripts. If the repo already has a local way to start a service, such as a `compose.test.yaml`, use it rather than copying the CI service block.
- **Check command.** Does `CLAUDE.md` name the command or commands that run the repo's checks, plus a fast one for iterating? Note what is missing.
- **Labels.** `gh label list --limit 200`: which of the five triage labels and the factory's own (`agent-working`, `needs-grilling`, `later`) already exist.
- **Secret.** `gh secret list`: is `CLAUDE_CODE_OAUTH_TOKEN` set?
- **Conventions.** The owner's rules for every repo of a kind, kept by loop 3 in the factory repo's `conventions/` (the repo `factory.yml`'s `uses:` names). Read them from its default branch, which is newer than this plugin's copy: `gh api repos/<factory repo>/contents/conventions/<file> -H "Accept: application/vnd.github.raw"`, starting from the listing of `conventions`. For each file whose first line fits this repo, list the entries the repo doesn't follow yet: a **check** missing from its configuration, a **standard** missing from its `CODING_STANDARDS.md`.

## 2. Draft and confirm

Show the user, in one message:

- the findings: prerequisite met, labels present and missing, secret present or missing, and the CI workflow names the steward will watch;
- `.github/factory-setup.sh` in full, or "not needed". It is bash with `set -euo pipefail`, starts each service and waits until it is ready (`pg_isready`, a health endpoint), and installs dependencies and browsers;
- the `### Checks` section for `CLAUDE.md`, if a check command is missing. It names what CI runs and a faster single-file command for iterating, taken from the workflows you read;
- the conventions this repo doesn't follow yet, one line each, and where they go: into this PR when the repo's check command would still pass with them (a new or small repo), otherwise into one `needs-triage` issue, "Adopt the factory's conventions", which loop 1 takes from there.

Let them edit before you write.

## 3. Write

1. `git fetch`, then create branch `software-factory` from the default branch on `origin`, in a worktree if the repo's `CLAUDE.md` says to work in worktrees.
2. Copy `factory.yml` from this skill's directory to `.github/workflows/factory.yml`, verbatim except for `CI_WORKFLOW_NAME`, which becomes the list of CI workflow names. Write `.github/factory-setup.sh` if agreed, and make it executable. Add the `CLAUDE.md` section if agreed.
3. **Screenshots**, only when the repo has a web UI. Copy `scripts/compare` and `scripts/publish-shots` from the factory repo's `main` verbatim (they are shims that `exec` the shared `factory-shots` tool, `uvx --from "git+https://github.com/jprevc/software-factory#subdirectory=tools"`), and make them executable. Write the adapter skeleton `.factory/shots.toml` for the repo: `serve` (a command that starts the app on `{port}` with a throwaway `{db}` and seeds demo data itself, usually a new `scripts/demo-server`), `health` (a path answering 200 once up), `host` only if the app answers to one host:port, and `[pages]` with a name and path for each page that matters. Add a `Screenshots` entry to `CLAUDE.md`'s `## Agent skills` pointing at a short `docs/agents/screenshots.md` that says: run `scripts/compare <n> <out-dir>`, publish with `scripts/publish-shots`, and a new page goes in `.factory/shots.toml`.
4. Create the missing labels with `gh label create`. For `agent-working`, use color `FBCA04` and the description "A factory agent is working on this". For `needs-grilling`: `D93F0B`, "Decisions to settle in a live grilling session: run /triage". For `later`: `C5DEF5`, "Parked on purpose: not now".
5. **Conventions**, as agreed. In this PR: copy each check's configuration from its entry's **How**, wire it into the check command and CI, add each standard's text to `CODING_STANDARDS.md` (create it if missing), and run the check command until it passes. As an issue: one `needs-triage` issue holding each entry in full, with the triage agent brief's acceptance criteria that the check command passes on the whole repo.
6. If a secret is missing (`CLAUDE_CODE_OAUTH_TOKEN`, `FACTORY_APP_ID`, `FACTORY_APP_KEY`) and `command -v factory-token` finds the command (it is the factory repo's `bin/factory-token`), run `factory-token <owner>/<repo>`. When it says no token is saved, or isn't installed, the Token item stays ⬜.
7. **Dashboard.** The dashboard collects only the repos in `apps.json` on the factory host (`~/.config/factory-relay/apps.json`, on bosgame), so a repo missing there never shows on it. If `ssh bosgame true` works and no app in that file has this repo as its `repo` or in its `repos`, back the file up beside itself (`apps.json.bak-<timestamp>`) and append `{"name": "<repo name>", "repo": "<owner>/<repo>"}` to `apps` with `jq`. Add nothing else: with no `deploy`, `health_url` or `containers`, autodeploy and the relay leave the entry alone. A repo that is part of an existing app goes in that app's `repos` instead; ask the user which. The next minute's collect picks it up. If `ssh` fails, the On the dashboard item stays ⬜.
8. Commit, push and open the PR. Write its body with the Skill tool's `pr` skill. Under a `## Before merging` heading, put the user's remaining steps from **Hand over** below.

## 4. Hand over

End with this checklist. Mark each item ✅ if exploration showed it is done, or ⬜ if it is still to do:

- ⬜/✅ **Token.** With `factory-token`: the user runs `! claude setup-token`, then `factory-token --store` in a terminal of their own (it asks for the token, hidden), then `! factory-token <owner>/<repo>`. The token stays in the keyring, so the next repo needs only the last command, and a renewed token goes to every repo with `factory-token --all`. Without `factory-token`: `! gh secret set CLAUDE_CODE_OAUTH_TOKEN -R <owner>/<repo>`, pasting the token at the `gh` prompt.
- ⬜/✅ **App secrets.** `FACTORY_APP_ID` and `FACTORY_APP_KEY`, so the agents push as the factory's app, which may change `.github/workflows/`, and the factory updates its PRs when the default branch moves (`update.yml`). Without them, workflow changes are left to the user, and a repo that requires up-to-date branches needs **Update branch** by hand. `factory-token` sets them once the user has saved them (`factory-token --store FACTORY_APP_ID`, and `factory-token --store FACTORY_APP_KEY < key.pem`).
- ⬜ **Claude GitHub App.** Installed on this repo at https://github.com/apps/claude. Without it, the factory's PRs are opened with the workflow's own token, and GitHub doesn't start CI for them. Already done when its **Repository access** at https://github.com/settings/installations is "All repositories"; otherwise add this repo there. You can't check this from here, so leave it ⬜ and say so.
- ⬜ **Dashboard app.** Installed on this repo, so the Config tab's Model setting reaches it. Without it, the repo keeps the account's default model and the Config tab doesn't list it. Already done when the app's **Repository access** at https://github.com/settings/installations is "All repositories"; otherwise add this repo there. You can't check this from here, so leave it ⬜ and say so.
- ⬜/✅ **On the dashboard.** The repo is in `apps.json` on bosgame (step 7). Otherwise, on bosgame, add `{"name": "<repo name>", "repo": "<owner>/<repo>"}` to `apps` in `~/.config/factory-relay/apps.json`: without it the dashboard never shows the repo.
- ⬜ **Merge the PR.** Give its URL.
- ✅/— **Conventions.** Which went into the PR and the URL of the adoption issue, or "none apply".
- ⬜ **First run.** The user labels a small issue they opened themselves `ready-for-agent`. The run's link appears as a comment on the issue.

Once the PR is merged, if `command -v factory-doctor` finds the command (the factory repo's `bin/factory-doctor`), run `factory-doctor <owner>/<repo>` and give the user any FAIL lines as the fixes still to do.

The skill is done when the PR is open, every label exists, and the checklist is printed.
