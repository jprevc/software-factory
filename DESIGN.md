# Design

<!-- impeccable:design-schema 1 -->

The factory dashboard's design system, "Midnight enamel", as built in `dashboard/core/static/core/`. Tab issues keep this file current.

## Principles

- Dark first; the light theme mirrors it through `prefers-color-scheme`. No toggle.
- Dense over decorated: 1px rules, no cards, 36px gutters.
- Colour never carries meaning alone: every kind has an icon and a word.
- Motion only shows state. Nothing animates on page load.

## Colour tokens (`tokens.css`)

| Token | Dark | Light |
| --- | --- | --- |
| ground | `#0b1230` | `#f3f5fa` |
| panel | `#101a40` | `#ffffff` |
| rule | `#22305f` | `#d8deee` |
| ink | `#f4f6fb` | `#0b1230` |
| muted | `#a3aed2` | `#4f5b86` |
| track | `#34437e` | `#b9c3e3` |
| you | `#ffffff` | `#0b1230` |
| good | `#5fd47f` | `#13893a` |
| bad | `#ff5a5a` | `#c8102e` |

Kind badges (fill / text), each pair at least 4.5:1, checked by `tests/test_shell.py`:

| Kind | Icon | Dark | Light |
| --- | --- | --- | --- |
| Issue | open circle | `#3d7bff` / `#0b1230` | `#1e5bff` / `#fff` |
| PR | branch | `#22b14c` / `#0b1230` | `#117a34` / `#fff` |
| Incident | diamond with ! | `#e21d2d` / `#fff` | `#c8102e` / `#fff` |
| Report | page with bars | `#ffc20e` / `#1a1300` | `#ffc20e` / `#1a1300` |
| Retro | return arrow | `#8f9bd0` / `#0b1230` | `#5a66a0` / `#f3f5fa` |
| Host | server | `#34437e` / `#f4f6fb` | `#b9c3e3` / `#0b1230` |

Run-kind teal ramp (Triage, Implement, Steward, Audit & retro): dark `#b5ecf3 #5fcbdc #2a9bb4 #1d6f8a`, light `#5fc3d4 #2a9bb4 #177a92 #0d5468`.

## Type

Barlow (400, 600) for body at 15px; Barlow Condensed (600) for labels, tabs, headings and station names, uppercase with +0.07em tracking. Numbers use tabular figures. Both are self-hosted in `static/core/fonts/`.

## Components

- **Tab bar** (`base.html`): wordmark (a line with a ring), tabs Now (n), Activity, Metrics, Report; the active tab is underlined in ink (`aria-current="page"`). Now's count is a white (`--you`) pill, repeated as "(n)" in `<title>`. Right side: the data stamp.
- **Kind badge**: `{% kind_badge "issue" %}` from `core/templatetags/shell.py`; one template, `core/badge.html`.
- **Partial polling**: `{% poll url seconds %}` emits htmx attributes with `[document.visibilityState === 'visible']`, so hidden tabs stop polling. htmx is vendored at 2.0.4.
- **Running pulse**: class `pulse`, off under `prefers-reduced-motion`.
- **Activity: Journeys** (`activity_more.html`, `core/activity.py`): one `<details>` row per thread, a thread being an origin with its Agent PR (or one Host thread per day), under day headings from the thread's latest Event. The header reads kind badge, ref and title, the PR's badge and ref, comment count, Run cost, a state plate and the age of the latest Event. The **step chips** below run Filed → Triage → Implement → PR opened → Round n → Merged → Deployed (or Closed, Deploy failed); each is a pill holding an icon, the step name and its time, joined to the next by a `--track` hairline. Consecutive Rounds fold into "Rounds ×n". A done step gets a `--good` ✓ and a green-tinted border; a failed one a `--bad` ✕ and a red border; a step waiting on you is a filled `--you` chip with the person icon. Any other step gets a small square in its kind's colour (`.s-<kind>`); a Run step uses the neutral `--muted` (`.s-run`), never a kind colour, because `--bad` red means failure only. The event table under an open row keeps its dots. The strip scrolls sideways when long.
- **Filter bar** (`.fbar`): kind chips, window segment (24 h · 7 d default · 14 d · 30 d), repo chips, "Clear filters" and the count. The chips are plain links, so the filters live in the URL (`?kind=pr,issue&repo=o/web&window=14d`; the default window is left out). Paging appends 15 threads through htmx; polling re-fetches the shown rows every 60 s and keeps the open rows open.

## Now tab (`core/templates/core/now_body.html`)

The landing tab. Its body is one partial, `/now/body`, that htmx polls every 1 s with the change stamp it was drawn from (`{% stamp_poll "/now/body" stamp 1 %}`), paused while the browser tab is hidden. The server answers 204 (never a 304: htmx would swap the cached 200 again) while the stamp is unchanged, and the new body, carrying the new stamp, once `collect` has moved it.

- **Pipeline stage** (`core/pipeline.py`) is derived on read and never stored: triage, queued, implementing, PR open, CI, review, steward, merged, deployed. One row per origin together with its Agent PR. Incidents and Retros start at implementing; a Report is on the pipeline only while its audit Run is in flight; `later` takes an item off it; a repo with no autodeploy ends at merged. Time at a stage comes from the Event that started it (CI from `ci_started_at`, review from `ci_completed_at`).
- **Line map** (`core/linemap.py`, `core/templates/core/linemap.html`): a band across the top of the partial, server-rendered SVG (`.map`). Python lays out every position; the template only draws, and labels sit in fixed slots so a poll never shifts them.
  - Nine stations, triage to deployed, 120 units apart. A station holding items has a ring and a count; an empty one a tick. An item waiting on you turns its station into the `you` interchange ring. The track from merged to deployed is `good`.
  - **Trains**: a dot in its kind's colour on its station's side of the line (labels above at even stations, below at odd ones). Label `repo#n` (linked) then a muted time: the running job's age, otherwise time at the station. A waiting train's label is bold, ends in "· you", and its dot has a `you` outline. The full title and job are in the SVG `<title>`. Order: waiting first, then oldest.
  - **Running** trains have a `.halo` that expands and fades, off under `prefers-reduced-motion`.
  - **Overflow**: 3 trains per station, then a `+n more` chip (`tabindex="0"`). Hover or focus opens a list over the map: kind badge, ref, title, job.
  - **Arrivals**: Merged and Deployed show today's arrivals as small `good` dots below the line, 6 per row, 2 rows, then "+n". Footer: "n running · n arrived today". There is no "delayed" mark.
  - **Board branch**: a `bad` line from a Board terminus above the main line, joining just before Implementing. An Incident or Retro with no PR and no run yet sits on it, labelled `#n · time`: 2 labelled, then `+n more`.
- **Waiting on you**: departures table, columns Kind badge, Work item (ref + title, linked to GitHub), Station, Why, Waiting. Oldest first; its count is the shell's "(n)". The flags are `needs-info`, `needs-grilling`, `ready-for-human`, a merge conflict, and "Not started" (queued for over 30 min with no implement Run).
- **In flight**: the same columns plus Stage, **Job** (a pulsing `.dot` while a Run is in flight, e.g. "implement run · 4 min", "steward round 2 · 3 min", otherwise what the item waits on) and **In station**. Rows are in station order: the order of the apps in `apps.json`, then other repos by name; within a station, by stage.
- **Station plate** (`.plate`): the app's name in an outlined box. A Board item with no PR sits at the Board.
- **Line status** (right column, 400px): one `.line` per host unit and per autodeploy app, then Incidents and the last Report. A coloured bar (`good` green, `part` ink, `down` red) never stands alone: the state word is always beside it: Good service, Part suspended, Down, or "n open".
- **Staleness** (`.stale`): when the last successful collection is over 5 min old, a warning under Line status shows the last error from `Collection.error`.

## Charts (Metrics tab)

Server-rendered SVG, no charting library. Scales, ticks and bins are Python in `core/charts.py`; the templates in `core/templates/core/chart/` (`grid`, `columns`, `axis`, and `stacked` around them) only draw what it computed.

- **Ticks**: linear axes start at 0 and step 1, 2, 5 or 10 times a power of ten; log axes use 1, 2 and 5 times a power of ten. Days are bins up to 31 days; past that, weeks from Monday.
- **Stacked columns**: at most 24px wide, 4px rounded top, square baseline, a 2px gap of ground between segments. Gridlines and the baseline are 1px hairlines (`rule` and `track`).
- **Run kinds** use the teal ramp above (Audit and retro share the darkest step). **Agent PR outcomes**: Merged in `good`, Closed unmerged in `track`.
- **Lanes** under the axis: Stuck is a `bad` dot, Asked you is a `you` ring, Incidents (Deploys chart) are `bad` diamonds; a count is printed beside a mark where the column is at least 30px wide.
- **Every chart** has `role="img"` and an `aria-label` that says its headline, and a collapsed **Table** twin with the same numbers. Colour never carries meaning alone: legend, lane names and the Table name every series.
- **Tooltip**: every column has `tabindex="0"` and a `data-tip` JSON attribute (`{"t": title, "r": [[value, name, colour], …]}`). `chart-tip.js` (about 1 KB) builds the tooltip with `textContent`; focus shows what hover shows.
- **Filter row**: window (7 d, 30 d default, 90 d, All) and repo chips as links, so filters live in the URL; "Clear filters" appears when a repo is chosen; the range and "collected n min ago" sit on the right. The tab does not poll. Panels sit two per row on a wall.

## Report tab

Layout "Follow-through": the ledger leads, the number board sits under it, evidence below the fold. `core/report.py` derives everything on read from stored Reports, Runs and Work items; `config/report-metrics.json` supplies each metric's label, unit and better direction. The tab does not poll.

- **Week picker** (filter row): `← Earlier`, week chips (six around the shown week), `So far`, `Later →`; the URL carries `?week=YYYY-MM-DD` or `?week=now`. The default is the latest filed Report. `So far` is the factory's numbers since the last Report was filed, with no sessions and no audit.
- **Census**: one line of bold numbers with their words.
- **Ledger**: columns Week, Kind (Changed, For you, Nothing, Answer), what the audit did or asked (a PR badge, ref and state for a change), Number and By the next Report. The shown week's rows have a panel fill and a 3px ink bar at the left. Eight weeks show; "Show older weeks" is an htmx append (`/report/older`).
- **Verdict plates** (`.plate`, uppercase label text, so colour never carries the meaning): **Met** filled `good`; **Moved** ink outline; **Not moved** muted outline; **Worse** filled `bad`; **Judged in the next Report** dashed outline. A plate is followed by `from → to · target`.
- **Number board**: two columns, Factory and Your sessions; each row is the value, the signed change with the word *better* or *worse*, and a week-bar sparkline (one 8px bar per filed week in `track`, the shown week in `ink`, each with an SVG `<title>`). Bars are hidden with only one filed week and never include the partial week.
- **Evidence**: plain tables in the same type as the ledger.
- **Lead time, filed → deployed** is a scatter, one `run-implement` dot per Agent PR: x is when it was deployed (across the window), y is lead time on a log axis from 5 min to 30 d. Duration axes tick at natural steps (5 min, 15 min, 1 h, 4 h, 1 d, 3 d, 7 d, 30 d) rather than 1-2-5; durations read "12 min", "1 h 56", "28.2 d". A dashed `muted` median line is labelled at its right end. A dot is a `col` group, so it takes focus and shows a tooltip like a column. The Table twin has a row per dot: Agent PR, **Ends at** (`deployed`, or `merged` for a repo with no autodeploy), Lead time, Deployed.
- **Estimated cost**: stacked columns by Run kind on the teal ramp, on a `$` axis.
- **Rounds per Agent PR**: one `run-steward` column per count, 0 to 5+, each with its value printed on the cap, and a dashed `muted` vertical line between 2 and 3 labelled "steward stops after 2 (ADR 0011)".
- **Deploys and Incidents**: Deployed in `good`, Failed or skipped in `bad`, and an Incidents lane of `bad` diamonds under the axis. Incidents are filed on the Board, so the repo filter doesn't narrow them.
