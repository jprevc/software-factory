Superseded by [0014](0014-agent-tokens-never-carry-workflows.md): the agents' token no longer carries the Workflows permission.

# Agents push with the Factory app's token

Implement and the Steward push with a 1-hour token of the Factory app, which has the Workflows permission, instead of the Claude app's token, which doesn't. Agents can then fix CI workflows and keep PRs whose branch predates a workflow change working, and their pushes start CI. The Owner accepted the risk that an Agent PR can change a workflow that runs with the repo's secrets: the PR review is where that is caught. Without the app's secrets the agents fall back to the Claude app.

## Consequences

- A run longer than 60 minutes outlives its token. Deferred until it happens: issues should be small, and the agent can split one.

The token never reaches the agent's step, and never runs anything the agent could have written. The board workflows and `triage.yml` set `GH_TOKEN` per step, not per workflow or job. Publishing pushes from a fresh repo, with a script copied before the agent started, so a hook, `core.hooksPath` or `core.fsmonitor` in the agent's clone doesn't run with the token. `implement.yml` and the Steward are the exception this ADR describes: the agent itself pushes there.
