# Screenshots

Before/after shots of the `dashboard/` app come from one tool. Run it; write no one-off screenshot script.

## Run

    scripts/compare <n> <out-dir> [page...] [--state SCRIPT]

`scripts/compare` and `scripts/publish-shots` are shims: the tool is `factory-shots`, the Python package in `tools/` ([ADR 0017](../adr/0017-shared-tools-run-from-this-repo.md)). Every App repo runs it from this repo's `main` through `uvx`; a repo keeps only the two shims and an adapter. To test a change to `tools/` before it merges, run the shim with `FACTORY_TOOLS=<path to tools/>`.

compare checks out `origin/<default branch>` (or `BASE=<ref>`) into a temporary `git worktree`: that is the before side; this worktree is the after side. It starts each side with the adapter's `serve` command on a free port (probing up from 8600, giving up after 100; the second side is probed once the first is chosen), waits for the `health` path, and fails with the tail of the server's log if a server exits. With `host` set (this repo: `factory.test:8600`, set by `scripts/demo-server`, the only host the dashboard answers to) the sides run one at a time on that port, Chromium maps the host to localhost, and compare fails if the port is already taken (a second compare, a dev dashboard). Each side gets a throwaway database; `serve` seeds its own demo data.

It shoots each page in light and dark, at desktop (1280 px) and phone (390 px), into `<out-dir>/before/` and `<out-dir>/after/` as `<page>-<desktop|phone>-<light|dark>.png`, and writes side-by-side sheets (before left, after right) to `<out-dir>/cmp/`. A page one side answers 404 for (a new page) is skipped there. An unknown page name fails and lists the known ones. The servers, the worktree and the databases are removed on exit.

`--state SCRIPT` runs a repo script for states no page shows on load. It runs in each side's checkout, once that side's server is up, as `SCRIPT <side> <base-url> <out-dir>/<side>`, with `FACTORY_SHOTS_HOST_MAP` set when the browser needs the `host` mapped. Playwright is installed on demand by `uvx`, not a dashboard dependency. It uses the system Chromium if there is one (`CHROMIUM` overrides), and otherwise installs Playwright's.

### The adapter

`.factory/shots.toml`:

    serve  = "scripts/demo-server {port} {db}"  # run in each side's checkout; {db} is a throwaway path
    health = "/healthz"
    host   = "factory.test:8600"                     # optional
    [pages]
    now = "/"

Here `scripts/demo-server` migrates, loads `scripts/demo_data.py` and runs `runserver`. A side's checkout must contain the adapter's `serve` command, so a repo's first adapter PR has no working before side.

Shrink a shot to 1280 px wide before reading it.

## Publish

    scripts/publish-shots <out-dir> <url-prefix> <shot>...

prints a Before/After Markdown table for the PR's Evidence. Upload the chosen files so that `<url-prefix>/before/<shot>` and `<url-prefix>/after/<shot>` resolve; a shot with no `before/` file shows `new`.

Upload them to an orphan branch `shots/<n>`, where `<n>` is the issue number (for a PR without an issue, use the PR's branch name with `/` replaced by `-`). The PR branch gets no images. The repo is public, so this URL prefix loads in the PR:

    https://raw.githubusercontent.com/jprevc/software-factory/shots/<n>

Push it from a temporary worktree so your own checkout stays as it is:

    git worktree add --orphan -b shots/<n> "$tmp"
    cp -r <out-dir>/before <out-dir>/after "$tmp"/
    git -C "$tmp" add -A && git -C "$tmp" commit -m "Shots for #<n>"
    git -C "$tmp" push origin shots/<n>
    git worktree remove "$tmp"

If `shots/<n>` already exists (a later round of the same issue), base the worktree on `origin/shots/<n>` instead and push a new commit on top. Never force-push.

## Demo data

`scripts/demo_data.py` holds it: invented repos (`demo/…`), work items, Runs, a Deploy, a Report. It is synthetic; never copy real data into it. It runs on both sides, so keep to long-stable model fields.

## Extend it

- New page: add its name and path under `[pages]` in `.factory/shots.toml`.
- A page needs data the demo lacks: add rows to `scripts/demo_data.py`.
