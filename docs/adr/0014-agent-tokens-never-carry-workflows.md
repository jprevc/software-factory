# Agent tokens never carry the Workflows permission

Supersedes [0006](0006-agents-push-as-the-factory-app.md). Implement and the Steward still push with a 1-hour token of the Factory app, but the token is minted with only contents, pull requests and issues (write) and actions (read). It never has Workflows, even if the app was installed with it.

Why: a pushed `agent/*` branch can carry a workflow that runs with the repo's secrets before anyone reviews it. A repo with publishing secrets can't catch that afterwards, so 0006's "the PR review catches it" is no longer accepted.

## Consequences

- Agents can't fix CI workflow files. When a change to `.github/workflows/` is needed, or a push is refused for touching them, the agent leaves the file unchanged, puts the needed change as a diff in the PR text, carries on with the rest and says so in its final report.
- "Update branch" can fail on a branch that is behind a workflow change. The owner then updates it by hand.
- `update.yml` is unchanged: it mints its own token with contents and pull requests only and runs no agent code.
- The app's installed permissions are the owner's to trim in GitHub settings; the explicit list in the action is what enforces this.
