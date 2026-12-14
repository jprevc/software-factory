# How can one Model reach every Run?

Research for issue #145 (map: #142). Researched 2026-12-14 against `origin/main` at `6c6e9d4`, claude-code-action at the pinned `bbf0250c`, and Claude Code 2.1.346.

## Question

Where does every Run start, and how does each one take a model? How could one factory-wide value, set on the dashboard's Config tab, reach all of them? For each way: which GitHub token permission the dashboard on bosgame would need, how soon a change reaches the next Run, and what it costs in security. And what does an invalid or retired alias do to a Run?

## Answer

There are **four places a Run starts**, and three of them are claude-code-action's `claude_args`. The model goes in as `--model <alias>`. "Account default" means leaving the flag out.

Of the ways to deliver one value to all four, **(b) a repository variable on each repo that runs the factory** is the only one that fits today's rules without loosening them. It needs one new permission for the dashboard's token, `Variables: write`. A change reaches the next Run at once. The variable must be validated before it reaches `claude_args`. **(a) a file on this repo's `main`** is blocked by the "PRs only" ruleset. Getting around the ruleset would let the agents' own tokens push to `main` too. **(c) a label on this public repo** needs no new permission at all, but it is config hidden in an issue tracker.

An invalid or retired model **fails the Run at its first request** (exit 1, HTTP 404, zero tokens). Claude Code doesn't fall back to another model unless `--fallback-model` is given.

## Where a Run starts

| Run | File | How Claude starts | Where a model goes |
|---|---|---|---|
| implement (App repo, loop 1) | `.github/workflows/implement.yml`, step `factory-implement` (~l.178) | `anthropics/claude-code-action@bbf0250c` | `claude_args:` (~l.193), next to `--max-budget-usd` |
| steward | `.github/workflows/steward.yml`, step `factory-steward` (~l.245) | same action | `claude_args:` (~l.263) |
| triage-issue (App repo) | `.github/workflows/triage.yml` l.152 → `.github/actions/run-agent` | same action, inside the composite | `run-agent/action.yml` `claude_args:` (l.45); add a `model` input |
| triage, implement, audit, retro (Board, loops 2 to 4) | `.github/workflows/board.yml` l.187, 280, 374, 482 → `run-agent` | same | same `run-agent` input |
| local implement | `bin/factory-dispatch` l.67 | `claude -p … --plugin-dir "$FACTORY_DIR" --settings config/headless-settings.json` | a `--model` argument on that line |

Nothing else starts Claude. `update.yml` runs no agent. The `host/` scripts and the dashboard only read Run streams (`host/factory-report`) and never call `claude`. The skills set no `model:` in frontmatter (`grep -rn model: skills` finds nothing).

The Router (`factory.yml`) calls `triage.yml`, `implement.yml` and `steward.yml` with `uses: …@main`. The Board repo's own Caller calls `board.yml`. `self.yml` is this repo's Caller. So the Runs on GitHub span **every App repo, this repo and the Board**, but **one file holds each Claude call**. The model has to be added in only four places, all in this repo.

`bin/factory-dispatch` runs from the desktop checkout (`systemd/software-factory.service`: `%h/git/software-factory/bin/factory-dispatch`). That checkout is whatever branch is checked out, and nothing pulls it. Its timer is currently not enabled on the desktop (`systemctl --user is-enabled software-factory.timer` → `not-found`). The README calls it a debugging tool that "Actions makes unnecessary".

### How claude-code-action takes a model

- The pinned `action.yml` has no `model` input. `claude_args` is "Additional arguments to pass directly to Claude CLI", and `settings` is "Claude Code settings as JSON string or path" (`action.yml` l.69, l.112 at `bbf0250c`).
- `docs/usage.md` lists `model` as "**DEPRECATED**: Use `claude_args` with `--model` instead". `docs/configuration.md` "Custom Model" shows `claude_args: --model …`.
- The action's step `env:` lists `ANTHROPIC_DEFAULT_{SONNET,HAIKU,OPUS}_MODEL` but not `ANTHROPIC_MODEL`. A comment there says the step's `env:` "shadows the calling workflow's job-level env vars", so an `ANTHROPIC_MODEL` set on the job is not a dependable route (`action.yml` l.348–395).
- The settings JSON's `"model"` key also works; it is a lower priority than `--model` (see below). `--model` in `claude_args` is the documented route.

### What Claude Code does with the value

[Model configuration](https://code.claude.com/docs/en/model-config) gives the priority order: `/model` > `--model` > `ANTHROPIC_MODEL` > settings `model` > `ANTHROPIC_DEFAULT_MODEL`. `--model` and `ANTHROPIC_MODEL` "apply only to the session you launch with them".

- `opus`, `sonnet` and `haiku` resolve to the latest model of each family (Opus 5.5, Sonnet 5.5 and Haiku 5.5 on the Anthropic API today).
- `default` "reverts to the runtime default for your account". On Pro, Max, Ultra, Team and Enterprise that is Opus 5.5. The Map's "account default" choice is therefore either `--model default` or no flag at all. No flag is simpler, and it leaves any other setting in force.

## What an invalid or retired model does

I tested this locally with `claude -p "say ok" --output-format json`, Claude Code 2.1.346, on the subscription:

| Given | Exit | Result |
|---|---|---|
| `--model not-a-model` | 1 | `is_error: true`, `api_error_status: 404`, `"There's an issue with the selected model (not-a-model). It may not exist or you may not have access to it."`, 0 tokens, stderr `[claude-code:unrecognized_model]` |
| `--model claude-3-opus-20240229` (retired) | 1 | same 404 message, 0 tokens |
| `--model claude-3-5-sonnet-20240620` (retired) | 1 | same |
| `--settings '{"model":"not-a-model"}'` | 1 | same |
| `ANTHROPIC_MODEL=not-a-model` | 1 | same |
| `--model not-a-model --fallback-model sonnet` | 0 | completed on `claude-sonnet-5-5` |
| `--model haiku` | 0 | completed on `claude-haiku-5-5` |

This matches the docs: Claude Code "doesn't reject a mistyped value up front. The session starts, and the first request produces [There's an issue with the selected model]". When the installed version knows a model ID's retirement date, "you see a warning". `--fallback-model` switches when the primary is "overloaded, unavailable, or returns another non-retryable server error", but never for "authentication, billing, rate-limit" errors ([model-config](https://code.claude.com/docs/en/model-config)).

**For the factory**, a bad value costs no usage. The Run ends without a `FACTORY_RESULT`, and the workflows' "Labels from the result" step moves the issue on. `factory-dispatch` posts "ended without a result" and sets `ready-for-human`. Every Run fails the same way until the value is fixed. The Map limits the choices to `opus`, `sonnet`, `haiku` and "account default". Aliases don't retire, so a bad value can come only from tampering or a typo. Validate against that list at the point of use (see "Injection" below). A `--fallback-model` would hide a bad value instead of surfacing it.

## How one value could reach all of them

### (a) A file on this repo's `main`, e.g. `config/model`

**Reading it.** `run-agent` is a composite action fetched at `@main`, so it can read `"$GITHUB_ACTION_PATH/../../../config/model"`, the way `run-metrics` reads `host/factory-report` (`.github/actions/run-metrics/action.yml`). `implement.yml` and `steward.yml` call claude-code-action directly. They would need a small composite action of this repo, such as `factory-model@main`, that prints the file as a step output. `factory-dispatch` reads `$FACTORY_DIR/config/model`, but that is the desktop checkout and nothing updates it. It would have to read `git -C "$FACTORY_DIR" show origin/main:config/model` after a fetch, or the file through `gh api`.

**Speed.** An action is downloaded at "Set up job" and a reusable workflow at run start. A commit on `main` therefore reaches the next job that starts after it.

**Permission and security.** The dashboard needs `contents: write` on this repo. That is not enough on its own:

- The ruleset "default branch: PRs only" (`deletion`, `non_fast_forward`, `pull_request`; the only bypass actor is the Admin role) refuses a direct push to `main`. The dashboard could open a PR instead (`pull_requests: write` too). The change would then wait for the Owner's merge, which breaks "applies to Runs that start after the change".
- Making the Factory app a bypass actor would let **every** token of that app bypass the ruleset. That includes the agents' tokens: `implement`, Board `audit` and `retro` all mint `contents: write` on this repo (`factory-app-token`, `board.yml` l.355–364). An agent could then push to `main`, and from there run code in every App repo with its secrets (ADR 0002's blast radius). The `git push origin main` deny rule is a soft guard. ADR 0014 doesn't cover it, because `.github/actions/*` are not workflow files, so the Workflows permission doesn't guard them.
- A separate GitHub App could hold only the `single_file` permission (one configured path) and be the ruleset's bypass actor. That is the narrow form of (a). It costs a second app, its key on bosgame and an ADR.

`contents: write` on this public repo, whatever app holds it, can also create tags. GitHub resolves a release tag before a branch of the same name for `uses: …@{ref}` ([Reuse workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows): "If a release tag and a branch have the same name, the release tag takes precedence"). This repo has no tag ruleset and no tags. I have **not verified** whether a tag named `main` would take over `…/actions/run-agent@main`. If it does, this risk already exists for the agents' tokens and is worth a separate check.

### (b) A repository variable, e.g. `FACTORY_MODEL`, on each repo that runs the factory

**Scope.** `jprevc` is a `User` account (`gh api users/jprevc --jq .type`). Variables exist at the organization, repository and environment levels only; there is no user-level variable endpoint ([REST: Actions variables](https://docs.github.com/en/rest/actions/variables)). So one factory-wide value means the same variable written on **every App repo, the Board and this repo**. "For reusable workflows, the variables from the caller workflow's repository are used" ([Variables reference](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)). `implement.yml`, `steward.yml` and `triage.yml` therefore see the App repo's `vars.FACTORY_MODEL`, and `board.yml` sees the Board's. The dashboard already knows the collected repos. `factory-dispatch` would read it with `gh variable get FACTORY_MODEL -R "$slug"`, since its `gh` login is the Owner's.

**Speed.** `vars` is read when the job starts, so a change reaches the next job at once. A Run already going keeps its model, as the Map wants. A partial write (some repos updated, one failing) would leave repos on different models until a retry. The dashboard should show that.

**Permission.** The repository permission is "Variables", slug `actions_variables`. Write covers `POST`/`PATCH /repos/{owner}/{repo}/actions/variables[/{name}]` (GitHub's fine-grained permission table, `github/docs` `fine-grained-pat-permissions.json`). The Factory app's installation must be granted it in the app settings (the Owner accepts it). `host/factory-github-token`'s `PERMISSIONS` list must then add it. Better, the dashboard should mint a separate short-lived token with only that permission for this one write, so the token every host script shares stays as it is. **Unverified:** the REST schema for the installation token request (`app-permissions`) lists no `variables` key. The exact key to request needs one test call when this is built.

**Security.** `Variables: write` cannot change code, secrets or workflows. Today no workflow reads `vars.*` (`grep -rn 'vars\.' .github` is empty), so the new permission can change only what the factory chooses to read. Agent tokens are minted with an explicit list (ADR 0014) that would not include it.

### (c) Other options

- **A label on this public repo**, e.g. `factory-model:sonnet`. The dashboard's token already has `issues: write` on every installed repo, so it needs **no new permission**. Runs read it with any token, because the repo is public. Speed: immediate. The downsides: config lives in the issue tracker, and every agent token with `issues: write` on this repo could change it. The worst it could pick is a valid alias, since the value is validated. That makes it possible, but surprising.
- **A file on the private Board.** Runs in App repos have no token for the Board (`factory-app-token` mints for the current repo only), so this would widen agent tokens. Rejected.
- **The dashboard serves the value.** GitHub runners can't reach bosgame, and ADR 0013 allows no new public endpoint without a new ADR. Rejected.
- **An organization variable.** This would need the repos moved to an organization. Out of proportion.

### Comparison

| | (a) file on `main` | (b) variable per repo | (c) label here |
|---|---|---|---|
| New permission for the dashboard | `contents: write` on this repo, plus a ruleset bypass (or a second app with `single_file`) | `Variables: write` on the factory's repos | none |
| Next Run after a change | next job; blocked by the ruleset unless bypassed | next job | next job |
| Writes per change | 1 commit | 1 per repo (App repos, Board, this repo) | 1 |
| Worst case if the token leaks | code on `main` runs in every App repo | a model setting on each repo | a model setting |
| Code changes | `run-agent`, a new `factory-model` action, 2 workflows, `factory-dispatch` | same four call sites, reading `vars` | same, plus an API read |

## Injection

Whichever source is chosen, the value lands in `claude_args`. The action splits that string into CLI arguments, so a value like `opus --dangerously-skip-permissions` would add a flag. The value must pass through a step that accepts only `opus|sonnet|haiku|` (empty meaning account default) and emits `--model <alias>` or nothing. The value must not be interpolated directly. The same check belongs in `factory-dispatch`.

## Subagents

`--model` sets the main session's model. Subagents that the factory skills start inherit it unless their agent definition names a model. None of this repo's skills do. Built-in agent types can choose their own model; I have not checked what each does under the subscription.

## Sources

- This repo at `6c6e9d4`: `.github/workflows/{implement,steward,triage,board,factory,self,update}.yml`, `.github/actions/{run-agent,run-metrics,factory-app-token}/action.yml`, `bin/factory-dispatch`, `config/headless-settings.json`, `systemd/software-factory.*`, `host/factory-github-token`, ADRs 0002, 0013, 0014.
- [claude-code-action `action.yml` at `bbf0250c`](https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/action.yml), [`docs/usage.md`](https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/docs/usage.md), [`docs/configuration.md`](https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/docs/configuration.md).
- [Claude Code: Model configuration](https://code.claude.com/docs/en/model-config); `claude --help` (2.1.346).
- [GitHub: Variables reference](https://docs.github.com/en/actions/reference/workflows-and-actions/variables), [REST: Actions variables](https://docs.github.com/en/rest/actions/variables), [Reuse workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows), [REST: create an installation access token](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app), [`github/docs` fine-grained permissions data](https://github.com/github/docs/blob/main/src/github-apps/data/fpt-2022-11-28/fine-grained-pat-permissions.json).
- GitHub API, read-only: `repos/jprevc/software-factory/rulesets`, `users/jprevc`.
