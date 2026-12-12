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

## Charts (Metrics tab)

Server-rendered SVG, no charting library. Scales, ticks and bins are Python in `core/charts.py`; the templates in `core/templates/core/chart/` (`grid`, `columns`, `axis`, and `stacked` around them) only draw what it computed.

- **Ticks**: linear axes start at 0 and step 1, 2, 5 or 10 times a power of ten; log axes use 1, 2 and 5 times a power of ten. Days are bins up to 31 days; past that, weeks from Monday.
- **Stacked columns**: at most 24px wide, 4px rounded top, square baseline, a 2px gap of ground between segments. Gridlines and the baseline are 1px hairlines (`rule` and `track`).
- **Run kinds** use the teal ramp above (Audit and retro share the darkest step). **Agent PR outcomes**: Merged in `good`, Closed unmerged in `track`.
- **Lanes** under the axis: Stuck is a `bad` dot, Asked you is a `you` ring; a count is printed beside a mark where the column is at least 30px wide.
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
