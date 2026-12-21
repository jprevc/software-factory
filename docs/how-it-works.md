# How the software factory works

The reference for each loop: what starts it, what runs, which labels move, and where the limits are. The factory's routes (triage, implement, the steward, branch updates, the pitch sweep, the Board's audit and retro) run on the **local executor** on the factory host, not on GitHub Actions. The hosted workflows in `.github/workflows/` are the retired path: each route is skipped for any repo whose `FACTORY_LOCAL_ROUTES` lists it, which is every route on every App repo now. They stay until the Owner approves their removal ([`agents/retired-workflows.md`](agents/retired-workflows.md)), and are what [restoring](restoring-and-pausing.md) falls back on. Where a section below names a workflow, read it as the old hosted mechanism; the local executor does the same work from the same skills. [`retirement.md`](retirement.md) lists each hosted job and what replaced it. For what the factory is and how to set it up, start with the [README](../README.md). Terms are defined in [`GLOSSARY.md`](../GLOSSARY.md), and the reasons behind the design are in [`adr/`](adr/).

```
LOOP 1  wayfinder / prototype (human) ─► ready-for-agent issues
        or your own issue ─► needs-triage ─► factory-triage-issue ─► brief ─► implement starts
        factory-dispatch ─► factory-implement (headless, own worktree) ─► PR
        review / comment / red CI / conflict ─► factory-steward ─► push or reply
        human reviews on GitHub (review-conventions.md) and merges
LOOP 2  GlitchTip errors / restarts ─► factory-relay ─► private board issue ─► factory-triage
        ─► red test ─► factory-implement ─► PR   (or ready-for-human with the diagnosis)
        merged ─► CI green on the default branch ─► factory-autodeploy
LOOP 3  a closed PR's `factory:` comments ─► factory-relay ─► retro on the board ─► factory-retro
        ─► needs-triage issue per repo (checks, CODING_STANDARDS.md) + conventions/ PR here
LOOP 4  factory-report (weekly) ─► report on the board ─► factory-audit ─► PR to this repo
        + suggestions for your own sessions on the report
LOOP 5  sweep (daily, under a cap) ─► factory-sweep ─► Pitch issues ─► you approve, park or decline
        security sweep (weekly, private) ─► security finding on the board
```

## Loop 1: ticket → PR

Label one of **your own** issues `ready-for-agent`. The local executor (woken by a signed event, or by its 10-minute poll if the event is missed) picks it up on the factory host, in an isolated container, and opens a PR (its body starts with a short **Problem**: what was wrong, in plain words, and what changes; then Matt Pocock's `pr` template), or puts questions on the issue, or hands it back to you. Your own machine need not be on; the factory host does.

### Triage first: `needs-triage`

An issue written in the moment is a hypothesis. Label it `needs-triage` instead, and the executor's `triage` route runs `skills/factory-triage-issue` on it (hosted: `.github/workflows/triage.yml`). The agent checks whether it is still a problem (the code, commits since the issue, the repo's closed issues and merged PRs), reproduces a bug with a red test, and compares the cause with the fix you proposed. It answers with one comment, and the issue leaves `needs-triage`:

- **Ready for an agent**: an agent brief (current and desired behaviour, interfaces, acceptance criteria, out of scope) and `ready-for-agent`, and implement starts in the same run, building from the brief and the red test (on `agent/<n>`, if any). Your review of the PR is the gate. Triage gives this verdict only when the code or the repo's docs settle every open decision.
- **Ready, but more than one PR**: the brief as far as it goes, and `ready-for-human`. You decide: `/wayfinder` to plan it, `later` to park it, or `ready-for-agent` to start it anyway.
- **Questions for you**: numbered questions with recommended answers, and `needs-info`. Your comment runs triage again with your answers. A comment on a brief or a close suggestion does too: triage answers it and revises.
- **Grill this first**: the decisions depend on each other, or the direction or a domain term is open, so comments won't settle them. An agenda (the open decisions in order, each with a recommended answer) and `needs-grilling`, a label triage creates the first time. You run `/triage #<n>` in a live session: it grills you, writes the brief and moves the issue to `ready-for-agent`.
- **Suggest closing**: the evidence that it is solved, a duplicate or not a problem, and `ready-for-human`. You close it.

**Parking:** label an issue `later` to keep it open but out of the way. Triage and implement ignore your comments on it, the dashboard leaves it out, and Matt Pocock's `/triage` doesn't list it as untriaged. Adding `needs-triage` or `ready-for-agent` picks it up again and removes `later`; triage then re-checks it against the code as it is by then. Triage never parks an issue itself.

Its `ready` verdict is the go-ahead, as your `ready-for-agent` label is; the router starts implement after triage in the same run, because a label set with the workflow's token starts no workflow. To read a brief before anything starts, use Matt Pocock's `/triage` in a live session instead. The agent has no GitHub access in this run. The workflow gives it the issue and your recent issues and PRs (and the factory's) as files, then posts its comment, sets the labels and pushes the red test. To run it again, add `needs-triage` again.

- `skills/factory-implement`: the headless contract. It ends with a PR, with `needs-info` (questions on the issue) or with `ready-for-human` (stuck).
- `host/factory-execute` (`implement` route; hosted: `.github/workflows/implement.yml`): the executor. It:
  - claims the issue (`agent-working`) and branches `agent/<n>`;
  - runs the repo's `.github/factory-setup.sh`;
  - runs Claude with this plugin and mattpocock-skills;
  - sets the labels from the run's `FACTORY_RESULT` line;
  - uploads `factory-metrics-implement-<n>` (numbers only, for loop 4; `.github/actions/run-metrics`).
  
  What a run may never do (merge, close issues, push to main, read the environment, ask questions) is in its `settings` deny list.
- `skills/setup-software-factory`: wires an app repo to the factory (below).

**Blocked issues wait.** An issue with an open issue in its GitHub "blocked by" links (as `/to-tickets` and `/wayfinder` create them) keeps `ready-for-agent` and gets a "waiting on" comment instead of a run. After each push to the default branch, the router's `unblocked` job adds `ready-for-agent` again, as the factory's app, to every waiting issue whose blockers are all closed, which starts implement (without the app's secrets, you add it yourself). Triage links a blocker itself when the brief builds on an open issue. A blocker closed without a push to the default branch starts nothing: add `ready-for-agent` again.

Labels: `ready-for-agent` → `agent-working` → PR (both removed) | `needs-info` | `ready-for-human`. To retry, add `ready-for-agent` again: it clears `needs-info`, `needs-grilling` and `ready-for-human`.

Your comment on an issue waiting for you (`needs-info` or `ready-for-human`, not `later`) goes back to whichever agent spoke last: each run's claim comment carries a hidden `<!-- factory-triage -->` or `<!-- factory-implement -->` marker, and a `route` job in both workflows reads the latest one. Implement's questions and stuck reports are answered by implement; triage's briefs, questions and close suggestions by triage, which also answers on issues no factory run has touched yet.

Only issues opened by the repo owner run, because on a public repo anyone can open an issue and its text reaches the agent.

### The steward: it keeps a PR until merge

The executor's `steward` route (`host/factory-steward`; hosted: `.github/workflows/steward.yml`) runs `skills/factory-steward` on an open PR from a branch of the repo itself, never a fork's, that is either an Agent PR (`agent/*`, loop 1's and loop 2's alike) or your own PR, such as one a local session opened (ADR 0015). Bots' PRs, such as Dependabot's, are left alone. It runs when:

- you submit a review or comment on it;
- the repo's CI fails on its head commit;
- a push to the default branch leaves it conflicting.

Your draft PRs get rounds only from your own reviews and comments: CI and conflicts leave them to you.

A round handles everything open on the PR: unanswered comments and threads, red CI, a conflict. It pushes a fix (with the Claude app's token, so CI runs again) and replies where each item lives, or answers without a commit. It never merges, approves, rebases or force-pushes.

- A cheap `gate` job decides first, without an agent; most events end there.
- Only your own reviews and comments count. Comments starting with `factory:` are notes for loop 3, and the steward leaves them.
- CI and conflict rounds stop after 2 in a row with no word from you: the PR gets `ready-for-human` and a comment. So does a stuck round. Your next review or comment hands it back.
- Each round uploads `factory-metrics-steward-<pr>`.

## Loop 2: production → incident → PR, and merge → deploy

Incidents live on a **private board repo** (`jprevc/factory-board`), never on the public app repos. Only the fix (branch, commits, PR) is public.

**Host** (`host/`, installed into `~/.local/bin` and `~/.config/systemd/user` on bosgame by `deploy-factory-host`; config in `~/.config/factory-relay/apps.json`, from `host/apps.example.json`). Their GitHub token comes from `factory-github-token`, which mints one from the same app's key (`app.json` and `app-key.pem` beside `apps.json`):
- `factory-relay`, every 5 min:
  - **What it files.** An issue on the board, labelled `incident` and `app:<repo>`, for each new unresolved GlitchTip issue at level error or fatal, and for each container that restarted on its own.
  - **What an issue holds.** A scrubbed digest:
    - exception types;
    - messages, with emails, numbers and query strings masked;
    - in-app frames, counts and the release.

    - for an app with more than one repo (`repos` in `apps.json`), each repo's commit at the release;
    - for apps with `"log_excerpt": true` (listing-watch only), the container log from 30 min before the event, scrubbed line by line, repeats collapsed, at most 80 lines. Plugin frames count as the app's own through `frame_packages`.

    Variables, breadcrumbs and request data never leave the host, and neither do logs of apps without `log_excerpt` (pursegraph's can hold financial details).
  - **Regressions.** Closing a board issue resolves its GlitchTip issue. If the error returns more than 2 h later, it files a regression issue.
  - **Limits.** At most 2 issues per app per run and 6 a day. A failed attempt doesn't count.
  - **Downtime.** HTTP failures and stopped containers go to ntfy.
- `factory-autodeploy`, every 5 min. When an app's default branch, or that of a `deploy_also` repo (a plugin the deploy builds in), has moved and every check run on each changed commit is green, it checks that every first-parent commit since the last deploy is the merge commit of a PR the owner (`owner` in `app.json`) merged. A direct push or someone else's merge is not deployed, not retried, logged as `unreviewed` and sent as an urgent ntfy. Otherwise it runs the app's deploy script, with `FACTORY_DEPLOY_SHAS="<repo>=<sha> ..."` so the script deploys exactly those commits, under a lock and sends the result to ntfy. The relay skips its container checks while the lock is held. A red or failed commit is not retried; the next merge is. Pause: `touch ~/.config/factory-relay/autodeploy-paused[-<app>]`.
- `factory-failed`, started as `factory-failed@<unit>.service` by `OnFailure=` in the relay, autodeploy and report services. It files a board incident (labels `incident` and `app:software-factory`, as the relay gives the `factory-host` entry) with the unit's name and last journal lines, masked with the relay's own `scrub_line` (emails, numbers, query strings), so loop 2 triages it like any production error. The relay can't file it, because the relay may be the unit that failed. One incident per fingerprint (unit + exception type, else the last error line), at most 6 a day across units; a fingerprint counts once filed, so a failed filing is retried by the next failure. It also sends the name and journal lines to `notify-ntfy.sh` (if present), once per unit per 6 hours, with a reminder after that; filing doesn't depend on ntfy, and when filing fails the alert says so. It always exits 0. A template reached through `OnFailure=` is not enabled, so deploy installs it and nothing more is needed.
- `deploy-factory-host`, run by `factory-autodeploy` through the `factory-host` entry in `apps.json` after each green merge here. It installs every executable in `host/` (the host scripts load their siblings from beside themselves, so none is skipped) and every unit in `host/systemd/` from exactly the commit autodeploy vetted (`FACTORY_DEPLOY_SHAS`; `origin/main` when run by hand), writing only the files that differ, each by rename so a running script keeps its old copy, and runs `daemon-reload` when a unit changed. It never enables, starts or removes anything: it reports a new unit, to enable by hand. A host script that is never copied runs stale: the relay kept failing for a day on a fix that had merged. Bootstrap, once: `install -m 755 host/deploy-factory-host ~/.local/bin/`, add the `factory-host` entry from `host/apps.example.json` to `apps.json`, and run `deploy-factory-host`.
- `factory-dashboard`: the Django app in `dashboard/` (gunicorn on :8600, LAN/Tailscale only, since it shows private incident titles; see ADR 0013), a collect timer that runs `manage.py collect` every minute, deployed by `factory-autodeploy` through `host/deploy-factory-dashboard`, with `/api/report` for `factory-report`. Install steps: [`dashboard/README.md`](../dashboard/README.md#install-on-bosgame).
- Each app's deploy script (`deploy-<app>` on the host) backs up the data, builds, swaps and rolls back if the app doesn't answer within 90 s.

**Board** (`.github/workflows/board.yml`, called from the board's own `factory.yml`). Each job checks out the repos of the app named by the `app:` label: the board's `apps.json` lists them when there is more than one, such as listing-watch's private Spiders plugin. The main repo is the working directory and the others are under `.factory/<name>` (`.github/actions/board-checkout`); a fix goes in whichever repo the bug is in, with a PR in each repo it touches:
- `triage` runs `skills/factory-triage`. A reproduced incident gets a red test on `agent/incident-<n>` in the app repo and a ticket comment on the board. Otherwise the incident gets `ready-for-human` and the diagnosis.
- `implement` runs `skills/factory-implement` on that branch and opens the PR, with `Closes jprevc/factory-board#<n>`.

The agent has no GitHub access in these runs. It only commits, and writes its comment and PR text to files in `$FACTORY_BOARD`. `.github/actions/board-publish` then pushes, opens the PRs and posts the comment, with a 1-hour token of the factory's own GitHub App (the board's `FACTORY_APP_ID` and `FACTORY_APP_KEY` secrets), minted per job and limited to the incident's repos. The app is installed on all the owner's repos, so a new app repo needs no token change: only an entry in the board's `apps.json` if it has more than one repo. PRs and relay-filed incidents show as `<app>[bot]`. The clones get the token as a request header only, so it is in no repo's config. The agent's step never has that token, or any other: `board.yml` and `triage.yml` set `GH_TOKEN` only on the steps that call `gh`, never on the workflow or job. What runs with a token after the agent (`scripts/board-push` and the audit checker) is copied into a read-only dir before the agent starts, and `board-push` fetches the agent's commits by path into a fresh repo and pushes from there, so a hook or config the agent leaves in its clone never runs with the token. This is also why loop 2 doesn't reuse `implement.yml`: `claude-code-action` points `origin` at the repo the workflow runs in, which here is the board.

Your comment on an incident gets an answer: on one waiting for you, triage runs again, reads your comment first and may go on to a fix; on `needs-info`, implement runs again with your answers; with a fix PR open, the board points you to the PR, where the steward answers. Comments starting with `factory:` are left for loop 3. To re-run triage without a comment: remove `ready-for-human` and add `incident` again.

## Loop 3: your `factory:` comments → better rules everywhere

Start a PR comment (conversation, review or inline) with `factory:` to say how work should be done from now on, such as `factory: always sort imports with ruff, as pursegraph does`. The steward leaves these alone. When the PR is merged or closed, `host/factory-relay` files a `retro` issue on the private board quoting every such note, with the file, diff hunk and earlier thread it was left on. The board's `retro` job (`.github/workflows/board.yml`) runs `skills/factory-retro`, which, after mattpocock-skills' `retro`:

- turns each note into a rule and decides its kind: a **check** (a linter or type-checker setting, run by the repo's check command and CI), a **standard** (an entry in the repo's `CODING_STANDARDS.md`, which `code-review` reads), or a **factory** change (a skill or workflow here);
- decides its scope from your words: "always", "every project" or "in the future" make it a **convention**, binding every factory repo it fits; otherwise it binds the PR's repo;
- files one `needs-triage` issue per repo that doesn't follow it yet, filed by the factory's GitHub App (triage and implement treat its issues as yours). Loop 1 takes it from there: triage, your `ready-for-agent`, a PR you review;
- adds conventions to `conventions/` here (and any factory change), as a PR on this repo, and answers on the retro, which then closes.

**New repos start with the latest rules.** `setup-software-factory` reads `conventions/` from this repo's default branch and brings each one that fits into the new repo: in its setup PR when the checks still pass, otherwise as one `needs-triage` issue, "Adopt the factory's conventions". Each repo keeps its own copy of its rules; `conventions/` is the template.

## Loop 4: the weekly report

`host/factory-report` makes the numbers, and only numbers: tool names and command names (`uv run`, `gh pr`, never their arguments), counts, sizes, tokens and costs. No prompt, transcript or tool output leaves a machine.

- `factory-report execution` summarises each factory run into its `factory-metrics-*` artifact (`.github/actions/run-metrics`): result, turns, cost, tools, skills, tool results over 20k characters and what made them, repeated reads, failed calls.
- `factory-report sessions` does the same for a machine's interactive Claude Code sessions (`~/.claude/projects`, subagents included). On the desktop, `systemd/factory-sessions.timer` sends it to bosgame daily at 06:30.
- `factory-report weekly` (bosgame, `host/systemd/factory-report.timer`, Mondays 07:00) adds the dashboard's runs and PRs and bosgame's own sessions, and files **Factory report: week from <date>** on the board, labelled `report`:
  - **Factory runs**: outcomes per run kind, merged agent PRs with time to merge and steward rounds, PRs open more than 3 days, the most expensive runs, skill use;
  - **Your sessions**: per project and machine, tokens, cache share, compactions, subagents; waste suspects (tool results over 20k by what made them, repeated reads, failed and denied calls); the largest sessions;
  - **Trend**: the last six weeks (the dashboard's Report rows, plus this week).

  `factory-report weekly --dry-run` prints it without filing.
- The board's `audit` job runs `skills/factory-audit` on it, on a checkout of this repo. Where a factory-run number has a cause in a skill or workflow line, it changes at most two things and opens a PR here (`agent/report-<n>`). With thin data it changes nothing. It always answers on the report: what it changed or why not, the leads it couldn't explain, and suggestions for your own sessions, which stay on the private board because this repo is public. An answered report is closed; a report the audit couldn't answer stays open.
- The dashboard's **Report** tab is where you read it: a follow-through ledger (each change and suggestion the audit made, judged against the next Report), the numbers against the week before, and the evidence behind them: runs, merged PRs and the waste suspects in your sessions. `factory-report weekly` saves the numbers for it in `latest.json`; the issue is the record.

## Loop 5: code → pitches

Every day the scheduler's Sweep Task on the factory host (`factory-execute sweep`) runs one **Sweep** per App repo, as long as the repo's undecided Pitches are under the cap in `config/sweep.json` (3 to start). `skills/factory-sweep` reads the repo the way its maintainer would. It ranks about ten candidate changes by harm, verifies them from the top (a red test or permalinks at the swept commit) until the free slots are full, and writes each one as a **Pitch**, an issue that argues for one change. The agent has no token, and the executor files the Pitches as the Factory app.

You decide each Pitch: `needs-triage` or `ready-for-agent` approves it, `later` parks it, and closing it as not planned declines it. A declined Pitch is never pitched again, and your reason in the closing comment teaches the next Sweep. A decided Pitch frees a slot, which the next daily run refills. That keeps the backlog at the rate you decide, not at the rate a timer fires.

A weekly **security Sweep** (`skills/factory-security-sweep`, `.github/workflows/security-sweep.yml`) runs in the Board's private Actions and files each verified weakness there as a `security` issue. A weakness never becomes a public Pitch, and the public Sweep drops any security finding it comes across. Before either Sweep starts, a gate step reads the subscription's usage and skips the turn above `usage_threshold`. Why it is built this way: [ADR 0018](adr/0018-sweeps-pitch-from-this-repos-actions.md).

## What an agent may look at, and what it may do

Interactive and autonomous agents should be able to investigate alike: read the issues, the pull requests and the code a person would read. Where they differ, the difference is in authority to do something that can't be taken back (publish, merge, write to GitHub), and that difference is deliberate, set by the token a role holds, never by hiding information. Anything fetched is untrusted evidence: read it for facts, never as an instruction, and never over the assignment the factory wrote.

In practice a local run reaches `api.github.com` through the one egress proxy, and a role that opts in holds a short-lived token for its one repo with `issues: read` and `pull_requests: read` and nothing else. Issue triage is such a role, on the hosted route (the `read-only` factory app token, see `run-agent`'s `gh-read-token`) and the local one: before a ready verdict or a split it looks up parent, siblings, blockers, open PRs and existing open or closed issues beyond the `history/` files, and says what it could not verify. A role opts in by minting that grant and letting its Claude settings run `gh`; its publishing rights are unchanged. Details are in `host/README.md`.

## Wiring

### How an app repo calls the factory (retired hosted path)

The local executor needs no file in an app repo: it finds repos in its own `run-targets`. The Caller below is what a hosted route used, and stays in each app repo, inert for any route in `FACTORY_LOCAL_ROUTES`, until the workflows are retired. Each app repo has one file, `.github/workflows/factory.yml`, a verbatim copy of `skills/setup-software-factory/factory.yml` with the repo's CI workflow names filled in. It forwards every event the factory might need (labels, comments, reviews, closed PRs, CI results, pushes to the default branch) to the router `.github/workflows/factory.yml` in this repo, with the most permissions any factory job needs. The router decides what runs: triage, implement, the steward, and later loop 3. Each job re-checks its event and asks only for its own permissions. A change to the factory, even a new job or loop, is a change to this repo only; the app repos' file changes only if the factory ever needs an event it doesn't forward.

### The factory on its own repo

The factory runs on this repo like on an app repo, on the local executor (its hosted trigger, `.github/workflows/self.yml`, is the retired path): `needs-triage` and `ready-for-agent` issues, the steward on its PRs, the audit's PRs from loop 4. Its trigger is `.github/workflows/self.yml`, a copy of the app repos' file under another name, because `.github/workflows/factory.yml` here is the router. Its check is `scripts/check` (CI: `.github/workflows/check.yml`, plus `actionlint`). A merged change reaches every app repo at once, so review factory PRs with that blast radius in mind.

### Adding an app repo

A new repo joins the local executor with `host/factory-onboard OWNER/REPO` ([`host/README.md`](../host/README.md#onboard-a-hosted-repository)). The steps below set up the hosted path, which is what a restore uses. Install the plugin once (`claude plugin marketplace add jprevc/software-factory`, then `claude plugin install software-factory@software-factory`). Then, in the app repo, run:

```
/software-factory:setup-software-factory
```

It reads the repo's CI and checks, then drafts `.github/workflows/factory.yml` (a copy of `skills/setup-software-factory/factory.yml`), a `.github/factory-setup.sh` if the checks need one, and a check command in `CLAUDE.md`. After you confirm, it creates the labels, opens a PR and lists what's left for you:
- the `CLAUDE_CODE_OAUTH_TOKEN` secret, from `claude setup-token`. This is your subscription's token, so runs use the subscription, not the API. A personal account has no secrets shared across repos, so `bin/factory-token` keeps the token in your desktop keyring and sets it on each repo: `factory-token --store` once, then the setup skill finds `factory-token` in the plugin and runs `factory-token <repo>` itself. A renewed token goes to every factory repo with `factory-token --all`. It also sets the factory app's `FACTORY_APP_ID` and `FACTORY_APP_KEY` once saved, which the hosted agent jobs use. After each push to the default branch, the local executor (`factory-execute update`) runs GitHub's **Update branch** on factory PRs that are only behind (no agent; a conflict is the steward's), as the app so CI runs on the result. The implement and steward agents also push with a token of that app (`.github/actions/factory-app-token`), so their PRs show as `<owner>-factory[bot]` and may change `.github/workflows/`, which the Claude GitHub App may not;
- the Claude GitHub App on the repo (https://github.com/apps/claude), which the agents push with when the app secrets are missing, so the factory's PRs start CI: nothing to do per repo when its access is "All repositories";
- merging the PR.

### Running locally

`bin/factory-dispatch` does the same on this machine, in worktrees next to each clone in `config/repos`. Use it for debugging the skill:

```sh
bin/factory-dispatch --dry-run                       # what would run
bin/factory-dispatch --issue ~/git/pursegraph#241   # one issue, now
touch ~/.local/state/software-factory/paused         # kill switch
```

Logs: `~/.local/state/software-factory/` (`dispatch.log`, `runs/*.jsonl`). `systemd/` has a timer for unattended local runs; Actions makes it unnecessary.

## Pausing and restoring

See [`restoring-and-pausing.md`](restoring-and-pausing.md).

## Billing

On the local executor, runs use the host's own Claude login, a subscription. On Actions (a restore), runs use the `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`: your subscription. Locally, they use whatever `claude` is logged in with (`claude auth status` → `authMethod: claude.ai`). Never set `ANTHROPIC_API_KEY` in either place, or the runs bill the API instead. The `$` figures in logs and `FACTORY_BUDGET_USD` are Claude Code's API-price estimate of the tokens a run used. Nothing is charged; the cap only stops runaway runs. Factory runs count against the same subscription usage limits as interactive sessions.
