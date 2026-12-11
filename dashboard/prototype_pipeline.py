#!/usr/bin/env python3
"""PROTOTYPE, throw away: how in-flight Work items look and behave on the Now tab's pipeline.

Answers "Pipeline view of in-flight work" (jprevc/software-factory#11). Not production code.
Builds on prototype_now.py (layout B, "Midnight enamel", chosen in #10) and reuses its shell, badges and Line status.

Three variants, switchable with ?variant= or the ← → keys:
  A  Trains on the line: labelled trains on the map, overflow behind a "+n" chip, Incidents on a Board branch line.
  B  Platform columns:   one column of cards under each station; the columns replace the In flight table.
  C  Dots and departures: the map shows dots only; the In flight table carries the card, hover links the two.

Run:  python3 dashboard/prototype_pipeline.py    then open http://localhost:8602/?variant=A
      ?sim=0   real data only (the live pipeline is usually near empty, so the default adds simulated items)
      ?theme=dark|light
Data: http://bosgame:8600/data.json (or --data FILE). Simulated items are labelled.

Rules the prototype proposes, for the Owner to react to:
  Delayed: an item past its stage's limit (below), not counting stages where it waits on you.
  Card:    kind, repo#n, title (on hover in A), the running job and how long it has run, else time in the stage.
"""

import datetime as dt
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import prototype_now as P  # noqa: E402

E = P.E
STAGES = P.STAGES
KEYS = [k for k, _ in STAGES]
LIMIT_MIN = {"triage": 30, "queued": 240, "implementing": 60, "pr": 15, "ci": 30, "steward": 45}


def mins(s):
    return int((P.now() - P.t(s)).total_seconds() // 60)


def dur(m):
    if m < 60:
        return f"{m} min"
    if m < 48 * 60:
        return f"{m // 60} h {m % 60:02d}"
    return f"{m // 1440} d"


# ---------------------------------------------------------------- items

def items_of(d, sim):
    out = []
    for x in P.items_of(d, False):
        x = dict(x, run=None, run_since=None)
        if x["running"]:
            x["run"] = {"triage": "triage run", "implementing": "implement run", "ci": "CI", "steward": "steward"}.get(x["stage"])
            x["run_since"] = x["since"]
        out.append(x)
    if sim:
        a = lambda m: (P.now() - dt.timedelta(minutes=m)).isoformat()  # noqa: E731
        R = "jprevc/pursegraph"
        LW = "jprevc/listing-watch"
        SP = "jprevc/listing-watch-spiders"
        B = "jprevc/factory-board"

        def it(kind, repo, n, title, stage, since, run=None, run_for=None, you=False, why="", rounds=0):
            return dict(kind=kind, repo=repo, number=n, url="#", title=title, stage=stage, since=a(since), you=you, why=why,
                        running=bool(run), run=run, run_since=a(run_for) if run else None, rounds=rounds, sim=True)
        out += [
            it("issue", R, 272, "Imports: remember the last column mapping per bank", "triage", 8, "triage run", 1, why="Triaging"),
            it("issue", LW, 44, "Queries: let me pause a query without deleting it", "triage", 26, you=True, why="Grill it with you"),
            it("incident", B, 9, "pursegraph-web-1 restarted 3 times", "queued", 3, why="Waiting for a run"),
            it("incident", B, 8, "Spider feed: 40 % of fetches time out", "queued", 52, why="Waiting for a run"),
            it("issue", LW, 41, "Show the last spider run per query", "queued", 12, why="Queued"),
            it("issue", R, 266, "Reports: monthly CSV export", "queued", 310, why="Queued"),
            it("issue", R, 270, "Budgets: carry unspent amounts into next month", "implementing", 6, "implement run", 4),
            it("issue", SP, 38, "Parse the new listing date format", "implementing", 23, "implement run", 22),
            it("issue", R, 271, "Accounts: archive closed accounts", "implementing", 10, "implement run", 9),
            it("incident", B, 7, "listing-watch-web-1 unhealthy after deploy", "implementing", 7, "implement run", 6),
            it("issue", LW, 40, "Notify once per listing, not per query", "implementing", 74, "implement run", 71),
            it("pr", R, 273, "Transactions: keyboard shortcuts for bulk edit", "pr", 2, why="PR open"),
            it("pr", SP, 40, "Retry the feed fetch on 503", "ci", 7, "CI", 6),
            it("pr", R, 265, "Categories: merge two categories", "ci", 48, why="CI pending"),
            it("pr", R, 268, "Accounts: sort by last activity", "review", 70, you=True, why="Ready for your review", rounds=1),
            it("pr", LW, 42, "Queries: show the match count", "review", 20, you=True, why="Ready for your review"),
            it("pr", R, 267, "Budgets: warn at 80 %", "steward", 14, "steward", 3, why="CI red, steward on it", rounds=2),
            it("pr", SP, 37, "Drop the old proxy list", "merged", 9, why=f"merged {P.hm(a(9))}"),
        ]
    for x in out:
        lim = LIMIT_MIN.get(x["stage"])
        x["delayed"] = bool(lim and not x["you"] and mins(x["since"]) > lim)
        x["key"] = f'{P.short(x["repo"])}-{x["number"]}'
    return out


def job(x):
    """The running job and how long it has run, else what the item waits on."""
    if x["run"]:
        r = f'round {x["rounds"]}' if x["run"] == "steward" and x.get("rounds") else ""
        return f'{x["run"]}{" " + r if r else ""} · {dur(mins(x["run_since"]))}'
    return x["why"]


def age(x):
    return dur(mins(x["since"]))


def flagged(x):
    return '<span class="dl">Delayed</span>' if x["delayed"] else ""


def live(x):
    return '<span class="live" aria-label="running"></span>' if x["running"] else ""


def ref(x):
    return P.ref(x) + P.simtag(x)


# ---------------------------------------------------------------- shared Now-tab pieces

def wait_table(items):
    you = sorted((x for x in items if x["you"]), key=lambda x: x["since"])
    if not you:
        return '<p class="empty">Nothing is waiting on you. The factory has what it needs.</p>'
    rows = "".join(f'<tr data-k="{x["key"]}"><td>{P.badge(x["kind"])}</td><td>{ref(x)}<span class="ti">{E(x["title"])}</span></td>'
                   f'<td><span class="plat">{dict(STAGES)[x["stage"]]}</span></td><td class="why">{E(x["why"])}</td>'
                   f'<td class="r num">{age(x)}</td></tr>' for x in you)
    return (f'<table class="dep"><thead><tr><th>Kind</th><th>Work item</th><th>Station</th><th>Why</th>'
            f'<th class="r">Waiting</th></tr></thead><tbody>{rows}</tbody></table>')


def flight_table(items, head=False):
    xs = sorted((x for x in items if not x["you"] and x["stage"] not in ("merged", "deployed")),
                key=lambda x: (KEYS.index(x["stage"]), x["since"]))
    if not xs:
        return '<p class="empty">Nothing moving. No runs, no queued tickets, no PRs in CI.</p>'
    rows = "".join(f'<tr data-k="{x["key"]}" class="{"dly" if x["delayed"] else ""}"><td>{P.badge(x["kind"])}</td>'
                   f'<td>{ref(x)}<span class="ti">{E(x["title"])}</span></td>'
                   f'<td><span class="plat">{dict(STAGES)[x["stage"]]}</span></td><td class="why">{live(x)}{E(job(x))}</td>'
                   f'<td class="r num">{flagged(x)}{age(x)}</td></tr>' for x in xs)
    th = ('<thead><tr><th>Kind</th><th>Work item</th><th>Station</th><th>Job</th><th class="r">In station</th></tr></thead>'
          if head else "")
    return f'<table class="dep">{th}<tbody>{rows}</tbody></table>'


def side(d, health):
    return f'<aside><h2>Line status</h2><ul class="lst">{P.status_rows(health)}{P.report_row(d)}</ul></aside>'


def arrived(items):
    return [x for x in items if x["stage"] in ("merged", "deployed")]


# ---------------------------------------------------------------- A: trains on the line

def variant_a(d, items, health):
    W, H, ly, by = 1360, 360, 196, 44
    n = len(STAGES)
    x0, x1 = 40, W - 40
    xs = [x0 + (x1 - x0) * i / (n - 1) for i in range(n)]
    imp = xs[KEYS.index("implementing")]
    svg = [f'<svg class="map" viewBox="0 0 {W} {H}" role="img" aria-label="Pipeline">']
    html_ = []  # HTML overlays (overflow popovers), positioned in % of the map

    def pct(x, y):
        return f"left:{x / W * 100:.2f}%;top:{y / H * 100:.2f}%"

    # Board branch line: Incidents wait on it, then join the main line at Implementing
    svg.append(f'<path class="trk brd" d="M{x0} {by} H{imp - 64} q 40 0 40 40 V{ly - 30} q0 30 24 30"/>')
    svg.append(f'<rect class="term" x="{x0 - 6}" y="{by - 12}" width="12" height="24" rx="3"/>')
    svg.append(f'<text class="sn hot" x="{x0 + 14}" y="{by - 18}">Board</text>')
    svg.append(f'<line class="trk" x1="{x0}" y1="{ly}" x2="{x1}" y2="{ly}"/>')
    svg.append(f'<line class="trk done" x1="{xs[7]}" y1="{ly}" x2="{x1}" y2="{ly}"/>')

    def train(z, cx, cy, lx, ta, r=7):
        cls = f'tr k-{z["kind"]}{" y" if z["you"] else ""}{" late" if z["delayed"] else ""}'
        tip = E(f'{z["title"]} — {job(z)}')
        if z["running"]:
            svg.append(f'<circle class="halo" cx="{cx}" cy="{cy}" r="{r}"/>')
        svg.append(f'<g class="hit" data-k="{z["key"]}"><title>{tip}</title><circle class="{cls}" cx="{cx}" cy="{cy}" r="{r}"/>')
        t = z["run_since"] if z["running"] else z["since"]
        tail = f' · {dur(mins(t))}' + (" · you" if z["you"] else "")
        late = '<tspan class="lt"> · delayed</tspan>' if z["delayed"] else ""
        ty = cy - 14 if cy == by else cy + 4
        name = f'#{z["number"]}' if cy == by else f'{E(P.short(z["repo"]))}#{z["number"]}'  # the Board lane names the repo
        svg.append(f'<text class="tl{" y" if z["you"] else ""}" x="{lx}" y="{ty}" text-anchor="{ta}">'
                   f'<a href="{E(z["url"])}">{name}</a><tspan class="tm">{tail}</tspan>{late}</text></g>')

    def overflow(rest, x, y):
        lis = "".join(f'<li>{P.badge(z["kind"], False)} {ref(z)}<span class="ti">{E(z["title"])}</span>'
                      f'<span class="why">{live(z)}{E(job(z))} {flagged(z)}</span></li>' for z in rest)
        html_.append(f'<div class="ov" style="{pct(x, y)}"><button type="button">+{len(rest)} more</button><ul class="pop">{lis}</ul></div>')

    for i, (key, label) in enumerate(STAGES):
        here = sorted((z for z in items if z["stage"] == key and not (z["kind"] == "incident" and key in ("triage", "queued"))),
                      key=lambda z: (not z["you"], not z["delayed"], z["since"]))
        x = xs[i]
        anchor = "start" if i == 0 else "end" if i == n - 1 else "middle"
        if any(z["you"] for z in here):
            svg.append(f'<circle class="xfer" cx="{x}" cy="{ly}" r="11"/>')
        elif here:
            svg.append(f'<circle class="stop" cx="{x}" cy="{ly}" r="8"/>')
        else:
            svg.append(f'<line class="tick" x1="{x}" y1="{ly - 12}" x2="{x}" y2="{ly + 12}"/>')
        svg.append(f'<text class="sn{" hot" if here else ""}" x="{x}" y="{ly + 36}" text-anchor="{anchor}">{label}'
                   f'{f" · {len(here)}" if here else ""}</text>')
        if key in ("merged", "deployed"):
            for j, z in enumerate(here[:12]):
                cx = x - (j % 6) * 13 if anchor == "end" else x + (j % 6) * 13
                svg.append(f'<circle class="tr k-{z["kind"]}" cx="{cx}" cy="{ly + 62 + (j // 6) * 13}" r="5"><title>{E(z["title"])}</title></circle>')
            if len(here) > 12:
                svg.append(f'<text class="tl" x="{x}" y="{ly + 62 + 2 * 13 + 10}" text-anchor="{"end" if anchor == "end" else "start"}">+{len(here) - 12}</text>')
            continue
        below = i % 2 == 1
        lx, ta = (x + 14, "start") if anchor != "end" else (x - 14, "end")
        for j, z in enumerate(here[:3]):
            y = ly + 68 + j * 26 if below else ly - 30 - j * 28
            train(z, x, y, lx, ta)
        if len(here) > 3:
            y = ly + 68 + 3 * 26 if below else ly - 30 - 3 * 28
            overflow(here[3:], x - 8, y - 10)
    inc = sorted((z for z in items if z["kind"] == "incident" and z["stage"] in ("triage", "queued")), key=lambda z: z["since"])
    for j, z in enumerate(inc[:2]):
        cx = x0 + 100 + j * 110
        train(z, cx, by, cx - 8, "start", r=7)
    if len(inc) > 2:
        overflow(inc[2:], x0 + 300, by + 22)
    moving = sum(1 for z in items if z["running"])
    late = sum(1 for z in items if z["delayed"])
    svg.append(f'<text class="sn" x="{x0}" y="{H - 8}">{moving} running · {late} delayed · {len(arrived(items))} arrived today</text>')
    svg.append("</svg>")
    return f"""<main class="vb"><div class="mapband"><div class="mapwrap">{"".join(svg)}{"".join(html_)}</div></div><div class="grid">
<div><h2>Waiting on you</h2>{wait_table(items)}<h2>In flight</h2>{flight_table(items, head=True)}</div>{side(d, health)}</div></main>"""


# ---------------------------------------------------------------- B: platform columns

def card(z):
    cls = "cd" + (" y" if z["you"] else "") + (" late" if z["delayed"] else "") + (" simd" if z.get("sim") else "")
    foot = f'<span class="why">{live(z)}{E(job(z))}</span><span class="num age">{age(z)}</span>'
    return (f'<li class="{cls}" data-k="{z["key"]}" title="{"simulated" if z.get("sim") else ""}"><div class="h">{P.badge(z["kind"], False)}'
            f'{P.ref(z)}{flagged(z)}</div>'
            f'<a class="ti" href="{E(z["url"])}">{E(z["title"])}</a><div class="f">{foot}</div></li>')


def variant_b(d, items, health):
    cols = []
    for key, label in STAGES:
        here = sorted((z for z in items if z["stage"] == key and not (z["kind"] == "incident" and key in ("triage", "queued"))),
                      key=lambda z: (not z["you"], not z["delayed"], z["since"]))
        dot = "xfer" if any(z["you"] for z in here) else "has" if here else ""
        head = f'<div class="ch {dot}"><span class="stn"></span>{label}<span class="num c">{len(here) or ""}</span></div>'
        if key in ("merged", "deployed"):
            body = "".join(f'<li class="mini">{P.badge(z["kind"], False)}{P.ref(z)}</li>' for z in here[:6])
            more = f'<li class="m">and {len(here) - 6} more today</li>' if len(here) > 6 else ""
            cols.append(f'<div class="col done">{head}<ul>{body}{more}</ul></div>')
            continue
        body = "".join(card(z) for z in here[:3])
        if len(here) > 3:
            body += f'<li><details><summary>+{len(here) - 3} more</summary><ul>{"".join(card(z) for z in here[3:])}</ul></details></li>'
        cols.append(f'<div class="col">{head}<ul>{body}</ul></div>')
    inc = sorted((z for z in items if z["kind"] == "incident" and z["stage"] in ("triage", "queued")), key=lambda z: z["since"])
    board = (f'<div class="board"><div class="bl"><span class="term"></span>Board<span class="m">Incidents join at Implementing</span></div>'
             f'<ul>{"".join(card(z) for z in inc) or "<li class=m>No Incidents waiting</li>"}</ul></div>')
    late = sum(1 for z in items if z["delayed"])
    foot = f'<p class="sn foot">{sum(1 for z in items if z["running"])} running · {late} delayed · {len(arrived(items))} arrived today</p>'
    return f"""<main class="vbcols"><div class="mapband"><div class="cols">{"".join(cols)}</div>{board}{foot}</div><div class="grid">
<div><h2>Waiting on you</h2>{wait_table(items)}</div>{side(d, health)}</div></main>"""


# ---------------------------------------------------------------- C: dots and departures

def variant_c(d, items, health):
    W, H, ly = 1360, 150, 96
    n = len(STAGES)
    x0, x1 = 40, W - 40
    xs = [x0 + (x1 - x0) * i / (n - 1) for i in range(n)]
    s = [f'<svg class="map" viewBox="0 0 {W} {H}" role="img" aria-label="Pipeline">',
         f'<line class="trk" x1="{x0}" y1="{ly}" x2="{x1}" y2="{ly}"/>',
         f'<line class="trk done" x1="{xs[7]}" y1="{ly}" x2="{x1}" y2="{ly}"/>']
    for i, (key, label) in enumerate(STAGES):
        here = sorted((z for z in items if z["stage"] == key), key=lambda z: (not z["you"], not z["delayed"], z["since"]))
        x = xs[i]
        anchor = "start" if i == 0 else "end" if i == n - 1 else "middle"
        if any(z["you"] for z in here):
            s.append(f'<circle class="xfer" cx="{x}" cy="{ly}" r="11"/>')
        elif here:
            s.append(f'<circle class="stop" cx="{x}" cy="{ly}" r="8"/>')
        else:
            s.append(f'<line class="tick" x1="{x}" y1="{ly - 12}" x2="{x}" y2="{ly + 12}"/>')
        s.append(f'<text class="sn{" hot" if here else ""}" x="{x}" y="{ly + 34}" text-anchor="{anchor}">{label}</text>')
        cap = 12 if key in ("merged", "deployed") else 5
        per_row = 6 if key in ("merged", "deployed") else 1
        for j, z in enumerate(here[:cap]):
            cx = x + ((j % per_row) - (per_row - 1) / 2) * 13 if per_row > 1 else x
            if anchor == "end" and per_row > 1:
                cx = x - (j % per_row) * 13
            cy = ly - 26 - (j // per_row) * 14 if per_row > 1 else ly - 26 - j * 15
            cls = f'tr k-{z["kind"]}{" y" if z["you"] else ""}{" late" if z["delayed"] else ""}'
            if z["running"]:
                s.append(f'<circle class="halo" cx="{cx}" cy="{cy}" r="5"/>')
            shape = (f'<path class="{cls}" d="M{cx} {cy - 7} L{cx + 7} {cy} L{cx} {cy + 7} L{cx - 7} {cy}z"/>' if z["kind"] == "incident"
                     else f'<circle class="{cls}" cx="{cx}" cy="{cy}" r="5.5"/>')
            s.append(f'<a href="{E(z["url"])}" class="hit" data-k="{z["key"]}"><title>{E(P.short(z["repo"]))}#{z["number"]} {E(z["title"])} — {E(job(z))}</title>{shape}</a>')
        if len(here) > cap:
            s.append(f'<text class="tl" x="{x + 10}" y="{ly - 26 - cap * 15 + 4}">+{len(here) - cap}</text>')
    late = sum(1 for z in items if z["delayed"])
    s.append("</svg>")
    return f"""<main class="vc2"><div class="mapband">{"".join(s)}</div><div class="grid">
<div><h2>Waiting on you</h2>{wait_table(items)}<h2>In flight <span class="m">{sum(1 for z in items if z["running"])} running · {late} delayed</span></h2>{flight_table(items, head=True)}</div>{side(d, health)}</div></main>"""


VARIANTS = {"A": ("Trains on the line", variant_a), "B": ("Platform columns", variant_b), "C": ("Dots and departures", variant_c)}

CSS = """
.mapwrap{position:relative}
.trk.brd{fill:none;stroke:var(--incident);opacity:.8}
.term{fill:var(--incident)}
.halo{fill:none;stroke:var(--good);stroke-width:2;animation:halo 1.8s ease-out infinite;transform-box:fill-box;transform-origin:center}
@keyframes halo{0%{opacity:.9;transform:scale(1)}100%{opacity:0;transform:scale(2.6)}}
.tr.late{stroke:var(--bad);stroke-width:2.5}
.tl .tm{fill:var(--muted)}.tl .lt{fill:var(--bad);font-weight:600}.tl.y .tm{fill:var(--ink)}
.tl a:hover{text-decoration:underline}
.hit{cursor:pointer}.hit.hl .tr,.hit:hover .tr{stroke:var(--ink);stroke-width:3}
.dl{display:inline-block;font:600 11px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--bad);border:1.5px solid var(--bad);
border-radius:3px;padding:0 5px;margin-right:8px;vertical-align:1px}
tr.hl td{background:color-mix(in srgb,var(--ink) 7%,transparent)}
.ov{position:absolute;transform:translate(0,-50%)}
.ov button{font:600 12px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--ink);background:var(--ground);
border:1.5px solid var(--track);border-radius:10px;padding:1px 9px;cursor:pointer}
.ov button:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.ov .pop{display:none;position:absolute;left:0;top:26px;z-index:5;margin:0;padding:6px 14px;list-style:none;width:420px;background:var(--panel);
border:1px solid var(--rule);border-radius:4px;box-shadow:0 10px 28px rgba(0,0,0,.45)}
.ov:hover .pop,.ov:focus-within .pop{display:block}
.pop li{padding:7px 0;border-bottom:1px solid var(--rule);display:grid;grid-template-columns:auto auto 1fr;align-items:baseline}
.pop li:last-child{border:0}.pop .why{grid-column:2/4;color:var(--muted);font-size:13px}.pop .ref{margin-left:8px}
.pop .ti{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* B */
.vbcols .mapband{padding:16px 36px 8px}
.cols{display:grid;grid-template-columns:repeat(9,minmax(0,1fr));position:relative}
.cols::before{content:"";position:absolute;left:0;right:0;top:9px;height:var(--tw);background:var(--track);border-radius:5px}
.col{position:relative;padding:0 6px}.col:first-child{padding-left:0}
.col.done .ch .stn{border-color:var(--pr)}
.ch{display:flex;flex-direction:column;gap:6px;font:500 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:var(--case);color:var(--muted);margin-bottom:10px}
.ch .stn{width:28px;height:28px;border-radius:50%;background:var(--panel);border:0;position:relative}
.ch .stn::after{content:"";position:absolute;left:11px;top:2px;width:4px;height:24px;background:var(--ink)}
.ch.has,.ch.xfer{color:var(--ink);font-weight:600}
.ch.has .stn{background:var(--ground);border:3px solid var(--ink);width:24px;height:24px;margin:2px}.ch.has .stn::after,.ch.xfer .stn::after{display:none}
.ch.xfer .stn{background:var(--ground);border:5px solid var(--you)}
.ch .c{color:var(--muted);margin-left:4px}
.col ul,.board ul{list-style:none;margin:0;padding:0}
.cd{padding:7px 8px 8px;margin-bottom:6px;border:1px solid var(--rule);border-radius:4px;background:var(--ground)}
.cd.y{border:2px solid var(--you)}.cd.late{border-color:color-mix(in srgb,var(--bad) 70%,var(--rule))}
.cd .h{display:flex;align-items:center;gap:6px;font-size:13px}.cd .ref{margin:0}
.cd .ti{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:13px;line-height:1.3;margin:4px 0 5px}
.cd .f{display:flex;justify-content:space-between;gap:6px;font-size:12px;color:var(--muted)}.cd .why{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.cd .dl{font-size:10px;margin:0 0 0 auto}.cd .age{white-space:nowrap}.cd.simd{border-style:dashed}
.mini{display:flex;align-items:center;gap:6px;font-size:13px;padding:2px 0}.mini .ref{margin:0}
details summary{cursor:pointer;font:600 12px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--ink);padding:3px 0 8px;list-style:none}
details summary::-webkit-details-marker{display:none}
.board{display:grid;grid-template-columns:220px 1fr;align-items:start;gap:16px;border-top:1px solid var(--rule);margin-top:10px;padding-top:10px}
.board ul{display:flex;gap:8px;flex-wrap:wrap}.board .cd{width:220px}
.bl{display:flex;flex-direction:column;font:600 14px var(--f-label);letter-spacing:.07em;text-transform:uppercase;gap:2px}
.bl .term{display:block;width:100%;height:var(--tw);background:var(--incident);border-radius:5px;margin-bottom:6px;opacity:.8}
.bl .m{text-transform:none;letter-spacing:0;font-family:var(--f-body);font-weight:400}
.foot{font:500 13px var(--f-label);color:var(--muted);margin:8px 0 0}
/* C */
.tr.k-incident{stroke-linejoin:round}
"""

LINK_JS = """<script>
document.addEventListener('mouseover',e=>{const h=e.target.closest('[data-k]');document.querySelectorAll('.hl').forEach(n=>n.classList.remove('hl'));
if(h)document.querySelectorAll('[data-k="'+h.dataset.k+'"]').forEach(n=>n.classList.add('hl'))});
</script>"""


def page(d, v, theme, sim):
    items = items_of(d, sim)
    health = P.health_of(d)
    n_you = sum(1 for x in items if x["you"])
    name, fn = VARIANTS[v]
    cls = {"light": "light", "dark": "dark"}.get(theme, "")
    keys = list(VARIANTS)
    i = keys.index(v)
    q = lambda **k: "?" + urllib.parse.urlencode({"variant": v, "theme": theme or "", "sim": "1" if sim else "0", **k})  # noqa: E731
    sw = (f'<div class="proto"><a href="{q(variant=keys[i - 1])}" id="prev">←</a><b>{v} · {name}</b>'
          f'<a href="{q(variant=keys[(i + 1) % len(keys)])}" id="next">→</a>'
          f'<a class="{"on" if sim else ""}" href="{q(sim="0" if sim else "1")}">simulate busy</a></div>'
          '<script>addEventListener("keydown",e=>{if(e.target.closest("input,textarea,[contenteditable]"))return;'
          'if(e.key==="ArrowLeft")prev.click();if(e.key==="ArrowRight")next.click()})</script>')
    title = f"({n_you}) Software factory" if n_you else "Software factory"
    return (f'<!doctype html><html lang="en" class="{cls}"><head><meta charset="utf-8"><title>{title}</title>{P.FONTS}'
            f'<style>{P.CSS}{CSS}</style></head><body>{P.nav(d, n_you)}{fn(d, items, health)}{sw}{LINK_JS}</body></html>')


def main():
    args = sys.argv[1:]
    src = args[args.index("--data") + 1] if "--data" in args else P.DATA_URL

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            v = (q.get("variant") or ["A"])[0].upper()
            v = v if v in VARIANTS else "A"
            body = page(P.load(src), v, (q.get("theme") or [""])[0], (q.get("sim") or ["1"])[0] != "0").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    print("PROTOTYPE: http://localhost:8602/?variant=A  (← → switch variant)")
    HTTPServer(("127.0.0.1", 8602), H).serve_forever()


if __name__ == "__main__":
    main()
