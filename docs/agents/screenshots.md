# Screenshots

Before/after shots of the `dashboard/` app come from one script. Run it; write no one-off screenshot script.

## Run

    scripts/compare <n> <out-dir> [page...]

It checks out `origin/<default branch>` into a temporary `git worktree`, then runs that and this worktree in turn on `bosgame:8600` (the only host the dashboard answers to; Chromium maps it to localhost). Each side gets a throwaway sqlite database (`FACTORY_DASHBOARD_DB`) filled with synthetic demo data. It shoots each page in light and dark, at desktop (1280 px) and phone (390 px) size, into `<out-dir>/before/` and `<out-dir>/after/` as `<page>-<desktop|phone>-<light|dark>.png`. Pages: `now`, `activity`, `metrics`, `report`, `config`; default all. A page the base side answers 404 for (a new page) is skipped on `before/`. The worktree and server are removed on exit. If something else already listens on port 8600 (a second `scripts/compare`, a dev dashboard), it serves on the next free port up to 8699; the browser still asks for `bosgame:8600` and is mapped there.

`scripts/playwright` runs the Python helper with Playwright, installed on demand by `uv`; it is not a dashboard dependency. It uses the system Chromium if there is one (`CHROMIUM` overrides), and otherwise installs Playwright's.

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

- New page: add its name and path to `PATHS` in `scripts/shoot.py`, and to the default list in `scripts/compare`.
- A page needs data the demo lacks: add rows to `scripts/demo_data.py`.
