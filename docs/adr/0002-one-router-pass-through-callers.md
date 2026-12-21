Partly superseded by [0028](0028-the-factory-moves-routes-by-itself.md): every route on every App repo now runs on the local executor, so the Router and the Callers are the restore path, not the live one, and go once the Owner approves removing the workflows ([`docs/agents/retired-workflows.md`](../agents/retired-workflows.md), [`docs/retirement.md`](../retirement.md)). The decision below still describes how a hosted route is wired.

# One Router here, pass-through Callers in the App repos

Each App repo has a single workflow, a verbatim copy of `skills/setup-software-factory/factory.yml`, that forwards every event the factory might need to the Router in this repo with the most permissions any job needs. The Router and the reusable workflows decide what runs. A change to the factory, even a new loop, is then one PR here that reaches every App repo when it merges, instead of a PR per repo.

## Consequences

- A merged change here reaches every App repo at once, so factory PRs are reviewed with that blast radius in mind.
- A called job may not ask for more permission than the Router job grants it, or GitHub refuses the whole run at startup, silently. `scripts/check` guards this.
- This repo's Caller is `self.yml`, because `factory.yml` here is the Router; a PR that changes the Router doesn't change the file that started its run.
