# Subscription workflows for individual coding agents

[Research question #275](https://github.com/jprevc/software-factory/issues/275) · 18 December 2026 · Individual EEA subscriber using authorized repositories. Product guidance and engineering recommendations below are distinct from a legal determination.

## What to trial

| Workflow | Claude Code | Codex |
| --- | --- | --- |
| Owner working interactively on public or private code | Use the [native subscription login](https://code.claude.com/docs/en/authentication). | [Sign in with ChatGPT](https://developers.openai.com/codex/auth/). Device login is available for headless machines where enabled. |
| Owner’s trusted private, closed-source jobs | Run [Claude in print mode](https://code.claude.com/docs/en/headless) with plan login. Anthropic [confirms subscription accounting](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) for `claude -p`. | [Codex exec](https://developers.openai.com/codex/noninteractive/) supports scripts and structured results. OpenAI prefers API keys for automation and documents [account authentication on trusted runners](https://learn.chatgpt.com/docs/auth/ci-cd-auth) when subscription limits are needed. |
| Public or open-source CI | [Claude GitHub Actions](https://code.claude.com/docs/en/github-actions) documents subscription tokens, scheduled jobs and public repository behavior. Fork PRs normally lack secrets. Restrict triggers and inputs to trusted work. | Exclude account-authenticated CI from the trial. The [account CI guide](https://learn.chatgpt.com/docs/auth/ci-cd-auth) warns against this workflow for public or open-source projects and includes persistent self-hosted runners. |

**The ambiguity concerns unattended public jobs.** The [login guide](https://developers.openai.com/codex/auth/) distinguishes direct device login from copying a credential cache. Direct login avoids transferring the file. The [CI guidance](https://developers.openai.com/codex/noninteractive/) does not explicitly exempt a directly authenticated private worker polling an owner's public repository. Ownership does not change visibility. Ask OpenAI about that exact arrangement before enabling it. The warning alone establishes no general prohibition on interactive work on public code.

## Contract boundaries

- [OpenAI EU terms](https://openai.com/policies/eu-terms-of-use/) restrict sharing accounts, automated extraction of data or outputs and bypassing limits. [Service terms §4](https://openai.com/policies/service-terms/) address code licensing. The documented CLI supports collecting job results. Avoid bulk harvesting or treating a personal subscription as a general API.
- [Anthropic consumer terms](https://www.anthropic.com/legal/consumer-terms) restrict automated access except via API key or explicit permission. Stick to documented first-party modes above. [Claude Code credential rules](https://code.claude.com/docs/en/legal-and-compliance) distinguish ordinary individual use from routing other users' requests through a subscriber's credentials.

## Factory implications

[The token distributor](../../bin/factory-token) can replicate a personal subscription token across repositories. [Anthropic recommends API authentication for shared cross-repository secrets](https://code.claude.com/docs/en/github-actions). Treat that as guidance. For a subscription-only trial, keep each CLI's credentials on the trusted worker, remove paid fallback paths and run ordinary CI separately. Isolate untrusted builds from credentials and reject externally supplied agent prompts. Local authentication still sends requests to the vendor.

For a public change, pair unattended Claude work with owner-initiated interactive Codex review, or reverse the roles with interactive Codex implementation. Queue when the independent vendor is unavailable. Keep merge approval with the owner.
