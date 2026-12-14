# All repos

Every factory repo.

## UI repos keep their before/after screenshot script in the repo

**Kind:** standard
**Rule:** A repo with a UI keeps one script that retakes before/after screenshots of its pages, documented in `docs/agents/screenshots.md` and linked from `CLAUDE.md`. A PR that changes what the UI shows carries those shots in its Evidence.
**How:** Add this to `CODING_STANDARDS.md` and create the files it names, copying pursegraph's `scripts/compare`, `scripts/shots.js`, `scripts/publish-shots` and `docs/agents/screenshots.md`, adapting the pages and demo data. Its **Publish** section must name the upload host: an orphan branch `shots/<n>` in the same repo, with the URL prefix `https://raw.githubusercontent.com/<owner>/<repo>/shots/<n>`, as in this repo's `docs/agents/screenshots.md`. Without a named host, implement runs either invent a branch or skip publishing (#154).

    ## Screenshots for UI changes
    - Before/after screenshots come from `scripts/compare`, documented in `docs/agents/screenshots.md`. Run it; extend it when a page it doesn't cover changes. Write no one-off screenshot script.
    - It runs on synthetic demo data, never real data.
    - Shots are published on an orphan branch `shots/<n>`, never on the PR branch.
    - `scripts/compare` serves each side on a free port: it probes upward from its default port and stops with the server's log if the server exits, so another server already listening is never shot in its place (#177).

**Source:** https://github.com/jprevc/software-factory/pull/53#issuecomment-7645267893, https://github.com/jprevc/software-factory/pull/177#issuecomment-7704175477
