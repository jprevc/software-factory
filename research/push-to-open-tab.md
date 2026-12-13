# How can bosgame push a change to an open Now tab within a second?

Research for [#73](https://github.com/jprevc/software-factory/issues/73), under the map [#71](https://github.com/jprevc/software-factory/issues/71) (GitHub event → Card moves on the open Now tab in ≤ 5 s). This note covers only the last leg: `collect` has committed to SQLite, and the open tab should show the change within about 1 s.

Researched 2026-12-13 against the repo at `c09eca4` and the primary sources linked inline.

## The stack as it is today

- **gunicorn**: `--worker-class gthread --workers 2 --threads 4 --bind 0.0.0.0:8600` (`host/systemd/factory-dashboard.service`, `dashboard/README.md`), so there are **8 request threads** in total. Locked version: **gunicorn 27.0.1**, Django **5.2.20**, WhiteNoise **6.12.0** (`dashboard/uv.lock`). No `--timeout`, `--graceful-timeout` or `--keep-alive` flags, so the defaults apply (30 s, 30 s, 2 s). The service is WSGI (`factory_dashboard.wsgi`); there is no ASGI entry point.
- **Now's refresh**: `now_body.html` has `{% poll "/now/body" 15 %}`. That renders `hx-get="/now/body" hx-trigger="every 15s [document.visibilityState === 'visible']" hx-swap="outerHTML"` (`core/templatetags/shell.py`). Each tick re-renders the whole body: `pipeline()`, `linemap.build()`, `line_status()` and the Collection lookup (`core/views.py` `_context`). Polling already pauses in a hidden tab. Activity polls every 60 s, and the base shell polls every 30 s (`tests/test_shell.py`).
- **htmx**: vendored as `core/static/core/htmx-2.0.4.min.js`, loaded with `defer` in `base.html`. No extensions are vendored.
- **collect**: `factory-dashboard-collect.service` is `Type=oneshot` and runs `uv run --no-sync python manage.py collect`. The `.timer` fires it `OnUnitActiveSec=60`. It is a separate process from gunicorn. It writes in several transactions:
  1. `run_collection` → `write()` makes one `transaction.atomic()` that upserts WorkItems, Events and Runs and then creates the **`Collection` row** (`core/collect.py`).
  2. `collect_local` then runs as further transactions (`import_deploys`, `store_host`, `upsert_report`; `core/local.py`).

  So today a `Collection` row exists **before** the host-side data (Deploys, unit state) is written.
- **SQLite**: `init_command: PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`, `transaction_mode: IMMEDIATE`, `timeout: 20`. `CONN_MAX_AGE` is not set, so it defaults to `0`: Django opens a new connection per request and closes it at the end ([Django settings: CONN_MAX_AGE](https://docs.djangoproject.com/en/5.2/ref/settings/#conn-max-age)).
- **Exposure**: LAN/Tailscale only, with no auth (`settings.py` comment; `README.md`; ADR 0012). `CanonicalHostMiddleware` redirects any Host other than `bosgame:8600`. The browser therefore reaches :8600 over **plain HTTP/1.1**.
- **Middleware**: CanonicalHost, Security, **WhiteNoise**, Common. No GZip and no ConditionalGet.

## How each piece behaves (primary sources)

### gunicorn gthread under a long-lived response

- **A streaming response holds a thread for its whole life.** In `gunicorn/workers/gthread.py`, `handle_request` iterates the WSGI response inside the pool thread (`for item in respiter: resp.write(item)`). The file has no per-request timeout on a busy thread ([gthread.py](https://raw.githubusercontent.com/benoitc/gunicorn/master/gunicorn/workers/gthread.py)). Django says the same from its side: "Under WSGI … Streaming responses will tie a worker process for the entire duration of the response" ([Django: StreamingHttpResponse](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects)).
- **`--timeout` does not kill it.** The heartbeat (`self.notify()`) runs on the worker's main event-loop thread, not on request threads ([gthread.py](https://raw.githubusercontent.com/benoitc/gunicorn/master/gunicorn/workers/gthread.py)). gunicorn's design page says "Threads can extend request time beyond the worker timeout while still notifying the arbiter" ([design](https://gunicorn.org/design/)). The 27.0.0 changelog says "`timeout` watches each worker's heartbeat, which idle workers keep updating" ([news](https://gunicorn.org/news/)). `timeout` is "Workers silent for more than this many seconds are killed and restarted" ([settings](https://gunicorn.org/reference/settings/)).
- **A restart waits on it.** `graceful_timeout`: "After receiving a restart signal, workers have this much time to finish serving requests" (default 30 s) ([settings](https://gunicorn.org/reference/settings/)). `host/deploy-factory-dashboard` does `systemctl --user restart`, so an open SSE stream can add up to 30 s to every deploy unless the generator notices shutdown and returns.
- **When all threads are busy**, new connections queue in the executor or the kernel backlog. `max_keepalived = worker_connections - threads` ([gthread.py](https://raw.githubusercontent.com/benoitc/gunicorn/master/gunicorn/workers/gthread.py)).
- gunicorn ≥ 24 has a native **ASGI worker** (stable since 25.1.0), and 25.0.1 fixed "ASGI streaming responses (SSE) hanging" by adding chunked encoding ([news](https://gunicorn.org/news/)). That is the only gunicorn route to SSE that does not hold a thread per client. It would mean moving the dashboard to ASGI.
- HTTP/2 in gunicorn (26.2.0) is cleartext h2c on gthread. Browsers only speak HTTP/2 over TLS, so the tab stays on HTTP/1.1 (inference; the dashboard has no TLS).

### Django `StreamingHttpResponse`

- Under WSGI the iterator must be **sync**. A mismatched iterator is "fully-consumed, which defeats the purpose" ([Django docs](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects)).
- Under ASGI it "need not stop other requests from being served whilst waiting for I/O. This opens up the possibility of long-lived requests for … server-sent events" (same page).
- Django's own advice: Django under WSGI "is designed for short-lived requests" (same page).
- A sync SSE view has no way to be *woken*. Its generator must loop `sleep(x); check stamp; yield`. **Under WSGI, SSE is server-side polling plus a thread held per tab.** It moves the poll from the browser to the server; it does not remove it.

### WhiteNoise

`WhiteNoiseMiddleware.__call__` serves only paths that match a static file. Otherwise it `return self.get_response(request)` untouched, with no wrapping or buffering ([middleware.py](https://raw.githubusercontent.com/evansd/whitenoise/main/src/whitenoise/middleware.py)). **WhiteNoise does not affect streaming.** CommonMiddleware only sets `Content-Length` on non-streaming responses, and there is no GZip middleware to buffer.

### htmx SSE extension (htmx-ext-sse)

- The current release is **2.2.4** (2025-10-18). Its npm dependency is `htmx.org: ^2.0.2`, so it works with the vendored 2.0.4 ([npm registry](https://registry.npmjs.org/htmx-ext-sse)). Load it as a second vendored script after htmx and enable it with `hx-ext="sse"`, `sse-connect="<url>"`, and `sse-swap="<event>"` or `hx-trigger="sse:<event>"` on a child ([htmx SSE docs](https://htmx.org/extensions/sse/); [htmx docs: extensions](https://htmx.org/docs/#extensions)). Vendoring it needs no Node: it is one file, about 2.8 kB minified.
- **Reconnect**: on error with `readyState === CLOSED`, `retryCount = Math.max(Math.min(retryCount * 2, 128), 1)` and the delay is `retryCount * 500` ms. That is 0.5 s at first and at most 64 s; it resets on `onopen`. This comes on top of the browser's own EventSource retry ([sse.js](https://raw.githubusercontent.com/bigskysoftware/htmx-extensions/main/src/sse/sse.js)).
- It closes the EventSource when the element leaves the DOM or on `sse-close`. It has **no visibility handling** (same source), so a hidden tab keeps its stream and its server thread.
- It creates `new EventSource(url, { withCredentials: true })`, which you can override through `htmx.createEventSource`.

### EventSource (WHATWG HTML)

- The reconnection delay starts at an "implementation-defined value, probably in the region of a few seconds". A `retry:` field sets it ([HTML: server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html)).
- On reconnect the browser sends `Last-Event-ID` with the last `id:` it saw (same source). A server can use that to tell whether the tab missed a change.
- A non-200 status or a wrong Content-Type *fails* the connection, and it does not reconnect. A 204 tells it to stop (same source).
- Proxies drop idle connections, so send "a comment line … every 15 seconds or so" (same source). On bosgame there is no proxy, but the heartbeat is still how the server learns that a tab has closed: the write fails.
- **Connection limit**: over HTTP/1.1, browsers allow **6 connections per browser + host**, across all tabs. Chrome and Firefox have marked this "Won't fix" ([MDN EventSource](https://developer.mozilla.org/en-US/docs/Web/API/EventSource)). One SSE stream uses 1 of the 6 sockets to `bosgame:8600`. Several Now tabs, or a Now tab plus pages that open more streams, can starve normal htmx requests.

### Page Visibility

`visibilityState` is `hidden` when "The document is not visible at all on any screen", for example a background tab or a minimized window. `visibilitychange` fires when it changes. It may stay `visible` when the window is merely covered by other windows ([Page Visibility L2, now folded into HTML](https://www.w3.org/TR/page-visibility-2/)). htmx's own example is `hx-trigger="every 1s [!document.hidden]"` ([hx-trigger](https://htmx.org/attributes/hx-trigger/)), which is the filter the dashboard already uses.

### htmx polling and status codes

- `every <t>` with a filter after it ([hx-trigger](https://htmx.org/attributes/hx-trigger/)).
- **204 means no swap**: "204 - No Content by default does nothing, but is not an error". `[23]..` is swapped. **286** stops the poll ([htmx docs](https://htmx.org/docs/)).
- `HX-Trigger` response header: "allows you to trigger client-side events" (same page).
- **ETag/304 does not help an htmx poll.** When the *browser* revalidates and gets a 304, Fetch sets "response to storedResponse" ([Fetch: HTTP-network-or-cache fetch](https://fetch.spec.whatwg.org/#http-network-or-cache-fetch)). htmx therefore sees a 200 with the cached body and swaps it again. A cheap "unchanged" answer should be a **204**, not a 304.

### SQLite WAL: how another process learns of a commit

- A reader "remembers the location of the last valid commit record in the WAL", its end mark, at the start of each read transaction. A new read transaction sees every commit made before it ([SQLite WAL](https://www.sqlite.org/wal.html)). A fresh query from gunicorn therefore sees `collect`'s commit at once. WAL requires all processes to be on the same host (same page), and here they are.
- **`PRAGMA data_version`**: "two invocations … from the same connection will be different if changes were committed to the database by any other connection in the interim … including database connections in separate processes". It is "a local property of each database connection", so it is only comparable on **one held connection** ([SQLite pragma](https://www.sqlite.org/pragma.html#pragma_data_version)). With `CONN_MAX_AGE=0` a request cannot use it; only a dedicated long-lived watcher connection can. It also fires on *any* commit by any connection, including each of collect's several transactions and gunicorn's own writes, such as `/api/report`.
- **`-wal` file size/mtime**: a checkpoint "does not normally truncate the WAL file … it merely causes SQLite to start overwriting the WAL file from the beginning" ([SQLite WAL](https://www.sqlite.org/wal.html)). Size is no signal. mtime is not documented as a signal. Watching it would also need inotify, which is not in the stdlib.
- **Stamp row**: a row that `collect` writes *last* is exact. It is "collect finished", not "some commit happened", and any request can read it with one query.
- **Measured on this machine** (`scratchpad` micro-benchmark, a 2,000-row table, Python sqlite3):
  - opening a connection, running both PRAGMAs, reading `max(id)` and closing takes **0.06 ms**;
  - `PRAGMA data_version` on a held connection takes **3 µs**, and it did change after another connection's commit.

  The database is not the cost of a 1 s poll. The Django request path is.

## How collect could tell the server

| Mechanism | Who acts | Precision | Fits today? |
|---|---|---|---|
| **Stamp row** written at the end of `collect` (e.g. the newest `Collection.id`, or a `finished_at` written after `collect_local`) | collect writes, the server reads per request | exact "collect finished" | Yes, nearly: `Collection` already exists, but it is written before `collect_local`. Write it last, or add a final stamp. |
| `PRAGMA data_version` on a watcher thread's held connection | the server watches | any commit by anyone, several per collect | Needs a background thread in gunicorn, one per worker. |
| Touch a file (e.g. `~/.local/state/factory-dashboard/changed`) and `stat()` it | collect touches, the server stats | exact | Works, but it is a second source of truth beside the DB. |
| Unix socket / UDP "NOTIFY" from collect to gunicorn | collect pushes | exact, instant | Must reach both workers, and needs a listener thread in each. Only useful together with SSE. |
| inotify on the `-wal` file | the server watches | noisy (checkpoints, own writes) | Not stdlib, not documented as a signal. |

With 2 workers, any in-process push (a socket listener or a `threading.Event`) has to exist in **both** worker processes, because the SSE stream can land on either. A stamp in the shared DB has no such problem.

## The options

### A. 1 s poll of a cheap "changed since" stamp (htmx only, no new code on the client)

Now's body carries its stamp, for example `data-v="{{ stamp }}"`. A small poller does `hx-get="/now/body?v=<stamp>" hx-trigger="every 1s [document.visibilityState === 'visible']"`, or the existing `poll` tag at 1 s with the stamp in the URL or `hx-vals`. The view reads the stamp first, a single indexed query. If it equals `v`, the view returns **204** and htmx does nothing. Otherwise it renders the body as today and htmx swaps it. Variant: a tiny `/now/stamp` endpoint that returns 204, or 200 with `HX-Trigger: now-changed`, and the body listens with `hx-trigger="now-changed from:body"`.

- **How it learns collect finished**: it reads the stamp row on each tick, a fresh read transaction that sees the latest commit ([WAL](https://www.sqlite.org/wal.html)).
- **Latency**: the change shows on the next tick, 0–1 s (mean 0.5 s), plus one body render.
- **Threads**: none held. One short request per second takes one of 8 threads for a few ms.
- **Visibility**: it pauses when hidden, as the current poll does. When the tab becomes visible, the first tick is ≤ 1 s away.
- **Reconnects**: none to handle. A failed tick is just skipped, and a deploy restart costs nothing.
- **Cost**: 3,600 requests/h while visible, each a full Django request cycle, but no `pipeline()` unless something changed. It also takes one of the browser's 6 sockets about every second (keep-alive is 2 s by default, so the socket is usually reused).

### B. htmx SSE extension + sync `StreamingHttpResponse` under gthread

`hx-ext="sse" sse-connect="/now/stream"`, with `hx-trigger="sse:changed"` on the body (or `sse-swap` with the HTML in the event). The view returns `StreamingHttpResponse(gen(), content_type="text/event-stream")`. Each loop of `gen()` sleeps about 0.5–1 s, reads the stamp, yields `event: changed` when it moves, and yields a `:` comment about every 15 s.

- **How it learns collect finished**: the same stamp read, just inside a server-side loop. Alternatively it waits on a per-worker `threading.Event` set by a watcher thread using `data_version`, or by a socket listener.
- **Latency**: about the same as A, the generator's sleep plus one `hx-get`. If the event carries the HTML, one round-trip is saved.
- **Threads**: **one of 8 per open stream, for as long as the tab is open**, hidden or not. gunicorn `--timeout` does not reap it, because the heartbeat runs on the main thread. A closed tab frees its thread only when the next write fails, so within one heartbeat interval.
- **Visibility**: the extension ignores it. To pause, you need your own JS that removes or re-adds the `sse-connect` element on `visibilitychange`.
- **Reconnects**: after a deploy or network blip, the browser retries after its own delay, and the extension adds 0.5 s→64 s backoff. A change committed while the stream was down is missed unless `Last-Event-ID` (or a stamp sent on connect) makes the server send a catch-up event.
- **Deploys**: `systemctl restart` waits up to `graceful_timeout` (30 s) for open streams.
- **Browser**: it permanently uses 1 of the 6 HTTP/1.1 sockets to `bosgame:8600`.
- **Client**: vendor `htmx-ext-sse@2.2.4` (one file), which needs htmx ^2.0.2.

### C. SSE under gunicorn's ASGI worker (async view)

Switch to `factory_dashboard.asgi` and `--worker-class asgi`, which is stable since gunicorn 25.1.0, with an async generator for the stream ([gunicorn news](https://gunicorn.org/news/); [Django docs](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects)). This removes the thread-per-tab cost. But every sync view and ORM call then runs through Django's sync-to-async adapter, and the whole dashboard moves to a server model it doesn't use today. It still learns of a change by polling the stamp or `data_version` inside the coroutine. The visibility, reconnect, deploy and 6-socket points from B still apply. The cost is out of proportion for one user and one tab.

### D. Long-polling (hold a request until the stamp moves or about 25 s pass)

`/now/wait?v=<stamp>` blocks in a sleep-and-check loop. It returns the new body, or 204 on timeout, and the client re-issues the request. Latency is the same as B. It holds a thread only while waiting, and it pauses cleanly when hidden, because the client simply doesn't re-issue. But htmx has no built-in "re-issue after response" trigger: you need `hx-trigger="load"` on a self-replacing element plus handling for the 204, i.e. custom glue. Deploys still wait on held requests. It has most of B's cost and little of A's simplicity.

### E. Keep the 15 s full-body poll and just shorten it to 1 s

Each tick re-runs `pipeline()`, the linemap and `line_status()`, and swaps the whole body (`outerHTML`) every second even when nothing changed. That loses hover and focus state and is much heavier than A. A already does this, but only when the stamp has moved.

## Comparison

| | A. 1 s stamp poll (204) | B. SSE ext + sync stream (gthread) | C. SSE on ASGI worker | D. Long-poll | E. 1 s full-body poll |
|---|---|---|---|---|---|
| Browser leg latency | 0–1 s (+ render) | ≈ server loop interval (+ render) | ≈ loop interval | ≈ loop interval | 0–1 s, always re-renders |
| gunicorn threads held per open tab | 0 (ms per tick) | **1 of 8, permanently** | 0 (coroutine) | 1 while waiting | 0 (but heavy ticks) |
| Paused when hidden | yes, the existing filter | no, needs custom JS | no, needs custom JS | yes, naturally | yes |
| Reconnect / missed change | none: the next tick sees the stamp | browser retry + ext backoff 0.5–64 s; needs `Last-Event-ID` or catch-up | same as B | re-issue logic | none |
| Effect on deploy restart | none | waits up to `graceful_timeout` 30 s | same as B | same as B | none |
| Uses one of the 6 HTTP/1.1 sockets | briefly per tick | permanently | permanently | permanently | briefly |
| New client code | none (htmx core) | vendor htmx-ext-sse 2.2.4 | same as B | custom glue | none |
| Server change | stamp + 204 branch | streaming view + generator + heartbeat | WSGI→ASGI migration | blocking view | none |
| How it learns collect finished | stamp read per tick | stamp/`data_version` polled in the generator | same, in a coroutine | stamp polled while held | none (always re-renders) |

## Recommendation

**Option A: a 1 s, visibility-filtered htmx poll that sends the tab's stamp and gets a 204 until the stamp moves. `collect` writes that stamp as its last act.**

On this stack, SSE does not make the server push. A sync WSGI generator still has to poll the database to learn that `collect` finished, because that is a separate process with no wake-up channel. SSE moves that poll into a gunicorn thread, holds 1 of 8 threads and 1 of 6 browser sockets permanently, ignores `visibilityState`, needs reconnect and catch-up logic, and slows every deploy by up to 30 s. The 1 s poll gives the same 0–1 s browser leg using only what is already deployed: htmx core, gthread and the `poll` tag. The ~1 s budget inside the ≤ 5 s target is then met by construction, with nothing to reconnect.

What A needs, for the issues that follow:

1. **A stamp written last.** Today the `Collection` row is created inside `write()`, *before* `collect_local` writes Deploys and host state. Either move the stamp to the end of `Command.handle` or add a "finished" stamp there. A future targeted Ping collection must bump the same stamp.
2. **Now's body renders the stamp**, and the poll sends it back (query string or `hx-vals`). The view returns **204** when it is unchanged; use 204, never ETag/304, which htmx would see as a 200 and swap.
3. **The interval is 1 s**, with the existing `[document.visibilityState === 'visible']` filter. This replaces Now's 15 s poll, and the full render then happens only when the stamp moved. The 60 s timer stays as the safety net (#71's doorbell principle).

Revisit SSE only if the dashboard moves to ASGI for other reasons, or if a sub-second browser leg becomes a requirement. Even then, the change detection stays a stamp/`data_version` poll on the server.

## Facts a later decision depends on

- **Threads**: 2 gthread workers × 4 threads = **8**. A WSGI streaming response holds one for its whole life ([gthread.py](https://raw.githubusercontent.com/benoitc/gunicorn/master/gunicorn/workers/gthread.py); [Django](https://docs.djangoproject.com/en/5.2/ref/request-response/#streaminghttpresponse-objects)).
- **Timeouts**: `--timeout` 30 s (default) watches the worker's main-thread heartbeat and does **not** end a long request. `graceful_timeout` 30 s bounds how long a restart waits for one. `keepalive` is 2 s ([settings](https://gunicorn.org/reference/settings/); [design](https://gunicorn.org/design/)).
- **Versions**: gunicorn 27.0.1 (has a stable ASGI worker), Django 5.2.20, WhiteNoise 6.12.0 (passes non-static responses through untouched), htmx 2.0.4 (htmx-ext-sse 2.2.4 needs ^2.0.2).
- **Browser**: HTTP/1.1 to `bosgame:8600` (no TLS, so no HTTP/2), with **6 sockets per browser + host** ([MDN](https://developer.mozilla.org/en-US/docs/Web/API/EventSource)). The SSE extension backs off 0.5 s × 2ⁿ up to 64 s and ignores visibility ([sse.js](https://raw.githubusercontent.com/bigskysoftware/htmx-extensions/main/src/sse/sse.js)).
- **Change detection**: `collect` is a separate oneshot process. WAL readers see every commit made before their read starts ([WAL](https://www.sqlite.org/wal.html)). `data_version` is per connection and fires on any commit ([pragma](https://www.sqlite.org/pragma.html#pragma_data_version)), and `CONN_MAX_AGE=0` means requests can't use it. `-wal` size is not a signal. A **stamp written at the end of collect** is the one exact signal, and it costs about 0.06 ms to read with a fresh connection (measured).
- **collect's write order**: `write()` (WorkItems, Events, Runs, `Collection`) commits first, then `collect_local` (Deploys, host Events, Report) commits separately (`core/collect.py`, `core/local.py`). A stamp taken from `Collection` alone fires before the host data lands.
- **htmx**: 204 means no swap. A browser-revalidated 304 reaches htmx as the stored 200 ([htmx docs](https://htmx.org/docs/); [Fetch](https://fetch.spec.whatwg.org/#http-network-or-cache-fetch)).
