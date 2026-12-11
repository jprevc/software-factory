# The factory never merges PRs or closes issues

The Owner's review of the PR is the only human gate, and merging is how the Owner says yes. Agents are denied `gh pr merge` and closing issues; they suggest closing, and the Owner closes. Because the PR review is the gate, a `ready` Verdict starts implement straight away: approving the Brief as well would be a second gate on the same work.
