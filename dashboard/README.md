# Factory dashboard

A Django project (ADR 0012). Python 3.12, managed with `uv`.

## Develop

    uv run --project dashboard python manage.py runserver

The database is `~/.local/state/factory-dashboard/db.sqlite3`; set `FACTORY_DASHBOARD_DB` to use another file (tests use `:memory:`). Any Host other than `bosgame:8600` redirects there, so browse a dev server via `curl -H 'Host: bosgame:8600'` or an `/etc/hosts` entry, or hit `/healthz`, which is exempt.

## Serve

    uv run --locked --project dashboard gunicorn factory_dashboard.wsgi --worker-class gthread --workers 2 --threads 4 --bind 0.0.0.0:8600

Run `manage.py collectstatic` first. systemd units and the deploy script come in a later issue.

## Check

`scripts/check` has a `== dashboard` section: ruff, mypy, pytest, `manage.py check` and `makemigrations --check`. It fails on a stale `uv.lock`; refresh it with `uv lock --project dashboard`.
