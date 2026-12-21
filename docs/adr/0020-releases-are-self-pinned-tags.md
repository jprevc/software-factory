Partly superseded by [0028](0028-the-factory-moves-routes-by-itself.md): this repo's own routes run on the local executor, not through a Caller. A Release is still how an Adopter's hosted Caller pins the factory.

# Adopters call a Release; a Release is a tag that names itself

An Adopter's Caller calls `jprevc/software-factory/.github/workflows/factory.yml@v1` instead of a fork. A **Release** `vX.Y.Z` is a commit that `main` never contains: on it, every own ref (`jprevc/software-factory/...@main`) is rewritten to `@vX.Y.Z`. The major tag `vN` is moved to the latest compatible Release. The skills follow the same ref, because `run-agent` loads the `software-factory` plugin from its own checkout (`github.action_path`), not from the marketplace URL. The Owner's own App repos and `self.yml` keep calling `@main`, so every merge is still dogfooded before it is released.

Why:

- **A fork was the longest setup step.** Each Adopter forked this repo, kept it public, enabled Actions and `sed`ed about 30 files. The Caller was already generic (`github.repository_owner`, secrets from the caller), so the router's nested refs were the only thing tying it to one account.
- **Self-pinned, not `@v1` inside.** The nested refs name the exact `vX.Y.Z`, so moving `v1` changes which Release a Caller enters but never what that Release calls. A Release can't end up running half of one version and half of another.
- **Not on `main`.** If `main` carried `@v1`, this repo's own runs would test the previous Release, and a change could only be tried after it was tagged.
- **One number.** `plugin.json`'s `version` on `main` is the next Release. The Owner bumps it in an ordinary PR, where "is this compatible?" gets reviewed. A Caller written for `vN` must keep working: same inputs, secrets, permissions and labels. Anything else is `vN+1`.
- **Cut locally.** `bin/factory-release` runs with the Owner's own git credentials. The release commit changes `.github/workflows/`, and GitHub refuses such a push from `GITHUB_TOKEN` or from any app token without Workflows. [0014](0014-agent-tokens-never-carry-workflows.md) keeps Workflows off every token the factory mints.

Rejected:

- Nested refs left at `@main`: the Adopter would get a tagged router that calls `main` everywhere below it.
- A `release.yml` with a second app that has Workflows: a new secret that can change workflows, against the spirit of 0014.
- A ref on the plugin marketplace URL: `claude-code-action` accepts only URLs ending in `.git`, or a local path.

## Consequences

- Amends [0002](0002-one-router-pass-through-callers.md) and [0017](0017-shared-tools-run-from-this-repo.md): a merge reaches every App repo that calls `main` (the Owner's). Adopters get it at the next Release.
- `scripts/check` requires every own ref on `main` to be exactly `@main`, so the release rewrite is one substitution. The release script checks that none is left, and runs `scripts/check` on the release commit before tagging.
- `setup-software-factory` drafts the Caller and the screenshot shims at `@v1` for an Adopter, and at `main` when the App repo's owner owns the factory.
- `mattpocock-skills` still comes unpinned from `claude-plugins-official`.
- The Board, the Sweeps, the Audit and the host still need a fork. The Audit changes the factory itself, and the host runs from a clone.
