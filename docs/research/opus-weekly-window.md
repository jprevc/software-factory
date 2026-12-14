# Does the weekly Usage window count Opus separately?

Research for issue #143 (map: #142). Researched 2026-12-14.

## Question

Does the Claude subscription's weekly Usage window count Opus (or any one model) separately from the rest, so that switching from Opus to Sonnet frees weekly usage? What do the `rate_limit_event` lines in a Run's stream show for this, what does Anthropic document about per-model weekly limits on Pro and Max, and does the five-hour window differ by model?

## Answer

**No, not today.** On Pro and Max there is one five-hour limit and one weekly limit. Both count every model together. Switching from Opus to Sonnet does not free any of either. What it saves is the rate: a Sonnet Run uses up the shared windows more slowly than the same Run on Opus. Anthropic doesn't publish the exchange rate.

There are two exceptions:

- **Fable** has its own weekly limit on Max and Ultra. Fable usage counts toward that limit *and* the general one.
- **Per-family Opus and Sonnet limits** still exist in the protocol, in the docs' error list and in the client (`seven_day_opus`, `seven_day_sonnet`, "You've hit your Opus limit"). They can still be applied to an account. Anthropic removed the Opus-specific caps in November 2025, and none of the current plan pages lists one. None appeared in our own Run streams either.

For the dashboard this means **one weekly figure (`seven_day`) plus one five-hour figure (`five_hour`)**. The reading should not be hard-coded to two windows: an extra scoped window (`seven_day_opus`, `seven_day_sonnet`, or a Fable one) can show up next to them. If one does, show it as an extra row instead of dropping it.

## What Anthropic documents

| Claim | Source |
|---|---|
| "Max plans have a five-hour limit, a weekly usage limit that applies across all models, and a separate weekly limit for Fable." | [What is the Max plan?](https://support.claude.com/en/articles/11049741-what-is-the-max-plan) |
| Same page: "we may limit your usage in other ways, such as weekly and monthly caps or model and feature usage", at Anthropic's discretion. | same |
| "Pro and Max plans have a five-hour session limit and a weekly limit." "Max and Ultra plans also have a separate weekly limit for Fable." "These limits are shared across Claude and Claude Code." No Opus- or Sonnet-specific limit is named. | [Use Claude Code with your Pro, Max, or Ultra plan](https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan) |
| The included limits are "any five-hour session limit or one of your weekly limits". The only per-model weekly limit named is Fable's. | [Manage usage credits for paid Claude plans](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans) |
| "Weekly limits: Check when your plan's weekly usage limit resets, for all models, and for Fable (if included in your plan)." "Model choice" is listed as one factor in how fast usage goes, with no figures. | [Usage limit best practices](https://support.claude.com/en/articles/9797557-usage-limit-best-practices) |
| "For Claude and Claude Code users with access to Opus 4.5, we've removed Opus-specific caps." Max users get "roughly the same number of Opus tokens as you previously had with Sonnet." | [Introducing Claude Opus 4.5](https://www.anthropic.com/news/claude-opus-4-5) (Nov 2025) |
| "The session and weekly limits are shared across all models, so switching models doesn't restore access. The Opus and Sonnet limits each apply only to requests to that model family, so switching to a model outside the family with `/model` keeps you working." | [Claude Code errors: You've hit your session limit](https://code.claude.com/docs/en/errors#youve-hit-your-session-limit) |
| Same text for admins: a session or weekly limit is "shared across all models, so the developer can't restore access by switching models". Switching only helps after the model-specific "Opus limit" or "Sonnet limit" message. | [Manage costs effectively](https://code.claude.com/docs/en/costs#when-a-developer-asks-about-a-limit) |
| Sonnet "costs less than Opus". The advice is to switch to it for lighter tasks. | same, "Choose the right model" |
| The Python Agent SDK lists `RateLimitType = "five_hour" \| "seven_day" \| "seven_day_opus" \| "seven_day_sonnet" \| "overage"`, described as "which rate limit window applies". | [Agent SDK Python reference: RateLimitInfo](https://code.claude.com/docs/en/agent-sdk/python#ratelimitinfo) |
| The TypeScript `SDKRateLimitEvent` documents `status`, `resetsAt` and `utilization`, but not `rateLimitType` or `unifiedWindows`. | [Agent SDK TypeScript reference](https://code.claude.com/docs/en/agent-sdk/typescript#sdkratelimitevent) |
| The status line's `rate_limits` object "can contain a rolling `five_hour` window and a weekly `seven_day` window". No per-model window is listed. | [Status line: rate limit usage](https://code.claude.com/docs/en/statusline#rate-limit-usage) |

**Five-hour window by model:** no source describes a per-model five-hour window. Every page describes one session limit shared across models. In the errors page, the examples for "Opus limit" and "Sonnet limit" show a time-of-day reset ("resets 3:45pm"), but the page doesn't say which window those limits use. They are not documented as five-hour windows.

## Local evidence

**Run streams.** The desktop's Run streams are in `~/.local/state/software-factory/runs/*.jsonl`. On 2026-12-14 there was one stream (one Run, model `claude-opus-5-5`) with 5 `rate_limit_event` lines.

| Field | Values seen (count) |
|---|---|
| `rate_limit_info.rateLimitType` | `five_hour` (5) |
| keys under `rate_limit_info.unifiedWindows` | `five_hour` (5), `seven_day` (5) |
| fields per window | `utilization`, `resetsAt`, `status` |
| other `rate_limit_info` keys | `status`, `resetsAt`, `isUsingOverage`, `overageStatus`, `overageDisabledReason` |

No `seven_day_opus` or `seven_day_sonnet` window appeared, even though the Run used Opus. On this account, Opus usage goes into the shared `seven_day` window. This is a sample of one Run, so it shows only what the account had on that day.

**Client binary.** The installed Claude Code binary (2.1.346) contains these window names: `five_hour`, `seven_day`, `seven_day_opus`, `seven_day_sonnet`, `seven_day_overage_included`, `seven_day_oauth_apps`, `seven_day_cowork`. It also contains these blocked states: `blocked_five_hour`, `blocked_seven_day`, `blocked_opus`, `blocked_sonnet`. It sorts meters into the kinds `session`, `weekly_all` and `weekly_scoped`, with a comment to classify a row "on this, never on a label". Anthropic doesn't document these strings. They show that the client is built to show scoped weekly windows next to the all-model one when the server sends them.

## What this means for the map (#142)

- **One weekly figure, not one per model**: show `unifiedWindows.seven_day` and `unifiedWindows.five_hour`. Pass any other key under `unifiedWindows` through as an extra row, and don't drop it, so that a Fable or a per-family window shows if the account gets one.
- **What a manual Model switch saves**: it lowers how fast both shared windows fill up, because Sonnet and Haiku cost less per token than Opus. It does not give back any usage already spent. It only gives access back if the account has hit a per-family (`seven_day_opus` or `seven_day_sonnet`) limit. Anthropic doesn't publish how much more slowly Sonnet fills the windows, so the dashboard can't promise a figure. The Runs' own before-and-after `utilization` readings are the only way to measure it.

## Open points

- The `unifiedWindows` field is undocumented. Its keys could change without notice.
- The local sample is one Run on one account. Another plan, or an account using Fable, may get other windows.
- The help center doesn't give the exchange rate between models within the shared limits.
