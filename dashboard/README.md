# Factory dashboard

A Django project (ADR 0012). Python 3.12, managed with `uv`.

## Develop

    uv run --project dashboard python manage.py runserver

The database is `~/.local/state/factory-dashboard/db.sqlite3`; set `FACTORY_DASHBOARD_DB` to use another file (tests use `:memory:`). Any Host other than `FACTORY_CANONICAL_HOST` (default `bosgame:8600`, set in `host.env`) redirects there, so browse a dev server via `curl -H 'Host: bosgame:8600'` or an `/etc/hosts` entry, or hit `/healthz`, which is exempt.

## Collect

    uv run --project dashboard python manage.py collect

Reads `~/.config/factory-relay/apps.json` (or `FACTORY_APPS_JSON`) and fills the database from GitHub for every app repo and the Board, with a token from `host/factory-github-token` (or `FACTORY_GITHUB_TOKEN`). Requests are ETag-cached in the database; below 20% of the rate limit it collects only what Now needs. Tests run on recorded responses in `dashboard/tests/fixtures/` (`record` re-records them from public repos).

`collect` also reads what only the host has: new lines of `deploys.jsonl` (Deploys, each also an Event), the units' state, the autodeploy pause flags and `relay.json` (`FACTORY_RELAY_STATE`, default `~/.local/state/factory-relay`), and the latest weekly report (`FACTORY_REPORT_STATE`, default `~/.local/state/factory-report`) with the audit's answer from its Board issue. A host change (a unit's result, a pause or unpause) is appended as an Event. A merged Agent PR is deployed by the first `deployed` Deploy of its app after the merge (`core.local.deployed_at`); repos without autodeploy, including `software-factory`, end at merged.

### Backfill

    uv run --project dashboard python manage.py collect --since 2026-01-01
    uv run --project dashboard python manage.py import_local

`collect --since <date>` runs the same code path over every issue and PR changed since that date, with their Events and comments, and over the runs and artifacts GitHub still keeps (90 days). `import_local` then imports what GitHub no longer has: the old dashboard's metrics cache (`FACTORY_METRICS_CACHE`, default `~/.local/state/factory-dashboard/metrics`; a file's mtime is the run's finish time), all of `deploys.jsonl`, `history.jsonl` as one Report per week with totals only, and `latest.json` for the latest week's detail. Override the directories with `--metrics-dir`, `--relay-state` and `--report-state`. It prints counts, to compare with the old dashboard at the cutover, and running it twice adds nothing.

## Schedule

`manage.py scheduler run` is the one supervised process that starts Tasks (one slot, a disposable worker started from `$FACTORY_WORKER_COMMAND`). A claim is one conditional UPDATE, so two schedulers racing for a Task yield one claim. `scheduler pause [reason]` and `resume` set the Owner's global pause in the database: it survives a restart and stops new starts and resumes, not running work. `cancel <id>` and `priority <id> <n>` touch only that Task. A worker reports `heartbeat` (alive), `progress <id> <note>` (something it confirmed) and `complete`; the Tasks tab shows them apart.

The deployed `factory-scheduler.service` sets `FACTORY_WORKER_COMMAND` to `sudo -n -u factory-exec /usr/local/libexec/factory-exec-run worker`, so a queued Sweep runs on bosgame as `factory-exec` (its home, its rootless Docker, its firewall); only `FACTORY_TASK_*` crosses. The worker reports through the Owner's `factory-scheduler-report.socket`, not the database. In that run: the worker builds the `factory-sweep` skill's inputs (only the Owner's and the factory's words), runs the skill in the executor's box with no GitHub token, and reports the findings with `scheduler complete <id> --result '<findings JSON>'`. Any run that did not finish is reported with `scheduler fail <id> --reason ...`, which cancels the Task: never an empty success. A security finding is dropped before the result, and the agent's output stays in the executor's private state. Any other Task ends failed there until it has a local run. Turning discovery on is separate (`FACTORY_DISCOVERY`).

Each pass judges the queued Tasks in order (an Owner override, then the lane urgent, feedback, work, routine, with long waits promoting routine work up to work; then priority; then oldest) and decides profile, capacity and slot together (`core/dispatch.py`, `core/dispatcher.py`). Automatic prefers the role's intended tier and the provider with more headroom, and never goes below the minimum tier; Fixed waits for its profile; only the Owner lowers a minimum. A provider's every window must have a fresh reading that, after what other Tasks have reserved, still covers the attempt plus the interactive reserve (15 % by default; an exact fit passes). Reservations are released when a Task ends. CPU, memory and disk headroom and the free slot are judged too, and the Tasks tab shows the primary and secondary blockers, the elapsed wait, the next check and the evidence as it stood at decision time. `override <id>` and `lane <id> <name>` set the Owner override and the lane; the thresholds are on the Config tab (group Tasks).

On start the scheduler checks each running Task's worker before replaying anything. A worker that survived is kept (**Recovering** ends). A lost worker with no unconfirmed remote write resumes once (**Waiting to resume**, then running). Anything uncertain, a second loss or an unreadable worker ref, shows **Owner action required** with the last confirmed evidence, and holds the slot until the Owner cancels it. Run `scheduler run --once` to try it with fixtures.

The scheduler loop also runs the **rollout** (`core/rollout.py`, ADR 0028): it moves the routes `triage`, `steward` and `implement` of each repo in `run-targets` to the local executor, lead-finder first, proves each after N clean local runs (Config tab), and rolls a route back and holds it on every repo after a failed, stuck or duplicated run. The Tasks tab has the one switch (off when deployed) and shows each repo's routes as waiting, cutting over, proving, proven or rolled back. It runs `factory-execute` from `$FACTORY_EXECUTE_COMMAND` (the unit sets it to the same `factory-exec-run`, as `factory-exec`) and reads its runs from `$FACTORY_EXECUTE_OUTCOMES` (`/var/lib/factory-outcomes/outcomes.jsonl`, readable by the Owner's group; the rest of `factory-exec`'s home stays closed).

## Diagnostics

    uv run --project dashboard python manage.py diagnostics <project> <directory>

A project declares its approved diagnostics in `.factory/diagnostics.json` (`version` 1, then `operations`), versioned with its code. Each operation names one source: `jsonl` (a log of JSON lines), `sqlite` (one fixed `select`, opened read-only) or `host` (`disk_free_fraction`, `load_per_cpu`), one `measure` (`count`, `sum`, `max`), the `labels` a result may carry, and the bounded integer `arguments` a caller may pass. The command collects each declared operation once and stores a `DiagnosticEvidence` row; agents read those rows, never the source.

Collection is closed: an undeclared operation or argument, an out-of-range value, a source path that leaves the project and a query that is not a single `select` are rejected. Records are reduced to labelled numbers before storage; a label outside the declared list becomes `other`, and a failure is one fixed reason (`core.diagnostics.REASONS`), never an exception text or a record. Each row carries the definition's revision hash, when it was collected and the newest data's time, so freshness and failures show. Rows older than 14 days are pruned.

## Activity

`/activity` builds its threads on each request (`core/activity.py`). Its Deployed stops need `apps.json` (`FACTORY_APPS_JSON`, as for `collect`) to know which repos autodeploy; without it a merged PR ends at Merged and every Deploy lands in a Host thread.

## Serve

    uv run --locked --project dashboard gunicorn factory_dashboard.wsgi --worker-class gthread --workers 2 --threads 4 --bind 0.0.0.0:8600

Run `manage.py collectstatic` first. On bosgame, systemd runs it: see below.

## Check

`scripts/check` has a `== dashboard` section: ruff, mypy, pytest, `manage.py check` and `makemigrations --check`. It fails on a stale `uv.lock`; refresh it with `uv lock --project dashboard`.

## Install on bosgame

The factory installs nothing here; the Owner does, during the cutover.

1. Install `uv` with Astral's standalone installer, into `~/.local/bin`:

        curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=~/.local/bin UV_NO_MODIFY_PATH=1 sh

2. Clone the repo to `~/Documents/git/software-factory` (or set `FACTORY_CHECKOUT` in `~/.config/factory-relay/host.env`, which `deploy-factory-host` creates; see [docs/setup.md](../docs/setup.md#set-these-in-hostenv)) and set up the venv and database:

        cd ~/Documents/git/software-factory/dashboard
        ~/.local/bin/uv sync --locked --no-dev
        ~/.local/bin/uv run --no-sync python manage.py migrate
        ~/.local/bin/uv run --no-sync python manage.py collectstatic --noinput

3. Backfill the history (replaces the old dashboard's `history.jsonl`; skip on a fresh start): run the backfill command from the cutover issue (#21).
4. Install the units and the deploy script by copy, never by symlink into the checkout:

        cp host/systemd/factory-dashboard*.service host/systemd/factory-dashboard-collect.timer host/systemd/factory-report.service ~/.config/systemd/user/
        install -m 755 host/deploy-factory-dashboard ~/.local/bin/
        systemctl --user daemon-reload
        systemctl --user enable --now factory-dashboard.service factory-dashboard-collect.timer

5. Add the `factory-dashboard` entry from `host/apps.example.json` to `~/.config/factory-relay/apps.json`, so `factory-autodeploy` runs `deploy-factory-dashboard` after each merge.

`deploy-factory-dashboard` fast-forwards the checkout. If nothing under `dashboard/` changed it stops. Otherwise it syncs the venv, stops the collect timer, backs up the database with SQLite's online backup, migrates, runs `collectstatic`, restarts the service and checks `/healthz` for 90 s. On failure it restores the previous commit, its venv and the database backup, and exits non-zero. The timer always restarts.

## Opening an Agent PR in a VS Code worktree

Each browser opts in on the Config tab, under "This browser", which sets a long-lived cookie. With it, open Agent PRs get an icon button on Now's Cards and on their Activity thread header, linking to `wt:<encoded PR URL>`. Without it, nothing shows. The desktop must handle the `wt:` scheme: the setup line is in the Owner's `~/git/home/docs/workstation.md`, in another repo.

## Board history migration (stage 6)

`python manage.py board_history` moves the private Board's incidents, retros, reports and security findings into `BoardRecord`s. Export the Board first: `gh issue list --repo OWNER/factory-board --state all --limit 1000 --json number,title,body,labels,state,createdAt,closedAt,comments > board.json` (keep the file off the public tracker).

- `import board.json`: idempotent; rerun on a fresh export to replay changes made during the transition. It prints counts only. A dangling link or a count mismatch exits non-zero and records the run as `paused`: nothing is deleted and the Board stays the prior store.
- `backup DEST --passphrase-file F`: writes an AES-256 (GnuPG, authenticated) copy, owner-only, to `DEST`. Point `DEST` at storage off the host; the passphrase file lives elsewhere.
- `verify-restore FILE --passphrase-file F`: decrypts and compares with the store. `restore FILE` rebuilds an empty store.
- `status`: `ready to retire` is true only after a clean import and a matching restore. Retiring the Board is the final transfer's job, not this command's.
