# A fresh Usage reading between Runs

Research for issue #144 (map: #142). Researched 2026-12-14 against Claude Code 2.1.346.

## Question

Readings from Runs only update while agents work, but the Owner's own Claude Code work on the desktop spends the same Usage windows. Which sources can give a fresh Usage reading between Runs, and what does each cost? Candidates:

- **(a)** the usage endpoint that Claude Code's `/usage` calls
- **(b)** a status line command in the Owner's Claude Code sessions on the desktop
- **(c)** a tiny `claude -p` on Haiku on a timer, reading its `rate_limit_event`

Constraint: nothing may put the Owner's Claude login on bosgame (ADR 0010), so each source runs elsewhere and only the numbers travel to bosgame.

## Answer

**(b) The status line is the main source.** It is documented, costs no usage, needs no credential, and runs after every assistant message in the Owner's CLI sessions. So it is fresh exactly when the Owner's own work is spending usage, which is the gap Run readings leave.

**(a) is worth keeping as a fallback, called as `claude -p "/usage"` rather than as a raw HTTP call.** That path is documented (as experimental), reports spending no tokens, and gives a reading when nothing else is running. It needs the Owner's full desktop login, it shares the usage endpoint's own rate limit, and nobody has confirmed it hands-on on this desktop yet. It may also answer the map's "does the weekly window count Opus separately" question, because its rows carry a model scope.

**(c) is not recommended.** Each call spends a little usage, and the `unifiedWindows` field it depends on is observed but not documented.

| | (a) `/usage` / usage endpoint | (b) status line input | (c) Haiku probe's `rate_limit_event` |
|---|---|---|---|
| Returns | 5-hour and weekly percent + reset, plus per-model and usage-credit rows | `rate_limits.five_hour` / `seven_day`: `used_percentage` 0–100, `resets_at` epoch s | `unifiedWindows.five_hour` / `seven_day`: `utilization` 0–1 (2 decimals), `resetsAt` epoch s |
| Fresh when | whenever called (rate limited) | after each API response in an open CLI session | whenever called |
| Documented | `/usage` and `usage_report`: yes, marked experimental. Raw endpoint: no | yes, field table in the status line docs | the event is. `unifiedWindows` is not |
| Usage cost | none reported (`num_turns: 0`) | none ("does not consume API tokens") | ~38k input tokens per call (mostly cache), at most 1 point of the 5-hour window |
| Credential | claude.ai login with `user:profile` scope; a `setup-token` token doesn't qualify | none: reads stdin | any claude.ai login, `setup-token` included |
| Runs on | the desktop only | the desktop (CLI sessions, not the VS Code panel) | the desktop or a GitHub runner |

## (a) The usage endpoint behind `/usage`

**What the docs say.** The Claude Code docs name "the usage endpoint" but don't give its URL. When the request for plan limits fails, "most often because the usage endpoint is rate limited", `/usage` shows bars it loaded within the past 60 minutes, and a message such as `rate limited until 3:14am` "means Claude Code can't fetch your plan limits again until then" ([Costs: When the usage request fails](https://code.claude.com/docs/en/costs#when-the-usage-request-fails)). So the endpoint has its own rate limit, separate from the Usage windows, and polling it often is unwise.

**The raw endpoint (undocumented).** Third-party tools call `GET https://api.anthropic.com/api/oauth/usage` with `Authorization: Bearer <OAuth access token>` and `anthropic-beta: oauth-2025-04-20`. The response has `five_hour` and `seven_day` objects with `utilization` (a percentage 0–100) and `resets_at` (ISO time), plus optional `seven_day_sonnet` and `extra_usage` ([claude-usage crate README](https://docs.rs/crate/claude-usage/0.2.3/source/README.md)). None of this is first-party, and nothing promises it stays stable. Calling it means reading the Owner's OAuth token out of `~/.claude/.credentials.json` or the keychain. The [legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance#authentication-and-credential-use) says developers "may not collect, store, or intermediate Claude.ai credentials or session tokens", and [anthropics/claude-code#107376](https://github.com/anthropics/claude-code/issues/107376) cites that sentence as the reason tools should stop doing this. **Don't build on the raw call.**

**The documented route: `claude -p "/usage"`.** Sending `/usage` as a prompt delivers the report as an assistant message. In `stream-json` output, that message carries `usage_report`, a structured `SDKUsageReport` (Agent SDK v0.3.273+, "experimental: its shape may change") ([TypeScript SDK: SDKAssistantMessage](https://code.claude.com/docs/en/agent-sdk/typescript#sdkassistantmessage), [SDKUsageReport](https://code.claude.com/docs/en/agent-sdk/typescript#sdkusagereport)).

- `rate_limits.limits[]`: rows of `kind`, `group`, `percent`, `resets_at`, `severity`, `is_active` and an optional `scope.model.display_name`. The per-model scope is where a separate Opus or Sonnet weekly window would show up.
- `rate_limits.extra_usage`: usage-credit state.
- `rate_limits` is `null` when Claude Code couldn't get the plan's usage.

`usage_report` is attached only when the session uses a claude.ai credential that "shows a known plan type or carries the `user:profile` scope". The docs add: "A `claude setup-token` token passed as `CLAUDE_CODE_OAUTH_TOKEN` doesn't qualify by default, because it carries only the `user:inference` scope." So the `CLAUDE_CODE_OAUTH_TOKEN` secret the workflows use (`.github/workflows/self.yml`, `.github/actions/run-agent`) can't do this. Only the Owner's interactive login on the desktop can. Claude Code makes the call itself, so the factory never touches the token.

**Cost.** A user reports that `claude -p "/usage" --no-session-persistence` ends with `total_cost_usd: 0` and `num_turns: 0`, "so it uses no tokens", and that it still shares the usage endpoint's rate limit ([comment on #107376](https://github.com/anthropics/claude-code/issues/107376)). Their extension calls it at most once every 10 minutes. This is a community observation, not a doc statement.

**Not checked hands-on**, as instructed: no token was read and the endpoint wasn't called. Before relying on it, the Owner should confirm on the desktop:

1. `claude -p "/usage" --output-format stream-json --verbose --no-session-persistence < /dev/null` carries a `usage_report` with `rate_limits.limits`.
2. The `result` line shows `num_turns: 0` and zero tokens.
3. What `kind`, `group` and `scope.model` look like for this account. That answers the Opus question for destination 3.

**Where it runs:** the desktop, for example a systemd user timer beside `bin/factory-dispatch`, sending the numbers to bosgame over the tailnet. Every 15–30 minutes, and only when no fresher reading exists, keeps well clear of the endpoint's rate limit.

## (b) A status line command

**Input.** The status line command gets JSON on stdin. For subscribers it includes `rate_limits.five_hour.used_percentage` and `rate_limits.seven_day.used_percentage` ("from 0 to 100") and `rate_limits.*.resets_at` ("Unix epoch seconds") ([Status line: available data](https://code.claude.com/docs/en/statusline)). Caveats from the same page:

- `rate_limits` "appears only for claude.ai Pro, Max, and Ultra subscribers … and only after the first API response in the session".
- Each window "may be independently absent", and Claude Code "drops a window once its `resets_at` time passes".
- No per-model (Opus or Sonnet) window is listed.

**How often it runs.** Once at session start. Then on each new assistant message, after `/compact`, on permission-mode or vim-mode changes, when the `command` changes, on a `refreshInterval` timer if one is set, and when a rate-limit window reaches its `resets_at`. All of these are debounced at 300 ms ([Status line: when the status line updates](https://code.claude.com/docs/en/statusline#when-the-status-line-updates)). The numbers come from API responses, so `refreshInterval` re-runs the script with the same data. A reading is fresh only as of the session's last response. Each session's numbers are account-wide, though, so any open session reports the windows that every Run and every other session spends.

**Cost and credential.** "The status line runs locally and does not consume API tokens." It needs no credential, because the script only reads stdin.

**Stability.** It is documented, with a field table and examples, and its changes are versioned (the changelog for 2.1.336 records a fix to the context `used_percentage`, and the docs mark the spend-limit fields as added in 2.1.251 and 2.1.284).

**Gaps.**

- It runs only in the terminal CLI. The VS Code extension panel never runs the status line command ([#107376](https://github.com/anthropics/claude-code/issues/107376), reproduced on 2.1.332).
- It sees nothing while the Owner has no session open, and nothing spent on claude.ai, the phone, or another machine.
- The Owner's `~/.claude/settings.json` already has a `statusLine` entry (`type`, `command`). A forwarder has to wrap that command and keep its output, not replace it.

**Where it runs:** the desktop. The script would write the reading to a local file or send it over the tailnet to bosgame. It must not use a new public endpoint (ADR 0013).

## (c) A Haiku probe on a timer

**Note on naming:** the glossary already uses **Ping** for a GitHub change signal, so this call needs another name, such as "Usage probe".

**Documentation.** `SDKRateLimitEvent` (`type: "rate_limit_event"`) is documented with `rate_limit_info.status`, `resetsAt`, `utilization` and the credit fields ([TypeScript SDK: SDKRateLimitEvent](https://code.claude.com/docs/en/agent-sdk/typescript#sdkratelimitevent)). The Python SDK adds `rate_limit_type` (`five_hour`, `seven_day`, `seven_day_opus`, `seven_day_sonnet`, `overage`) and keeps everything else in `raw` ([Python SDK: RateLimitInfo](https://code.claude.com/docs/en/agent-sdk/python)). Neither page documents `unifiedWindows`, and both say the event is emitted when the rate-limit status changes. That the stream carries one on every call, with both windows, is observed behaviour, not a promise.

**Hands-on (two calls, 2026-12-14 12:05 UTC, about 10 s apart):** `claude -p "hi" --model haiku --output-format stream-json --verbose`, run from an empty directory.

| | `unifiedWindows.five_hour.utilization` | `unifiedWindows.seven_day.utilization` | tokens (input / cache write / cache read / output) |
|---|---|---|---|
| call 1 | 0.25 | 0.44 | 2 / 22,363 / 15,564 / 38 |
| call 2 | 0.26 | 0.44 | 2 / 19,097 / 18,830 / 48 |

Keys seen in `rate_limit_info`: `status`, `resetsAt`, `rateLimitType` (`five_hour`), `overageStatus`, `overageDisabledReason`, `isUsingOverage` and `unifiedWindows.{five_hour,seven_day}.{utilization,resetsAt,status}`. Utilization has two decimals, so one point is the smallest step it can show. The 5-hour reading went up one point between the calls, but other sessions on the account were active at the same time, so the probe itself can't be blamed for it. The honest bound is **at most one point of the 5-hour window per call, probably far less**. On a 15-minute timer that is 96 calls a day, each re-sending about 38k tokens of system prompt and tool definitions.

**Trimming.** `--bare` would cut the prompt, but it can't use a subscription login: "Anthropic auth is strictly ANTHROPIC_API_KEY or apiKeyHelper … (OAuth and keychain are never read)" (`claude --help`, 2.1.346). `--tools ""`, `--strict-mcp-config` and an empty working directory should shrink it. That wasn't measured.

**Credential and where it runs.** Any claude.ai login works, including the `setup-token` secret, so a scheduled GitHub workflow could run it as well as the desktop. Never bosgame.

## Sources

- Claude Code docs: [Status line](https://code.claude.com/docs/en/statusline), [Costs](https://code.claude.com/docs/en/costs), [TypeScript Agent SDK reference](https://code.claude.com/docs/en/agent-sdk/typescript), [Python Agent SDK reference](https://code.claude.com/docs/en/agent-sdk/python), [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
- [Claude Code changelog](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md) (2.1.336, 2.1.337, 2.1.346 entries on `/usage` and the status line)
- [anthropics/claude-code#107376](https://github.com/anthropics/claude-code/issues/107376): the status line isn't run in the VS Code panel; `claude -p "/usage"` reported as zero-token
- [claude-usage crate README](https://docs.rs/crate/claude-usage/0.2.3/source/README.md): third-party description of the raw endpoint
- Hands-on: two Haiku calls on the desktop, Claude Code 2.1.346
