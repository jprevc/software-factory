# The Steward keeps the Owner's PRs too

The Steward keeps every open PR from a branch of the repo itself that is an Agent PR (`agent/*`) or authored by the Owner, such as one a local session opened. Before, it kept Agent PRs only, so a PR with no issue behind it had nobody to answer its review, fix its red CI or merge in the default branch: it sat unseen until the Owner noticed.

Filing an issue for every change instead was rejected: a session that has already found and fixed the cause, often with access to the host, would hand the work to triage and implement to find again, and an instruction to do so is followed only most of the time.

The trust is unchanged. The Owner's branch is code only the Owner and the factory's apps can push, as `agent/*` is, so the Steward may still run the checkout's code (`restrict_untrusted_prs: "false"`). Forks stay out, and so do bots' PRs, such as Dependabot's, which stops updating a PR once someone else pushes to it. Only the Owner's text reaches the agent (ADR 0005).

The Owner's draft PRs are work in progress: CI and conflicts start no Round on them, only the Owner's own review or comment does. The Owner may push to the same branch as a Round, so a Round whose push is rejected merges the branch in and pushes again; it never force-pushes.
