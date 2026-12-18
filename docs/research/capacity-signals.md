# Capacity signals for Claude Code and Codex

[Research question #276](https://github.com/jprevc/software-factory/issues/276) · 2026-12-18

Codex exposes an on-demand account query. Claude Code documents interactive snapshots and in-session events. The sources below establish neither a guaranteed preflight balance for every Claude worker nor an exact subscription charge for an arbitrary future task. A model picker alone cannot establish remaining capacity. Apply [workflow eligibility](https://github.com/jprevc/software-factory/issues/275) before using any interface. This review covers documentation and schemas, without spending subscription quota or testing live accounts.

## What the clients expose

| Signal | Codex | Claude Code |
|---|---|---|
| Windows and resets | [App Server](https://developers.openai.com/codex/app-server/) offers `account/rateLimits/read` and `account/rateLimits/updated`. Prefer `rateLimitsByLimitId` when present. The legacy `rateLimits` view overlaps it. Preserve primary and secondary windows, `usedPercent`, `windowDurationMins` and `resetsAt` as supplied. A metered bucket need not identify a model. | [Status line](https://code.claude.com/docs/en/statusline) exposes `rate_limits.five_hour` and `seven_day` on eligible personal plans after the first response. Each has `used_percentage` and Unix seconds `resets_at`. Each may be absent and disappears after reset. [Interactive /usage](https://code.claude.com/docs/en/costs) provides a manual cross-check. |
| Model and reasoning | [App Server model/list](https://developers.openai.com/codex/app-server/) lists picker-visible models by default. Follow pagination and inspect `supportedReasoningEfforts` and the default. | [Commands](https://code.claude.com/docs/en/commands) provide /model and /effort. [CLI](https://code.claude.com/docs/en/cli-reference) accepts --model and --effort. [Status line](https://code.claude.com/docs/en/statusline) reports model ID and effective session effort when supported, excluding temporary overrides. [SDK](https://code.claude.com/docs/en/agent-sdk/typescript) exposes supportedModels(). |
| Run consumption | [App Server](https://developers.openai.com/codex/app-server/) emits `thread/tokenUsage/updated`. Capture thread totals as snapshots. | [SDK result](https://code.claude.com/docs/en/agent-sdk/typescript) provides `modelUsage` including subagents and compaction within the query pipeline. Plain `usage` covers the main loop. Resumes can restore previous totals. [Estimated USD](https://code.claude.com/docs/en/costs) is derived from pricing. |
| Headless limits | Refresh the [account query](https://developers.openai.com/codex/app-server/) before dispatch and after reconnection. | [SDKRateLimitEvent](https://code.claude.com/docs/en/agent-sdk/typescript) reports allowed, warning or rejection, optionally utilization and reset. A credits-required rejection means included capacity is exhausted. No complete window list is guaranteed. Verify which fields the approved CLI mode emits before relying on them. |

### Version-specific evidence

Reproduce with Codex 0.178.0 using `codex app-server generate-json-schema --out <directory>` ([schema generation](https://developers.openai.com/codex/app-server/)). The following are observations from generated v2 types. Availability on a given account remains unverified.

- `GetAccountRateLimitsResponse.json` distinguishes ordinaryUsageAllowed from individualLimit spend controls. False blocks included work. Null leaves permission unknown, even if a reset passed.
- `GetAccountTokenUsageResponse.json` defines threadUsage groups by model, reasoningEffort and speed with cached, net new, input, output and total tokens. Keep estimated credits and dollars separate from optional native dollar usage. Missing native usage is unknown. Avoid summing overlapping token categories.

## Recommendations for the routing trial

1. Store vendor, pseudonymous account, source, client version, observed time, bucket, window duration, used percentage and reset time. Keep permission and rejection status separately. Never copy credentials, transcripts or entire status payloads into metrics.
2. Invalidate expired, stale or mismatched snapshots. Test a five-minute freshness limit as a trial parameter. On a cold Claude start with no trusted sample, request an interactive refresh or queue. Retry a read at reset. Require fresh evidence before clearing a rejection. Disable paid overflow before admitting unattended work.
3. For each eligible assignment, use the smallest remaining percentage across applicable windows. At or below the provisional 15% reserve, queue or select another eligible assignment with independent review. This threshold cannot guarantee the reserve during a long run. A lower tier sharing an exhausted bucket cannot rescue it.
4. Record requested and observed model and effort separately per attempt. Keep unknown fields null. Deduplicate cumulative totals and subtract a resume baseline where available. Label account percentage changes as estimates of task impact even across one uninterrupted window because interactive work can overlap. Discard deltas across resets. Compare token usage, elapsed time, retries and outcomes by profile. Defer performance-driven routing.
