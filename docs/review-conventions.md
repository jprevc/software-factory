# Reviewing factory PRs

The factory learns only from what is written on the PR. Feedback given in a chat session is lost to it.

- **Review on GitHub**, with inline comments or a review. Don't do it in a Claude session.
- **Prefix process feedback with `factory:`.** Use it for comments about how the work was done, not about this one change: `factory: this test passes without the change`, `factory: too many code comments`, `factory: screenshots weren't needed for a backend change`. The retro loop turns these into changes to the skills, checks or CLAUDE.md.
- Leave code-only feedback without a prefix. A later factory run on the same branch addresses it.
- **Merge it yourself.** The factory never merges or closes issues, and its sessions are denied `gh pr merge`.
- **Not right at all?** Close the PR with a `factory:` comment saying why. A rejected PR is the strongest signal the factory gets.
