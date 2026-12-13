# Pushing a change to an open Now tab within a second

Research for [#73](https://github.com/jprevc/software-factory/issues/73), a child of map [#71](https://github.com/jprevc/software-factory/issues/71). The question: once bosgame has collected a change, how does the open Now tab show it within about a second, on the current stack? This compares the options and does not choose one.

## The stack today (from the repo)

- **Server**: gunicorn `gthread`, `--workers 2 --threads 4`, on :8600 (`host/systemd/factory-dashboard.service`). WSGI (`WSGI_APPLICATION`); there is no `asgi.py` in use. The lock pins gunicorn 27.0.1, Django 5.2.20 and WhiteNoise 6.12.0 (`dashboard/uv.lock`).
- **Middleware**: `CanonicalHostMiddleware` (sync-only, `core/middleware.py`), `SecurityMiddleware`, `WhiteNoiseMiddleware` and `CommonMiddleware`. There is no GZip middleware, so nothing buffers a streamed body.
- **Client**: htmx 2.0.4 is vendored at `core/static/core/htmx-2.0.4.min.js`. No SSE extension is vendored, and there is no Node.
- **Polling**: `{% poll url seconds %}` (`core/templatetags/shell.py`) emits `hx-trigger="every Ns [document.visibilityState === 'visible']"`. Now polls the whole `/now/body` every 15 s (`DESIGN.md`, `now_body.html`). That body is not cheap: `_context("now")` runs `pipeline`, the line map and line status on every request (`core/views.py`).
- **Database**: SQLite in WAL mode with `synchronous=NORMAL`, `transaction_mode=IMMEDIATE` and `timeout=20` (`factory_dashboard/settings.py`). `CONN_MAX_AGE` is not set, so it defaults to 0 and each request opens and closes its connection.
- **Collect**: `factory-dashboard-collect.service` is a `Type=oneshot` running `manage.py collect`, started by a timer every 60 s (`OnUnitActiveSec=60`, `AccuracySec=5s`). It is a separate process from gunicorn.
- **How collect commits** (this matters for "has collect finished?"):
  1. `run_collection` → `collect.write` does one `transaction.atomic()` with the WorkItems, Events, Runs, the **`Collection` row** and the ETag cache (`core/collect.py:312`).
  2. Then `collect_local` writes in further, separate commits: Deploys from `deploys.jsonl`, `store_host` in its own `atomic()` (`core/local.py:140`), and `upsert_report` (`core/local.py:247` onwards).

  So one collect is **several commits**, and the `Collection` row lands in the first one, **before** the host state and Deploys. Today the newest `Collection` row means "the GitHub half is done", not "collect is done".

## What each source says

### htmx SSE extension (htmx 2.x)

- It is a separate file (`htmx-ext-sse`, current 2.2.4, about 9 KB unminified). It loads after htmx and is enabled with `hx-ext="sse"` on the same element as `sse-connect="<url>"`. `sse-swap="<event>"` swaps the event's data in. `hx-trigger="sse:<event>"` on a child makes it run its own `hx-get` when the event arrives. `sse-close=<event>` closes the stream. ([htmx SSE extension](https://htmx.org/extensions/sse/))
- **Reconnect**: "This extension adds its own reconnection logic (using an exponential-backoff algorithm)" on top of the browser's. ([docs](https://htmx.org/extensions/sse/)) In the 2.2.4 source this backoff only runs once the `EventSource` is `CLOSED`. The delay is `500 ms × min(2·n, 128)`, so 0.5 s, 1 s, 2 s and so on, capped at 64 s. While the browser is still `CONNECTING`, its own reconnect applies. ([sse.js 2.2.4](https://cdn.jsdelivr.net/npm/htmx-ext-sse@2.2.4/sse.js), lines 199–228)
- **Hidden tabs**: neither the extension's docs nor its source mention `visibilityState`. An `EventSource` stays open in a hidden tab unless page code closes it. ([sse.js](https://cdn.jsdelivr.net/npm/htmx-ext-sse@2.2.4/sse.js), with no `visib` anywhere)

### Server-sent events (WHATWG HTML spec)

- The initial reconnection delay is "implementation-defined … probably in the region of a few seconds". A `retry:` field sets it. On reconnect the browser sends `Last-Event-ID` if the stream gave event ids. ([HTML §9.2](https://html.spec.whatwg.org/multipage/server-sent-events.html))
- A non-200 status or a wrong `Content-Type` fails the connection, and "Once the user agent has failed the connection, it does *not* attempt to reconnect". A 204 tells the client to stop reconnecting. ([HTML §9.2](https://html.spec.whatwg.org/multipage/server-sent-events.html))
- Legacy proxies drop idle connections, so the spec suggests a comment line (`:`) "about every 15 seconds". ([HTML §9.2](https://html.spec.whatwg.org/multipage/server-sent-events.html))
- Under HTTP/1.1, each `EventSource` takes one of the browser's per-host connections. The spec warns about several pages from one site each opening one, and suggests sharing one through a shared worker. ([HTML §9.2](https://html.spec.whatwg.org/multipage/server-sent-events.html))

### Django: streaming and async under WSGI

- "Streaming responses will tie a worker process for the entire duration of the response." ([Django 5.2, StreamingHttpResponse](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects))
- Under WSGI the iterator must be sync. If it is async, Django maps it, but "the iterator must be fully-consumed, which defeats the purpose". Under ASGI, a `StreamingHttpResponse` "need not stop other requests from being served whilst waiting for I/O … long-polling, and server-sent events." ([same page](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects))
- Async views under WSGI "run in their own, one-off event loop" and give no "efficient long-running requests". ([Django 5.2, async](https://docs.djangoproject.com/en/5.2/topics/async/))
- Under ASGI: "If there is a piece of synchronous middleware, then Django must use a thread per request". All four middlewares here are sync. However, the ASGI handler iterates a streaming response's body with `async for` in the event loop, after the middleware chain has returned ([`django/core/handlers/asgi.py` 5.2.x, lines 330–336](https://github.com/django/django/blob/stable/5.2.x/django/core/handlers/asgi.py)). So the thread is held for the middleware call, not for the life of the stream. This is from reading the source; the docs do not say it.
- On ASGI, a client disconnect raises `asyncio.CancelledError` in the streaming generator ([request/response](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects)). Under WSGI the docs say nothing. In practice a sync generator learns about a disconnect only when a write fails (see gunicorn below).
- The async ORM has `a`-prefixed query methods, but "Transactions do not yet work in async mode". ([async](https://docs.djangoproject.com/en/5.2/topics/async/))

### gunicorn (27.0.1)

- `threads` "only affects the Gthread worker type". Each gthread worker runs a thread pool ([settings](https://gunicorn.org/reference/settings/), [design](https://gunicorn.org/design/)). Here that is **2 × 4 = 8 requests in progress at once**, across the whole server.
- In `gthread.py`, `handle_request` runs `for item in respiter: resp.write(item)` in the pool thread ([source](https://github.com/benoitc/gunicorn/blob/master/gunicorn/workers/gthread.py), lines 750–777). A streaming response therefore holds one of the 8 threads until the generator ends or a write raises. New connections are still accepted up to `worker_connections` (it "only affects the gthread and gevent worker types"). They are submitted to the pool and wait in its queue (`tpool.submit`, line 314).
- The heartbeat (`self.notify()`) runs in the worker's main loop, not in the request threads (line 417). So a long stream does not trip `timeout`, but it does keep the worker busy through a restart until `graceful_timeout`, after which it is force-killed. ([settings](https://gunicorn.org/reference/settings/))
- gunicorn's guide recommends gevent or an ASGI worker for "WebSockets, streaming, long-polling" and does not list sync or gthread for them. ([design](https://gunicorn.org/design/))
- gunicorn now has a **native ASGI worker** (`-k asgi`), added as beta in 24.0.0 (2026-01-23) and "Promoted from beta to stable" in 25.1.0 (2026-02-13) ([changelog](https://github.com/benoitc/gunicorn/blob/master/docs/content/news.md)). Its docs list "Django + Channels" in the compatibility table. They don't say whether plain Django ASGI without Channels is covered, and don't mention SSE by name; streaming passes 9/9. ([ASGI guide](https://gunicorn.org/asgi/)) So the locked gunicorn can serve Django's ASGI handler without a new dependency, but that is untested here.

### htmx polling (htmx 2.x core)

- A filter after the poll declaration gates each tick: `every 1s [!document.hidden]`. ([hx-trigger](https://htmx.org/attributes/hx-trigger/))
- A **204 is not swapped** and is not an error. A 286 stops polling. "Load polling" is an element with a delayed `load` trigger that replaces itself. ([docs](https://htmx.org/docs/))
- `HX-Trigger` response headers fire client events, and `from:` listens for an event on another element, such as `document`. ([docs](https://htmx.org/docs/))

### Browser timers in hidden tabs (Chrome)

- Timers in hidden pages are checked once per second. After a page has been hidden more than 5 minutes and has been silent for 30 s, chained timers are checked once per minute. ([Chrome 88 timer throttling](https://developer.chrome.com/blog/timer-throttling-in-chrome-88)) With the `[visible]` filter a hidden tab sends nothing anyway. Throttling only delays the first poll after the tab is shown again.

### SQLite WAL and change detection

- "Readers do not block writers and a writer does not block readers". One writer at a time. A reader's snapshot is fixed when its read transaction starts. All processes must be on one host, because of the shared-memory wal-index. ([WAL](https://sqlite.org/wal.html))
- The WAL file is rewound after a checkpoint (by default automatic at 1000 pages), not truncated. So its size, and by inference its mtime, is a poor change signal. ([WAL](https://sqlite.org/wal.html))
- `PRAGMA data_version` changes on a connection when "changes were committed to the database by any other connection in the interim". It is "unchanged for commits made on the same database connection" and is "a local property of each database connection". ([pragma](https://sqlite.org/pragma.html#pragma_data_version)) It is only useful on a connection that stays open across checks. Django's per-request connections (`CONN_MAX_AGE=0`) don't, so a watcher would hold its own raw `sqlite3` connection.

## The options compared

The budget: #71 wants GitHub event → Card moves in ≤ 5 s. The hop "collect has committed → tab shows it" is what this ticket covers. Each option's cost below is for that hop alone.

| | A. SSE over the current gthread WSGI | B. Poll a cheap "changed since" stamp every 1–2 s | C. Long-poll on gthread | D. SSE or long-poll on ASGI (`-k asgi`) |
|---|---|---|---|---|
| **Added latency** | About the watcher's own check interval (e.g. 0.5 s) | Mean interval/2, worst one interval (1–2 s), then one `/now/body` fetch | About the watcher's interval | About the watcher's interval |
| **Server cost per open tab** | **One of 8 threads, held for as long as the tab is open**, including while hidden. 8 tabs (or ghost connections waiting for their next failed write) starve every other request, `/healthz` included, because new requests queue behind them. | One short request per visible tab per interval, occupying a thread for a few ms (not measured here), and nothing while hidden. The heavy `/now/body` runs only when the stamp moves. | One thread per tab for up to the long-poll timeout, then re-armed: the same thread pressure as A, slightly bounded. | No thread held while waiting: a coroutine per tab. The sync middleware still runs in a thread per request, briefly. The ORM is sync, so DB checks go through `sync_to_async` or a raw connection. |
| **New code or deps** | Vendor `htmx-ext-sse` (one file, no Node). A sync generator view with a heartbeat. | A stamp endpoint (may return 204 when unchanged), a trigger on Now, and possibly a stamp collect writes last. No new JS. | A view and a `load`-re-arm template. No new JS. | An `asgi.py`, a unit change to `-k asgi`, async view(s), plus option A's client side. It changes how every page is served. |
| **Reconnect** | Browser retries after a few seconds (`retry:` sets it). Once the `EventSource` is CLOSED, the htmx extension backs off 0.5 s → 64 s cap. A deploy restart (`deploy-factory-dashboard`) drops every stream, and they stay down until reconnect. Events in the gap are lost unless the stream sends the current stamp on connect. | Nothing to reconnect. The next tick after a restart just works. A failed tick is retried on the next one. | The next `load` re-arms. Errors need their own retry trigger. | As A. |
| **Hidden tab** | The stream stays open: neither the extension nor `EventSource` pauses. Pausing needs custom JS on `visibilitychange` to close and reopen. The Owner's pinned tab keeps a thread held all day. | Paused by the existing `[visible]` filter. On return, the first tick lands within one interval (throttled timers align to 1 s). An extra `visibilitychange from:document` trigger could refetch at once. | Must be gated the same way as B, or it keeps re-arming. | As A. |
| **Disconnect detection** | Only when a write fails, so a heartbeat (`:` comment, ≤ 15 s) is needed to free a thread after a tab closes. | None needed. | When the request times out or a write fails. | `CancelledError` in the generator. |

### "Anything else that fits"

- **A separate tiny SSE process** (stdlib or asyncio, its own port or a path proxied) keeps gunicorn untouched. It means a second listener and unit, and it holds the same "how does it know" question.
- **Notify from collect instead of watching**: collect (or the unit's `ExecStartPost=`) could touch a stamp file or POST to a localhost endpoint. With **2 gunicorn workers**, an in-memory notification in one worker doesn't reach a stream held by the other. Every waiting connection has to watch a shared thing (a DB row, `data_version` or a file), whichever process it lives in.

## How each one learns that collect has finished

Whatever the transport, something compares "what the tab last saw" with "what is in SQLite now". These are the candidate signals:

1. **Newest `Collection` row (id or `started_at + duration_s`)**: already read on every request (`_context`). It is committed in collect's **first** transaction, so it moves before host state, Deploys and Reports are written. Using it as "done" would need the row written last, or a separate "finished" stamp after `collect_local`.
2. **A dedicated stamp row or file written as collect's last step**: one indexed read or a `stat()` per check. It is exact, and its value can be the cache key the stamp endpoint compares, e.g. `?since=<stamp>` → 204 or 200.
3. **`PRAGMA data_version` on a long-lived connection**: it fires on **every** commit by another connection. That is 2–4 per collect today, plus any write a request makes (requests write rarely). It needs a held raw connection, which fits a single watcher (a stream loop or a thread), not the per-request polling of option B.
4. **WAL file mtime or size**: not reliable. The WAL is rewound after a checkpoint, and SQLite's docs promise nothing about mtimes.

The targeted collection a Ping starts (the doorbell in #71) will also be a `collect` run and needs the same "last step" stamp. With a 60 s safety-net timer and Pings, two collects can be queued back to back. A oneshot unit doesn't run twice at once, but they still produce two stamps close together.

## Facts that matter for the decision

- The gthread server has **8 request threads in total**. Any held-connection design on it (SSE or long-poll) spends one per open tab, including hidden pinned tabs and half-closed connections, until a heartbeat write fails. Nothing in htmx's SSE extension or in `EventSource` pauses a hidden tab.
- Django's own docs say long-lived streaming wants ASGI, and gunicorn's docs say long-polling and streaming want gevent or ASGI. The locked gunicorn 27.0.1 has a stable native `-k asgi` worker, but serving plain Django through it is not documented and would change how every page is served.
- A 1–2 s poll of a stamp needs no new JS and keeps the existing `[visible]` pause. It spends at most 2 s of the 5 s budget, and its cost is a few-ms request per *visible* tab per tick. With a 204 for "unchanged", htmx does nothing, and `/now/body` is fetched only on change.
- Collect commits in several transactions, and the existing `Collection` row lands in the first one. A "collect finished" signal that covers host state and Deploys needs a stamp written as collect's last step, whichever transport is chosen.
- Two gunicorn workers mean an in-process notification can't reach every waiting connection. A watcher must read shared state (a DB row, `data_version` on its own connection, or a file).
- SSE needs reconnect handling on deploys: browsers retry after a few seconds, the htmx extension backs off up to 64 s once the source is CLOSED, and the stream should send the current stamp on connect so nothing is missed. Polling has no reconnect state.
- Unmeasured here, and worth measuring before relying on any figure: the time of a stamp request on bosgame, and the run time of a targeted `collect`. The second is likely the larger share of the 5 s.
