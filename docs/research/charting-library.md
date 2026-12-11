# Charting library for the Django + htmx dashboard

Research for issue #7 (map: #5). Researched 2026-12-11.

## Question

Which charting approach fits the rebuilt dashboard (Django templates + htmx, hand-written CSS, no Node build step, ADR 0001) for its charts: Runs and Pull requests over time by kind, stacked bars, and distributions (Run duration, turns, cost)? Criteria: loads from a vendored file with no build; survives htmx swapping fragments in and out; light and dark themes from CSS variables; accessibility (text alternative, keyboard); size; licence; fit with the dataviz skill's palette and mark rules.

## Answer

**Server-rendered SVG from Django templates**, plus one small hand-written script (a few KB) for tooltips, crosshair and keyboard focus. No charting library.

Runner-up: **Observable Plot** (SVG, takes `var(--…)` colours as-is), if hand-written axes and ticks turn out to cost more than expected. Third: **Chart.js**. **uPlot** and **ECharts** are not recommended for this dashboard (reasons below).

Why: the volumes are tiny (about 25 Pull requests and 74 Runs per 30 days, from `http://bosgame:8600/data.json`), so the usual reasons to take a library (thousands of points, zoom, canvas speed) do not apply. Server SVG is the only option where every criterion is met natively: it is part of the htmx fragment, so a swap needs no init or teardown; marks use `fill: var(--series-1)` so light and dark come from the same CSS variables as the rest of the page; `<title>`, `role="img"`, `aria-label` and a `<table>` twin are plain markup; and the dataviz mark specs (2px surface gap, 4px rounded data-end square at the baseline, text in text tokens, texture via `<pattern>` at 45°/135°, `forced-colors`) are written directly rather than fought out of a library's defaults.

## Comparison

Sizes are the vendorable browser build of the latest npm release, measured on 2026-12-11 (`curl` from jsDelivr, `gzip -9`).

| | Server SVG (Django) | Observable Plot | Chart.js | uPlot | Apache ECharts |
|---|---|---|---|---|---|
| Version | — | 0.6.19 | 4.6.3 | 1.6.32 | 6.1.0 |
| Licence | ours | ISC | MIT | MIT | Apache-2.0 |
| Vendored file, no build | nothing to vendor | `plot.umd.min.js` + `d3.min.js` (UMD needs the `d3` global) | `chart.umd.min.js` | `uPlot.iife.min.js` + `uPlot.min.css` | `echarts.min.js` (or `echarts.simple.min.js`) |
| Size, gzip | 0 (+ a few KB of our JS) | 69 KB + 92 KB d3 = ~161 KB | 75 KB | 22 KB + 0.8 KB CSS | 368 KB full, 169 KB simple |
| Output | SVG in the HTML | SVG element built in the browser | canvas | canvas (+ DOM legend) | canvas by default, SVG renderer optional |
| htmx swap | nothing to do | rebuild on `htmx:load`; SVG is just DOM, no teardown | must `destroy()` on `htmx:beforeCleanupElement` and recreate on `htmx:load` | must `destroy()` / recreate the same way | must `dispose()` / `init()` the same way |
| Colours from CSS variables | native (`fill: var(--…)`) | native: `isColor` accepts `var()`, `light-dark()`, `oklch()`; axes use `currentColor` | no: canvas needs resolved strings; read `getComputedStyle` and rebuild on theme change | no: same as Chart.js | no: resolved strings or a registered theme; re-init on theme change |
| Text alternative | `role="img"`, `<title>`, `aria-label`, `<table>` twin; all markup | `ariaLabel` / `ariaDescription` on the root SVG, per-mark `aria-label` | `role="img"` + `aria-label` on the canvas, or fallback content inside it; nothing generated | none documented | `aria` option generates a description from title and data (off by default) |
| Keyboard | ours: `tabindex` on marks, focus shows the tooltip | none built in | none built in | none built in | none built in |
| Texture / CVD backup | SVG `<pattern>` at 45°/135° | `url(#pattern)` is accepted as a colour | `CanvasPattern` as a background | manual canvas fill | `aria.decal` built-in decal patterns |
| Stacked bars | ours | `barY` + stack transform | `stacked: true` | stack groups + bars path renderer; awkward | yes |
| Distributions | bin in Python, draw bars/dots | `binX`, box, dot marks built in | bin yourself | bin yourself; not its focus | `boxplot`, bin yourself for histograms |
| Dataviz mark rules | all by construction | most via mark options and CSS; 2px gap via `inset`; 4px data-end needs `rx` on bars (rounds all corners) | `borderRadius` + `borderSkipped: 'start'` gives rounded data-end, square baseline; gap via `borderWidth` in surface colour | line widths and colours yes; rounded bar ends no | many knobs, heavy defaults to undo |

## Notes per option

### Server-rendered SVG (recommended)

- A small Python module (scales, nice ticks, bar/line/area paths) and template partials per form: time series by kind, stacked bar, distribution (histogram or dot strip). At these volumes, binning and stacking in Python are trivial.
- Every chart ships its table twin and is a normal htmx fragment, so polling swaps it like any other HTML (htmx 2.0.11 fires `htmx:load` for new content and `htmx:beforeCleanupElement` before removal; neither needs handling here) [htmx events].
- Hover layer (dataviz `interaction.md`): one delegated script on the page reads `data-*` attributes on marks, shows one tooltip listing every series at an X, uses `textContent`, and responds to `focus` as well as `pointermove`. Hit targets larger than marks via transparent rects.
- Cost: we write and test axes and ticks ourselves. The Python alternative library, pygal 3.1.3, is LGPLv3+ [PyPI] and carries its own styling system, so it does not save much.

### Observable Plot (runner-up)

- Produces SVG, so CSS, `currentColor` and `var(--…)` all work: Plot's `isColor` explicitly accepts `var(...)`, `light-dark(...)`, `oklch(...)` [Plot src/options.js]. Marks and axes default to `currentColor` [Plot docs: plots].
- Accessibility: `ariaLabel` and `ariaDescription` on the root SVG and per mark; marks get automatic `aria-label`s such as "dot" or "y-axis tick" [Plot docs: accessibility]. No keyboard interaction.
- Needs d3 loaded as a global for the UMD build; ~161 KB gzip together. Rendering happens in the browser from JSON, so data must travel as JSON in the fragment rather than as markup.
- Server-side rendering is possible only in Node via the `document` option [Plot docs: plots], which ADR 0001's no-Node stack rules out.

### Chart.js

- MIT, one 75 KB file. Bars support `borderRadius` with `borderSkipped: 'start'` so the baseline stays square [Chart.js docs: bar], which matches the dataviz bar spec.
- Canvas: colours must be resolved strings, so a theme switch means reading CSS variables with `getComputedStyle` and updating every chart. Its default `Colors` plugin cycles a seven-colour palette [Chart.js docs: colors], which the dataviz skill forbids; colours must be set per dataset.
- Accessibility is left to the page: give the canvas `role="img"` and `aria-label`, or put fallback content inside it [Chart.js docs: accessibility]. No keyboard access to points.

### uPlot

- MIT, ~50 KB raw / 22 KB gzip, "fast chart for time series, lines, areas, ohlc & bars" [uPlot README]. Best at large time series, which we do not have.
- Accessibility and theming are not mentioned in the README; options are JS and drawing is canvas. Stacking exists through `stack.groups`, bars through a path renderer [uPlot README, docs/README.md], but stacked bars and distributions are not its focus and rounded bar data-ends are not supported.

### Apache ECharts

- Apache-2.0. Strongest built-in accessibility: `aria` generates a chart description from title and data, and `aria.decal` adds decal patterns as a secondary channel to colour [ECharts handbook: aria]. Has an SVG renderer (`echarts.init(dom, null, {renderer: 'svg'})`) [ECharts handbook: canvas vs SVG].
- But 368 KB gzip for the full build (169 KB simple), colours via JS themes rather than CSS variables, explicit `dispose`/`init` around every htmx swap, and heavy defaults to strip back to the dataviz marks. Too much machinery for ~100 data points a month.

### Not considered further

- **ApexCharts 8.10.0**: dual licence; the free community licence is limited to organisations under $2M revenue [ApexCharts LICENSE.md]. Fine for a personal factory today, but a non-standard licence for no gain over the above.
- **d3 alone**: 92 KB gzip and we would still write every chart; server SVG is the same work without the client dependency.

## Sources

- npm registry metadata for versions and licences: `https://registry.npmjs.org/<package>/latest` for `uplot`, `chart.js`, `echarts`, `@observablehq/plot`, `d3`, `apexcharts`.
- Built files measured: `https://cdn.jsdelivr.net/npm/uplot@1.6.32/dist/uPlot.iife.min.js`, `.../uPlot.min.css`, `https://cdn.jsdelivr.net/npm/chart.js@4.6.3/dist/chart.umd.min.js`, `https://cdn.jsdelivr.net/npm/echarts@6.1.0/dist/echarts.min.js`, `.../echarts.simple.min.js`, `https://cdn.jsdelivr.net/npm/@observablehq/plot@0.6.19/dist/plot.umd.min.js`, `https://cdn.jsdelivr.net/npm/d3@7.9.2/dist/d3.min.js`.
- [uPlot README](https://github.com/leeoniya/uPlot) and [uPlot docs/README.md](https://github.com/leeoniya/uPlot/blob/master/docs/README.md).
- [Chart.js docs: accessibility](https://www.chartjs.org/docs/latest/general/accessibility.html), [colors](https://github.com/chartjs/Chart.js/blob/master/docs/general/colors.md), [bar chart](https://github.com/chartjs/Chart.js/blob/master/docs/charts/bar.md).
- [ECharts handbook: aria](https://echarts.apache.org/handbook/en/best-practices/aria/), [canvas vs SVG](https://echarts.apache.org/handbook/en/best-practices/canvas-vs-svg/).
- [Plot docs: accessibility](https://github.com/observablehq/plot/blob/main/docs/features/accessibility.md), [plots](https://github.com/observablehq/plot/blob/main/docs/features/plots.md), [src/options.js `isColor`](https://github.com/observablehq/plot/blob/main/src/options.js).
- [htmx events](https://github.com/bigskysoftware/htmx/blob/master/www/content/events.md) (`htmx:load`, `htmx:beforeCleanupElement`); htmx 2.0.11 from the npm registry.
- [pygal on PyPI](https://pypi.org/project/pygal/) (3.1.3, LGPLv3+).
- [ApexCharts LICENSE.md](https://cdn.jsdelivr.net/npm/apexcharts@8.10.0/LICENSE.md).
- Dataviz skill references: `marks-and-anatomy.md`, `interaction.md`, `palette.md`.
- Live data volumes: `http://bosgame:8600/data.json`.
