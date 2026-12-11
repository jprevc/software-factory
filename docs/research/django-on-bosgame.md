# Running the Django dashboard on bosgame

Research for #8 (map #5). Question: for the `uv`-managed Django dashboard (`dashboard/`, ADR "dashboard as Django app") running on bosgame as a user systemd service, what serves HTTP, how collection runs, how SQLite is configured for one writer and web readers, how static files are served without nginx, and how it is updated.

## Recommendation

| Concern | Choice |
|---|---|
| HTTP server | **gunicorn**, `gthread` workers (2 workers x 4 threads), bound to `0.0.0.0:8600`, in a user service `factory-dashboard.service` |
| Collection | **`manage.py collect` as a `Type=oneshot` service on a systemd timer** every 60 s (`factory-dashboard-collect.timer`), the same shape as `factory-relay` and `factory-autodeploy` |
| SQLite | WAL, `synchronous=NORMAL`, `transaction_mode: IMMEDIATE`, `timeout: 20`, no `ATOMIC_REQUESTS`; collector fetches first, then writes in one short transaction. Database under `~/.local/state/factory-dashboard/` |
| Static files | **WhiteNoise** middleware with `CompressedManifestStaticFilesStorage`; htmx and the chart library vendored into `static/`; `collectstatic` at deploy |
| Update path | A host script `deploy-factory-dashboard`, run by **`factory-autodeploy`** through an `apps.json` entry for this repo: fast-forward the checkout, `uv sync --locked --no-dev`, stop the collect timer, back up the DB, `migrate`, `collectstatic`, restart the web service, health-check, start the timer, roll back on failure. Runnable by hand too |

## Current state on the host (from this repo)

- Host tools are copied into `~/.local/bin` and units into `~/.config/systemd/user` (README, "Host"). The dashboard today is `host/factory-dashboard`: one stdlib script whose `serve` mode starts a collector thread (`collector()`, sleeps `max(30, interval - elapsed)`) and a `ThreadingHTTPServer` on `0.0.0.0:8600`. Its unit runs `serve --port 8600 --interval 60` with `Restart=on-failure`.
- Periodic host jobs are already `Type=oneshot` services on timers (`factory-relay.timer`, `factory-autodeploy.timer`: `OnBootSec=`, `OnUnitInactiveSec=5min`).
- `factory-autodeploy` (every 5 min) reads `~/.config/factory-relay/apps.json`; for each app with a `deploy` command it fetches `checkout`/`branch`, waits until every non-`factory / ` check run on the new commit is green, runs the deploy command under `flock deploy.lock`, records `deploys.jsonl` and notifies ntfy. A failed commit is not retried. The existing per-app deploy scripts back up data, build, swap and roll back if the app does not answer within 90 s (README).
- Caveat found while reading: `factory-relay` iterates every `apps.json` app and calls `check_glitchtip`, which indexes `app['glitchtip_project']` unconditionally (`host/factory-relay`, `check_glitchtip`). An entry for this repo without GlitchTip would raise `KeyError` every run (caught per app, but the run exits 1). The relay needs a one-line guard (skip when there is no `glitchtip_project`) before the entry is added. The old dashboard and `factory-report` also treat `apps` as app repos, which matters only until they are retired.

## 1. HTTP server

- **`runserver` is ruled out.** Django: "DO NOT USE THIS SERVER IN A PRODUCTION SETTING. This lightweight development server has not gone through security audits or performance tests, hence is unsuitable for production." ([django-admin, runserver](https://docs.djangoproject.com/en/6.0/ref/django-admin/#runserver))
- **gunicorn** is the WSGI server Django documents directly: `gunicorn myproject.wsgi`, run from the directory holding `manage.py`; by default "one process running one thread listening on `127.0.0.1:8000`", so workers/threads/bind must be set. ([Django: How to use Django with Gunicorn](https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/gunicorn/))
- gunicorn "strongly recommend[s] running Gunicorn behind a proxy server", because with synchronous workers an unbuffered slow client can tie up a worker (a denial-of-service concern). Its systemd example uses `Type=notify` and `ExecReload=/bin/kill -s HUP $MAINPID`. ([gunicorn deploy docs](https://github.com/benoitc/gunicorn/blob/master/docs/content/deploy.md)) On a LAN/Tailscale-only port with one Operator, slow-client attacks are not the threat model; the `gthread` worker (threads per worker) also keeps one slow connection from blocking a whole worker. This is a judgement, not something gunicorn's docs endorse.
- **uvicorn** is an ASGI server. Nothing in the map needs ASGI (live updates are htmx partial polling, no WebSockets/SSE), so it adds an async stack for no gain.
- **granian** "Supports ASGI/3, RSGI and WSGI interface applications" (`--interface wsgi`) and can "offload static files serving directly to the server" with `--static-path-mount`. ([granian README](https://github.com/emmett-framework/granian)) It is a valid alternative (and would make WhiteNoise optional), but Django does not document it, and its tuning notes (backpressure, respawn needing kernel >= 5.14) are more surface than this tool needs. Keep it as the fallback if gunicorn ever disappoints.
- Unit detail: start gunicorn from the project's virtualenv (`dashboard/.venv/bin/gunicorn`), not via `uv run`. `uv run` would be the unit's main process with gunicorn as its child, which breaks `Type=notify` readiness and `$MAINPID` signals unless `NotifyAccess=all` is set. A plain `Type=simple` with `Restart=on-failure` (as today) is also fine; restart is the reload path below, so `ExecReload` is optional.

Sketch:

```ini
# ~/.config/systemd/user/factory-dashboard.service
[Service]
WorkingDirectory=%h/Documents/git/software-factory/dashboard
EnvironmentFile=%h/.config/factory-dashboard/env      # SECRET_KEY, ALLOWED_HOSTS
ExecStart=%h/Documents/git/software-factory/dashboard/.venv/bin/gunicorn config.wsgi \
  --bind 0.0.0.0:8600 --worker-class gthread --workers 2 --threads 4
Restart=on-failure
RestartSec=5
```

(Checkout path is illustrative: the other apps' checkouts live under `~/Documents/git/` per `host/apps.example.json`.) `DEBUG=False` means `ALLOWED_HOSTS` must list the names the desktop uses: `bosgame`, its Tailscale name/IP, its LAN IP, `localhost`.

## 2. Collection

Options weighed:

- **Django 6.0 Tasks framework: not a fit.** Django ships only `ImmediateBackend` (runs the task inline) and `DummyBackend` ("not intended for use in production"). "It does not provide a worker mechanism to run Tasks. The actual execution must be handled by infrastructure outside Django", and "Production systems should rely on backends that supply a worker process and a durable queue implementation." It has no recurring/scheduled-task API. ([Django 6.0: Tasks](https://docs.djangoproject.com/en/6.0/topics/tasks/)) The `django-tasks` backport describes itself as "A backport of `django.tasks`" and offers `run_after` for a one-off delayed run, not recurring runs. ([django-tasks README](https://github.com/RealOrangeOne/django-tasks)) Tasks would solve "run this later", not "run this every minute", and still need a worker process.
- **huey / a long-running worker:** adds a dependency and a second always-on process with its own scheduler, to do what a timer already does on this host.
- **APScheduler inside the web process:** with N gunicorn workers it runs N schedulers unless guarded, and a hung collection degrades the web process. This is the coupling the old script has (collector thread in the server).
- **Management command on a systemd timer (chosen):**
  - It is the pattern `factory-relay` and `factory-autodeploy` already use, so `systemctl --user list-timers`, `journalctl --user -u ...` and failure states work the same way.
  - No overlap by construction: if a timer elapses while its service is still running, the unit "is not restarted, but simply left running", and there is "no concept of spawning new service instances". ([systemd.timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html))
  - Web and collector are separate processes: a crash or hang in collection never takes the page down, and `TimeoutStartSec=` kills a hung run.
  - Cost is one Django start-up per minute, negligible on bosgame.

Timer detail: `AccuracySec=` "Defaults to 1min" and lets systemd fire anywhere in that window ([systemd.timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)), which for a 60 s cadence would make intervals jitter between ~60 and ~120 s. Set it explicitly.

```ini
# factory-dashboard-collect.service
[Service]
Type=oneshot
WorkingDirectory=%h/Documents/git/software-factory/dashboard
EnvironmentFile=%h/.config/factory-dashboard/env
ExecStart=%h/Documents/git/software-factory/dashboard/.venv/bin/python manage.py collect
TimeoutStartSec=5min

# factory-dashboard-collect.timer
[Timer]
OnBootSec=1min
OnUnitActiveSec=60s       # start-to-start; OnUnitInactiveSec=60s would mean 60 s after each run ends
AccuracySec=5s
[Install]
WantedBy=timers.target
```

If the map later settles on faster collection or webhooks (its "Collection cadence" open question), only the timer value changes, or a second trigger runs the same command.

## 3. SQLite: one writer, several readers

- **WAL**: "readers do not block writers and a writer does not block readers. Reading and writing can proceed concurrently." It is persistent: "PRAGMA journal_mode=WAL is persistent. If a process sets WAL mode, then closes and reopens the database, the database will come back in WAL mode." All processes must be on one host ("WAL does not work over a network filesystem"), which holds: web and collector both run on bosgame against a local file. Auto-checkpoint happens when the WAL reaches 1000 pages or the last connection closes. ([SQLite: Write-Ahead Logging](https://www.sqlite.org/wal.html))
- **`synchronous=NORMAL` in WAL**: commits skip the fsync; "the checkpoint is the only operation to issue an I/O barrier", and the cost is that "transactions are no longer durable and might rollback following a power failure or hard reset." ([SQLite WAL](https://www.sqlite.org/wal.html)) Acceptable here: the latest collection is re-fetched within a minute; history loses at most the last moments before a power cut, and the DB stays consistent.
- **Django options** (`init_command` and `transaction_mode` were added for SQLite in Django 5.1 ([5.1 release notes](https://docs.djangoproject.com/en/6.0/releases/5.1/))). Django's SQLite notes: "database is locked" means another connection held the lock past the timeout; raise `timeout` (it "won't really do anything to solve them" on its own), and "To make sure your transactions wait until `timeout` before raising 'Database is Locked', change the transaction mode to `IMMEDIATE`." With `IMMEDIATE`, "transactions should be as short as possible", so "the usage of `ATOMIC_REQUESTS` is discouraged". ([Django: SQLite notes](https://docs.djangoproject.com/en/6.0/ref/databases/#sqlite-notes)) Django's docs do not mention WAL; it is set through `init_command`.

```python
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path.home() / ".local/state/factory-dashboard/dashboard.sqlite3",
        "OPTIONS": {
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
        },
    }
}
```

- Collector shape: do all GitHub/HTTP fetching first, then write in a single `transaction.atomic()` block, so the write lock is held for milliseconds, not for the length of the network calls. Views only read, so in WAL they never wait on the collector.
- Keep the DB outside the checkout (under `~/.local/state/factory-dashboard/`, beside today's `data.json` and metrics cache) so a deploy or `git clean` cannot touch it.
- Back it up with SQLite's online backup (`sqlite3 db '.backup file'`, or Python's `sqlite3.Connection.backup`), not by copying the file, because recent commits may live in the `-wal` file.

## 4. Static files without nginx

WhiteNoise: set `STATIC_ROOT`, put `whitenoise.middleware.WhiteNoiseMiddleware` "directly after the Django SecurityMiddleware ... and before all other middleware", and set the `staticfiles` storage in `STORAGES` to `whitenoise.storage.CompressedManifestStaticFilesStorage` for compression and far-future caching. It gives "decent performance on moderate traffic sites" without a separate web server. ([WhiteNoise: Using with Django](https://whitenoise.readthedocs.io/en/stable/django.html)) WhiteNoise 6.11.0 (2025-09-18): "Support Django 6.0"; latest is 6.12.0 (2026-02-27). ([WhiteNoise changelog](https://whitenoise.readthedocs.io/en/stable/changelog.html))

Vendor `htmx.min.js` and the chart library into the app's `static/` (no CDN, no Node build, per the map). Manifest storage gives hashed file names, so a deploy never serves a stale script to an open tab; `collectstatic` must run on each deploy (it fails loudly if a referenced file is missing, which is a useful deploy check).

## 5. Update / deploy path

uv: `uv sync` with `--locked` errors "instead of updating the lockfile" if `uv.lock` is out of date (a good deploy gate); `--frozen` uses the lockfile without checking it; `--no-dev` excludes the `dev` group, which is otherwise "synced by default"; `uv sync` is exact by default and removes packages not selected. ([uv: Locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/)) `uv run --no-sync` "implies `--frozen`" ([uv CLI](https://docs.astral.sh/uv/reference/cli/)), but the units above call `.venv/bin/...` directly so no `uv` runs at service start.

`~/.local/bin/deploy-factory-dashboard` (a new `host/` script, same contract as the other `deploy-<app>` scripts):

1. `git -C <checkout> merge --ff-only origin/main` (autodeploy has already fetched). Remember the previous SHA.
2. `uv sync --locked --no-dev` in `dashboard/`.
3. `systemctl --user stop factory-dashboard-collect.timer`, then wait for `factory-dashboard-collect.service` to be inactive, so no collection runs during the migration.
4. Back up the DB (online backup, above).
5. `manage.py migrate --noinput`, `manage.py collectstatic --noinput`, `manage.py check --deploy` (optional).
6. `systemctl --user restart factory-dashboard` (a ~1 s gap; htmx polling simply retries).
7. Poll a cheap URL on `localhost:8600` for up to 90 s. On failure: restore the DB backup, check out the previous SHA, `uv sync`, restart, exit non-zero (autodeploy then notifies and marks the commit failed).
8. `systemctl --user start factory-dashboard-collect.timer`.

Wiring it to autodeploy: add an `apps.json` entry `{"name": "factory-dashboard", "repo": "jprevc/software-factory", "checkout": ..., "branch": "main", "deploy": "~/.local/bin/deploy-factory-dashboard"}` after giving `factory-relay` the `glitchtip_project` guard noted above. Autodeploy then waits for `scripts/check` CI to be green on `main` before deploying, the same as the app repos. Every merge to this repo (skills, workflows) would redeploy the dashboard; the deploy script can exit 0 early when `git diff --quiet <prev> <new> -- dashboard/` to avoid needless restarts. The deploy script itself, and the units, are still installed by hand from `host/` like the other host tools; the same script run by hand is the manual path.

Not covered here (map's "Cutover and retirement"): stopping the old `factory-dashboard.service` on :8600 and backfilling history.

## Sources

- Django 6.0: [Tasks framework](https://docs.djangoproject.com/en/6.0/topics/tasks/), [SQLite notes](https://docs.djangoproject.com/en/6.0/ref/databases/#sqlite-notes), [5.1 release notes](https://docs.djangoproject.com/en/6.0/releases/5.1/), [runserver](https://docs.djangoproject.com/en/6.0/ref/django-admin/#runserver), [Gunicorn how-to](https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/gunicorn/)
- [gunicorn deploy docs](https://github.com/benoitc/gunicorn/blob/master/docs/content/deploy.md)
- [granian README](https://github.com/emmett-framework/granian)
- [django-tasks README](https://github.com/RealOrangeOne/django-tasks)
- WhiteNoise: [Using with Django](https://whitenoise.readthedocs.io/en/stable/django.html), [changelog](https://whitenoise.readthedocs.io/en/stable/changelog.html)
- [SQLite: Write-Ahead Logging](https://www.sqlite.org/wal.html)
- [systemd.timer(5)](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)
- uv: [Locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/), [CLI reference](https://docs.astral.sh/uv/reference/cli/)
- This repo: `README.md` (Host), `host/factory-dashboard`, `host/factory-autodeploy`, `host/factory-relay`, `host/systemd/*`, `host/apps.example.json`
