# Factory dashboard

A Django project (ADR 0012). Python 3.12, managed with `uv`.

## Develop

    uv run --project dashboard python manage.py runserver

The database is `~/.local/state/factory-dashboard/db.sqlite3`; set `FACTORY_DASHBOARD_DB` to use another file (tests use `:memory:`). Any Host other than `bosgame:8600` redirects there, so browse a dev server via `curl -H 'Host: bosgame:8600'` or an `/etc/hosts` entry, or hit `/healthz`, which is exempt.

## Collect

    uv run --project dashboard python manage.py collect

Reads `~/.config/factory-relay/apps.json` (or `FACTORY_APPS_JSON`) and fills the database from GitHub for every app repo and the Board, with a token from `host/factory-github-token` (or `FACTORY_GITHUB_TOKEN`). Requests are ETag-cached in the database; below 20% of the rate limit it collects only what Now needs. Tests run on recorded responses in `dashboard/tests/fixtures/` (`record` re-records them from public repos).

## Serve

    uv run --locked --project dashboard gunicorn factory_dashboard.wsgi --worker-class gthread --workers 2 --threads 4 --bind 0.0.0.0:8600

Run `manage.py collectstatic` first. On bosgame, systemd runs it: see below.

## Check

`scripts/check` has a `== dashboard` section: ruff, mypy, pytest, `manage.py check` and `makemigrations --check`. It fails on a stale `uv.lock`; refresh it with `uv lock --project dashboard`.

## Install on bosgame

The factory installs nothing here; the Owner does, during the cutover.

1. Install `uv` with Astral's standalone installer, into `~/.local/bin`:

        curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=~/.local/bin UV_NO_MODIFY_PATH=1 sh

2. Clone the repo to `~/Documents/git/software-factory` and set up the venv and database:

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
