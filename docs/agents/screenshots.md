# Screenshots

Before/after shots of the `dashboard/` app come from one script. Run it; write no one-off screenshot script.

## Run

    scripts/compare <n> <out-dir> [page...]

It checks out `origin/<default branch>` into a temporary `git worktree`, then runs that and this worktree in turn on `bosgame:8600` (the only host the dashboard answers to; Chromium maps it to localhost). Each side gets a throwaway sqlite database (`FACTORY_DASHBOARD_DB`) filled with synthetic demo data. It shoots each page in light and dark, at desktop (1280 px) and phone (390 px) size, into `<out-dir>/before/` and `<out-dir>/after/` as `<page>-<desktop|phone>-<light|dark>.png`. Pages: `now`, `activity`, `metrics`, `report`, `config`; default all. A page the base side answers 404 for (a new page) is skipped on `before/`. The worktree and server are removed on exit.

`scripts/playwright` runs the Python helper with Playwright, installed on demand by `uv`; it is not a dashboard dependency. It uses the system Chromium if there is one (`CHROMIUM` overrides), and otherwise installs Playwright's.

Shrink a shot to 1280 px wide before reading it.

## Publish

    scripts/publish-shots <out-dir> <url-prefix> <shot>...

prints a Before/After Markdown table for the PR's Evidence. Upload the chosen files so that `<url-prefix>/before/<shot>` and `<url-prefix>/after/<shot>` resolve; a shot with no `before/` file shows `new`.

## Demo data

`scripts/demo_data.py` holds it: invented repos (`demo/…`), work items, Runs, a Deploy, a Report. It is synthetic; never copy real data into it. It runs on both sides, so keep to long-stable model fields.

## Extend it

- New page: add its name and path to `PATHS` in `scripts/shoot.py`, and to the default list in `scripts/compare`.
- A page needs data the demo lacks: add rows to `scripts/demo_data.py`.
