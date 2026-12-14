# Can a Sweep read the Usage windows cheaply?

Research for issue #180 (map: #179, Loop 5: code to pitches). Researched 2026-12-14 against Claude Code 2.1.346.

## Question

Before a Sweep starts, can it learn cheaply how much of each Usage window (five-hour, weekly) is used, so it can skip its slot when one runs high? Do it without new secrets, without a new public path into bosgame (ADR 0013), and without much code. Verdict: **simple** (include gating) or **not simple** (drop it).

## Verdict: simple

The Sweep job checks for itself in Actions, one step before the agent starts. It makes a tool-less Haiku call with the `CLAUDE_CODE_OAUTH_TOKEN` it already has, from an empty directory, and reads the `rate_limit_event` in the stream. It skips the slot if either window is at or above the threshold. If anything goes wrong it fails open and the Sweep runs. That is about ten lines of bash and `jq` in the Sweep job. It needs no new secret, touches nothing on bosgame and adds no dashboard code. The reading is fresh, and it includes the Owner's own Claude use, which the dashboard's Run-only readings miss. It spends one tiny call: measured at about 4.3k tokens, mostly a one-time cache write, and about $0.0008 at API prices (nothing is billed). Sweeps run only when a Pitch is decided, plus a weekly safety net, so the cost is negligible.

```bash
# Sketch only. Run from an empty dir so no CLAUDE.md or MCP config is loaded.
cd "$(mktemp -d)"
ev=$(timeout 60 npx -y @anthropic-ai/claude-code@<pinned> -p hi --model haiku --tools "" --strict-mcp-config \
       --no-session-persistence --output-format stream-json --verbose </dev/null 2>/dev/null \
     | jq -c 'select(.type=="rate_limit_event") | .rate_limit_info' | tail -1) || ev=""
max=$(jq -r '[.unifiedWindows // {} | .[]?.utilization // empty] + [.utilization // empty] | max // empty' <<<"$ev" 2>/dev/null)
# fail open: no reading means run
if [[ -n $max ]] && awk -v m="$max" -v t="$THRESHOLD" 'BEGIN{exit !(m*100 >= t)}'; then
  echo "skip=true" >> "$GITHUB_OUTPUT"; echo "::notice::Usage window at ${max}, Sweep skipped"
fi
```

`THRESHOLD` belongs in `config/`, beside the Pitch cap. A good default is 80, the dashboard's red line (`HOT = 80` in `dashboard/core/usage.py`).

## Where Usage readings come from today

- Every Run's Claude Code stream carries `rate_limit_event` lines. `host/factory-report execution` (`usage_reading()`) takes the last one's `unifiedWindows` and writes it to `factory-metrics.json` as `usage`, with a `taken_at`. `.github/actions/run-metrics` uploads that file as a public artifact.
- On bosgame, `collect` (`dashboard/core/collect.py`) stores the reading on `Run.usage` (`dashboard/core/models.py`). `numbers.latest_usage()` picks the reading with the newest `taken_at`, and `dashboard/core/usage.py` draws it in the Status band, red at 80 % and stale after 6 h.
- So no endpoint or credential is involved anywhere. A reading is a side effect of a Run, and it is only as fresh as the last Run. That is settled in map #142, decision #147.
- #144 ([findings](https://github.com/jprevc/software-factory/blob/research/fresh-usage-source/docs/research/fresh-usage-source.md)) covered the other sources:
  - The status line: the desktop's CLI sessions only.
  - `claude -p "/usage"`: needs the `user:profile` scope, which a `setup-token` token lacks, so it works on the desktop only.
  - The raw `GET /api/oauth/usage`: undocumented, and it means handling the Owner's OAuth token, which the [legal page](https://code.claude.com/docs/en/legal-and-compliance#authentication-and-credential-use) rules out.
  - A Haiku probe: works with any login, `setup-token` included.

## The options for a Sweep

| Option | Fresh? | New code / secrets / paths | Fits |
|---|---|---|---|
| **A. Probe in the Sweep job** (above) | yes, as of now, Owner's use included | ~10 lines in the job; existing secret; nothing on bosgame | yes |
| B. Read the dashboard's latest reading from Actions | as of the last Run | a new public endpoint on bosgame | no: ADR 0013 ("Any new public endpoint on bosgame needs a new ADR"); the dashboard is LAN/Tailscale only |
| C. Dashboard pushes the reading into a repo variable (Dashboard app, ADR 0016) | as of the last Run, plus collect lag | new dashboard code, writes on every repo, and the Router needs a variables-read token | works, but more code and a staler reading than A |
| D. Newest `factory-metrics` artifact via the GitHub API | as of the last Run | list runs and download artifacts across every App repo with the Factory app token | works, but more code than A for a staler reading |
| E. Host timer on bosgame | as of the last Run | `latest_usage()` is trivial to read there, but bosgame would have to start Sweeps by `workflow_dispatch` | changes the settled trigger shape (Sweep starts on the Owner's Pitch decision in the Router, plus a weekly net). bosgame can't take a fresh reading: no Claude login there (ADR 0010; hard rule in #142) |
| F. `claude -p "/usage"` in the job | yes | — | no: a `setup-token` token has only `user:inference`, so no `usage_report` ([SDKUsageReport](https://code.claude.com/docs/en/agent-sdk/typescript#sdkusagereport)) |

A host timer on bosgame *can* read a reading trivially (`numbers.latest_usage()` or the DB). But that reading is a stale copy of what Runs saw, and bosgame isn't where a Sweep starts. So it adds a trigger path and gives a worse answer than A.

## Evidence for option A

**Hands-on** (desktop, 2026-12-14 15:41 UTC, Claude Code 2.1.346, empty directory):
`claude -p hi --model haiku --tools "" --strict-mcp-config --no-session-persistence --output-format stream-json --verbose`

- The stream had one `rate_limit_event`. Its `rate_limit_info` held `status: allowed`, `rateLimitType: five_hour` (no top-level `utilization`), and `unifiedWindows.five_hour.utilization: 0.83`, `unifiedWindows.seven_day.utilization: 0.51`, each with `resetsAt` (epoch s) and `status`.
- `result`: 2 input, 3,633 cache-write and 649 cache-read input tokens, 57 output, `total_cost_usd` 0.00076, `num_turns` 1.
- #144's probe left tools on and used about 38k input tokens per call. `--tools ""` cuts that by roughly 9x. #144 put a 38k call at no more than one point of the five-hour window, so this one is well under that.

The probe showed the five-hour window at 83 %. The dashboard's latest Run reading can't show that number, because most of the use came from the Owner's own sessions. This is the case where A's freshness matters.

**Documentation:**

- `SDKRateLimitEvent` (`type: "rate_limit_event"`) is documented with `rate_limit_info.status`, `resetsAt` and `utilization` ([TypeScript SDK](https://code.claude.com/docs/en/agent-sdk/typescript#sdkratelimitevent)). The Python SDK adds `rate_limit_type` (`five_hour`, `seven_day`, …) ([Python SDK](https://code.claude.com/docs/en/agent-sdk/python)).
- `unifiedWindows` is observed but not documented. The dashboard already depends on it (`host/factory-report` `usage_reading()`), so the gate adds no new dependency. It should still fail open when the field is missing.
- A `setup-token` token can make inference calls. Every Run in Actions already does (ADR 0007, `.github/actions/run-agent`). So the probe needs nothing new.

## Constraints checked

- **ADR 0007, subscription not API:** the probe uses `CLAUDE_CODE_OAUTH_TOKEN` and never `ANTHROPIC_API_KEY`. It draws on the same Usage windows, by a negligible amount.
- **ADR 0010, what leaves bosgame:** bosgame is not involved. No Claude login goes there.
- **ADR 0013, one public path:** no new endpoint.
- **Public repos:** a public run log shows the probe's percentages. Map #142 (#147) already accepted public percentages in the metrics artifacts. The probe prompt is `hi`, and its output should not be echoed.

## Caveats for the build

- Claude Code has to be on the runner before the gate. Today `claude-code-action` installs it inside `run-agent`. The gate needs its own pinned install (`npx -y @anthropic-ai/claude-code@<version>` after `setup-node`, or the official installer), or it has to run after setup in the same job. Pin the version, as the repo pins its actions.
- Run the gate from an empty temp dir. Otherwise the checkout's `CLAUDE.md` and settings load and inflate the call.
- Fail open: no event, a parse error or a timeout means the Sweep runs. A missed skip costs a little usage. A false skip costs a Sweep slot, and the weekly net retries it.
- The `rate_limit_event` is documented as "emitted when the rate-limit status changes". In practice every call has emitted one (here and in #144), but that is observed behaviour, not a promise. Fail-open covers the case where it stops.
- Skipping a slot means the Owner's Pitch decision got no refill. The next decision or the weekly net picks it up, so no queue or retry is needed.

## Sources

- Repo: `host/factory-report` (`usage_reading`), `.github/actions/run-metrics/action.yml`, `.github/actions/run-agent/action.yml`, `dashboard/core/{collect,models,numbers,usage}.py`, `docs/adr/0007`, `0010`, `0013`, `0016`, `GLOSSARY.md` (Usage window, Usage reading)
- Issues: #142 (map) and its #144, #147; #179 (map)
- [#144 findings](https://github.com/jprevc/software-factory/blob/research/fresh-usage-source/docs/research/fresh-usage-source.md)
- Claude Code docs: [TypeScript Agent SDK](https://code.claude.com/docs/en/agent-sdk/typescript), [Python Agent SDK](https://code.claude.com/docs/en/agent-sdk/python), [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
- Hands-on: one Haiku call on the desktop, Claude Code 2.1.346
