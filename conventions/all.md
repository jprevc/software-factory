# All repos

Every factory repo.

## UI repos keep their before/after screenshot script in the repo

**Kind:** standard
**Rule:** A repo with a UI keeps one script that retakes before/after screenshots of its pages, documented in `docs/agents/screenshots.md` and linked from `CLAUDE.md`. A PR that changes what the UI shows carries those shots in its Evidence.
**How:** Add this to `CODING_STANDARDS.md` and create the files it names, copying pursegraph's `scripts/compare`, `scripts/shots.js`, `scripts/publish-shots` and `docs/agents/screenshots.md`, adapting the pages and demo data:

    ## Screenshots for UI changes
    - Before/after screenshots come from `scripts/compare`, documented in `docs/agents/screenshots.md`. Run it; extend it when a page it doesn't cover changes. Write no one-off screenshot script.
    - It runs on synthetic demo data, never real data.

**Source:** https://github.com/jprevc/software-factory/pull/53#issuecomment-7645267893
