# Shared tools run from this repo; each App repo keeps only an adapter

Helper scripts that do the same job in every App repo, starting with the before/after screenshots (`compare`, `playwright`, `publish-shots`), live once in this repo as a Python package under `tools/`. An App repo runs them from `main` through a one-line shim that keeps its command, such as `exec uvx --from "git+https://github.com/<owner>/software-factory#subdirectory=tools" factory-shots compare "$@"` in `scripts/compare`. What only that repo knows lives in the repo as a small adapter: how to start its app with demo data on a given port, a page that answers once it is up, and its pages, in `.factory/shots.toml` and its own start script.

Why: the copies drifted. By December 2026 three repos had three different `compare` scripts, with different port schemes, health checks, shooters (Python and Node) and features. A fix was copied by hand from one to the next (pursegraph #268) while the third repo kept the bug. Most of each copy is the same machinery: a worktree of the base branch, free ports, waiting on a live server, shooting, side-by-side images, cleanup. Only the adapter differs.

This follows [0002](0002-one-router-pass-through-callers.md): the Callers pass through to the Router, and the shims pass through to the tools. It leaves [0009](0009-rules-live-in-each-repo.md) unchanged. Rules are the Owner's policy for a repo, so each repo keeps its own copy and adopts it by PR. Tools are machinery, like the workflows, so they are shared.

## Consequences

- A merged change to `tools/` reaches every App repo at once, as a Router change does. `scripts/check` runs the tools against a small fixture app, and factory PRs touching `tools/` are reviewed with that blast radius in mind.
- Both sides of a comparison run under the same tool version. The "before" side no longer runs its own, older copy of the script.
- The repos are public, so `uvx` fetches the package without a token. `uv` caches it, so it needs the network only when `main` has moved.
- Shots are taken with Python Playwright, installed on demand by `uv`. App repos no longer need Node for screenshots.
- `setup-software-factory` brings the shims and an adapter skeleton into new repos. A tool used by only one repo stays in that repo until a second repo needs it.
- To roll a change out one repo at a time, a shim pins a tag (`@v1`) instead of `main`. Until that is needed, every shim runs `main`.
