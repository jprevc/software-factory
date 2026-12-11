#!/usr/bin/env python3
"""PROTOTYPE, throw away: three layouts of the Now tab in the transit-diagram world.

Answers "Visual direction and the Now tab" (jprevc/software-factory#10). Not production code.

Run:  python3 dashboard/prototype_now.py        then open http://localhost:8601/?variant=A
      ?variant=A|B|C   the layout (B chosen)
      ?style=midnight|graphite|amber|porcelain|verdigris   palette and type (← → switch)
      ?theme=dark|light  override the OS theme
      ?sim=1           add simulated in-flight Work items (labelled), since the real pipeline is often empty
      --dump DIR       write each variant as a static HTML file (no switcher) and exit
Data: http://bosgame:8600/data.json, fetched on every request (or --data FILE).
"""

import datetime as dt
import html
import json
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

DATA_URL = "http://bosgame:8600/data.json"
STAGES = [("triage", "Triage"), ("queued", "Queued"), ("implementing", "Implementing"), ("pr", "PR open"), ("ci", "CI"),
          ("review", "Review"), ("steward", "Steward"), ("merged", "Merged"), ("deployed", "Deployed")]
HUMAN = {"needs-info": "Has questions for you", "needs-grilling": "Grill it with you", "ready-for-human": "Needs you"}
KINDS = {"issue": "Issue", "pr": "Agent PR", "incident": "Incident", "report": "Report"}

E = html.escape


def t(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def now():
    return dt.datetime.now(dt.timezone.utc)


def hm(s):
    return t(s).astimezone().strftime("%H:%M") if s else ""


def ago(s):
    m = int((now() - t(s)).total_seconds() // 60)
    if m < 60:
        return f"{m} min"
    if m < 48 * 60:
        return f"{m // 60} h {m % 60:02d}"
    return f"{m // 1440} d"


def short(repo):
    return repo.split("/")[1]


def app_of(repo):
    s = short(repo)
    return "listing-watch" if s.startswith("listing-watch") else s


# ---------------------------------------------------------------- model (rough; #9 settles the real one)

def items_of(d, sim):
    out = []
    today = now().astimezone().date()
    for i in d["issues"]:
        if i["state"] != "open" or "later" in i["labels"]:
            continue
        L = i["labels"]
        hit = next((h for h in HUMAN if h in L), None)
        kind = "issue"
        if i["board"]:
            if "incident" not in L:
                continue
            kind = "incident"
        base = dict(kind=kind, repo=i["repo"], number=i["number"], url=i["url"], title=i["title"], since=i["created"],
                    you=bool(hit), running="agent-working" in L, why=HUMAN.get(hit, ""), sim=False)
        if hit or "needs-triage" in L or kind == "incident":
            out.append(dict(base, stage="triage", why=base["why"] or ("Triaging" if base["running"] else "Waiting for triage")))
        elif "ready-for-agent" in L:
            out.append(dict(base, stage="implementing" if base["running"] else "queued",
                            why="Implementing" if base["running"] else "Queued"))
    for p in d["prs"]:
        base = dict(kind="pr", repo=p["repo"], number=p["number"], url=p["url"], title=p["title"], since=p["created"],
                    you=False, running=False, sim=False, rounds=p.get("steward_rounds") or 0)
        if p["state"] == "open":
            st = p.get("status")
            if st in ("review", "handed-over"):
                why = "Ready for your review" if st == "review" else "Handed over to you"
                out.append(dict(base, stage="review", you=True, why=why))
            elif st == "ci-running":
                out.append(dict(base, stage="ci", why="CI running"))
            elif st in ("ci-red", "conflict"):
                out.append(dict(base, stage="steward", why="CI red, steward on it" if st == "ci-red" else "Conflict, steward on it"))
            else:
                out.append(dict(base, stage="pr", why="PR open"))
        elif p.get("merged") and t(p["merged"]).astimezone().date() == today:
            dep = sorted((x for x in d["host"]["deploys"] if x["app"] == app_of(p["repo"]) and x["result"] == "deployed"
                          and t(x["at"]) >= t(p["merged"])), key=lambda x: x["at"])
            if dep:
                out.append(dict(base, stage="deployed", since=dep[0]["at"], why=f"merged {hm(p['merged'])} · deployed {hm(dep[0]['at'])}"))
            else:
                out.append(dict(base, stage="merged", since=p["merged"], why=f"merged {hm(p['merged'])}"))
    for r in d["running"]:
        for x in out:
            if x["repo"] == r["repo"] and x["title"] == r["title"]:
                x["running"] = True
    if sim:
        ago_ = lambda m: (now() - dt.timedelta(minutes=m)).isoformat()  # noqa: E731
        out += [
            dict(kind="issue", repo="jprevc/pursegraph", number=270, url="#", title="Budgets: carry unspent amounts into next month",
                 since=ago_(6), stage="implementing", you=False, running=True, why="Implementing · run 4 min", sim=True),
            dict(kind="pr", repo="jprevc/listing-watch-spiders", number=40, url="#", title="Retry the feed fetch on 503",
                 since=ago_(18), stage="ci", you=False, running=True, why="CI running", sim=True),
            dict(kind="pr", repo="jprevc/pursegraph", number=268, url="#", title="Accounts: sort by last activity",
                 since=ago_(55), stage="steward", you=False, running=False, why="CI red, steward on it", sim=True),
            dict(kind="issue", repo="jprevc/listing-watch", number=41, url="#", title="Show the last spider run per query",
                 since=ago_(12), stage="queued", you=False, running=False, why="Queued", sim=True),
            dict(kind="incident", repo="jprevc/factory-board", number=7, url="#", title="pursegraph-web-1 restarted 3 times",
                 since=ago_(3), stage="triage", you=False, running=True, why="Triaging", sim=True),
        ]
    return out


def health_of(d):
    h = d["host"]
    rows = []
    for name in ("factory-relay", "factory-autodeploy"):
        u = h["units"].get(name, {})
        ok = u.get("result") == "success" and u.get("timer") == "active"
        parts = (u.get("last") or "").split(" ")
        last = parts[2][:5] if len(parts) > 2 else None
        rows.append(dict(name=name, line="host", ok=ok, note=f"ran {last}" if last else "last run unknown", state="Good service" if ok else f"Failed ({u.get('result')})"))
    relay = h.get("relay") or {}
    apps = sorted({app_of(r) for r in d["repos"] if app_of(r) in (h.get("deployed") or {})})
    for app in apps:
        cs = {n: c for n, c in (relay.get("containers") or {}).items() if n.startswith(app)}
        http_ok = not (relay.get("http") or {}).get(app, {}).get("down_runs")
        bad = [n for n, c in cs.items() if not c.get("running") or c.get("health") not in (None, "healthy")]
        restarts = sum(c.get("restarts", 0) for c in cs.values())
        dep = [x for x in h["deploys"] if x["app"] == app and x["result"] == "deployed"]
        note = f"deployed {hm(dep[-1]['at'])} · {dep[-1]['sha'][:7]}" if dep else ""
        ok = http_ok and not bad
        state = "Good service" if ok else ("Down" if not http_ok else "Part suspended")
        if restarts and ok:
            state = f"{restarts} restarts"
        rows.append(dict(name=app, line="app", ok=ok, note=note, state=state))
    week = now() - dt.timedelta(days=7)
    inc = [i for i in d["issues"] if i["board"] and "incident" in i["labels"]]
    open_ = [i for i in inc if i["state"] == "open"]
    wk = [i for i in inc if t(i["created"]) >= week]
    rows.append(dict(name="Incidents", line="incident", ok=not open_, note=f"{len(wk)} this week",
                     state=f"{len(open_)} open" if open_ else "None open"))
    return rows


# ---------------------------------------------------------------- shared pieces

ICON = {
    "issue": '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5"/><circle cx="8" cy="8" r="1.4" class="f"/></svg>',
    "pr": '<svg viewBox="0 0 16 16"><circle cx="4.5" cy="3.5" r="1.8"/><circle cx="4.5" cy="12.5" r="1.8"/><circle cx="11.5" cy="12.5" r="1.8"/><path d="M4.5 5.3v5.4M11.5 10.7V6.5a2 2 0 0 0-2-2H7"/></svg>',
    "incident": '<svg viewBox="0 0 16 16"><path d="M8 1.8 14.2 8 8 14.2 1.8 8z"/><path d="M8 5.2v3.6M8 10.8v.4"/></svg>',
    "report": '<svg viewBox="0 0 16 16"><path d="M3.5 1.8h6l3 3v9.4h-9z"/><path d="M6 12V9.5M8 12V7.5M10 12v-1.5"/></svg>',
}


def badge(kind, label=True):
    word = {"issue": "Issue", "pr": "PR", "incident": "Incident", "report": "Report"}[kind]
    return f'<span class="kb k-{kind}" title="{KINDS[kind]}">{ICON[kind]}{word if label else ""}</span>'


def ref(x):
    return f'<a class="ref" href="{E(x["url"])}">{E(short(x["repo"]))}#{x["number"]}</a>'


def simtag(x):
    return ' <span class="sim">simulated</span>' if x.get("sim") else ""


def nav(d, n_you):
    n = f'<span class="n">{n_you}</span>' if n_you else ""
    return (f'<nav class="tabs"><span class="mark"><svg viewBox="0 0 22 22"><path d="M2 11h18"/><circle cx="11" cy="11" r="4.5"/></svg>'
            f'Software factory</span><a class="on" href="#">Now{n}</a><a href="#">Activity</a><a href="#">Metrics</a><a href="#">Report</a>'
            f'<span class="at">data from {hm(d["collected"])} · {len(d["repos"])} repos + board</span></nav>')


def status_rows(health):
    out = []
    for h in health:
        cls = "ok" if h["ok"] else "bad"
        out.append(f'<li class="ls"><i class="ln ln-{h["line"]}"></i><span class="nm">{E(h["name"])} <span class="m">{E(h["note"])}</span></span>'
                   f'<span class="st {cls}">{E(h["state"])}</span></li>')
    return "".join(out)


def report_row(d):
    r = d.get("report") or {}
    f = r.get("factory") or {}
    if not r:
        return ""
    return (f'<li class="ls"><i class="ln ln-report"></i><span class="nm">{badge("report", False)} '
            f'<a href="{E(r.get("url", "#"))}">Week of {E(dt.date.fromisoformat(r["week"]).strftime("%-d %b"))}</a></span>'
            f'<span class="m num">{f.get("runs")} runs · {f.get("merged")} merged · ${f.get("cost"):.2f}</span></li>')


# ---------------------------------------------------------------- variant A: the vertical line

def variant_a(d, items, health):
    you = [x for x in items if x["you"]]
    rows = []
    for key, label in STAGES:
        here = [x for x in items if x["stage"] == key]
        here.sort(key=lambda x: (not x["you"], x["since"]))
        done = key in ("merged", "deployed")
        cls = "stn" + (" has" if here else " empty") + (" xfer" if any(x["you"] for x in here) else "") + (" done" if done else "")
        body = []
        shown = here[:3] if done else here
        for x in shown:
            live = '<span class="live" aria-label="running"></span>' if x["running"] else ""
            yt = '<span class="you">You</span>' if x["you"] else ""
            body.append(f'<div class="it{" y" if x["you"] else ""}">{badge(x["kind"])}{ref(x)}<span class="ti">{E(x["title"])}</span>{simtag(x)}'
                        f'<span class="why">{yt}{live}{E(x["why"])}</span><span class="age num">{"" if done else ago(x["since"])}</span></div>')
        if done and len(here) > 3:
            body.append(f'<div class="more">and {len(here) - 3} more today</div>')
        count = f'<span class="cnt num">{len(here)}</span>' if here else ""
        rows.append(f'<div class="{cls}"><div class="rail"><span class="dot"></span></div>'
                    f'<div class="sl">{label}{count}</div><div class="its">{"".join(body)}</div></div>')
    head = (f'<p class="census"><b class="num">{len(you)}</b> waiting on you'
            f'<span class="sep"></span><b class="num">{sum(1 for x in items if x["stage"] not in ("merged", "deployed") and not x["you"])}</b> in flight'
            f'<span class="sep"></span><b class="num">{sum(1 for x in items if x["stage"] in ("merged", "deployed"))}</b> merged today</p>')
    return f"""<main class="va">{head}<div class="grid"><section class="line">{"".join(rows)}</section>
<aside><h2>Line status</h2><ul class="lst">{status_rows(health)}{report_row(d)}</ul></aside></div></main>"""


# ---------------------------------------------------------------- variant B: the horizontal map

def map_svg(items, w=1360, compact=False):
    n = len(STAGES)
    x0, x1 = 40, w - 40
    xs = [x0 + (x1 - x0) * i / (n - 1) for i in range(n)]
    ly = 44 if compact else 130
    h = 92 if compact else 300
    p = [f'<svg class="map" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Pipeline">']
    p.append(f'<line class="trk" x1="{x0}" y1="{ly}" x2="{x1}" y2="{ly}"/>')
    p.append(f'<line class="trk done" x1="{xs[7]}" y1="{ly}" x2="{x1}" y2="{ly}"/>')
    for i, (key, label) in enumerate(STAGES):
        here = [x for x in items if x["stage"] == key]
        x = xs[i]
        anchor = "start" if i == 0 else "end" if i == n - 1 else "middle"
        if any(z["you"] for z in here):
            p.append(f'<circle class="xfer" cx="{x}" cy="{ly}" r="11"/>')
        elif here:
            p.append(f'<circle class="stop" cx="{x}" cy="{ly}" r="8"/>')
        else:
            p.append(f'<line class="tick" x1="{x}" y1="{ly - 12}" x2="{x}" y2="{ly + 12}"/>')
        lab_y = ly + (30 if compact else 36)
        p.append(f'<text class="sn{" hot" if here else ""}" x="{x}" y="{lab_y}" text-anchor="{anchor}">{label}'
                 f'{f" · {len(here)}" if here else ""}</text>')
        if compact:
            for j, z in enumerate(here[:6]):
                cx = x + (j - (min(len(here), 6) - 1) / 2) * 13
                p.append(f'<circle class="tr k-{z["kind"]}{" run" if z["running"] else ""}{" y" if z["you"] else ""}" cx="{cx}" cy="{ly - 22}" r="5"/>')
            continue
        if key in ("merged", "deployed"):
            for j, z in enumerate(here[:12]):
                p.append(f'<circle class="tr k-{z["kind"]}" cx="{x - (j % 6) * 13 if anchor == "end" else x + (j % 6 - 2.5) * 13}" cy="{ly - 26 - (j // 6) * 13}" r="5"/>')
            continue
        below = i % 2 == 1  # alternate above and below the line so neighbouring stations' labels never collide
        for j, z in enumerate(here[:3]):
            y = ly + 66 + j * 26 if below else ly - 30 - j * 30
            cls = f'tr k-{z["kind"]}{" run" if z["running"] else ""}'
            p.append(f'<circle class="{cls}" cx="{x}" cy="{y}" r="7"/>')
            lx = x + 14 if anchor != "end" else x - 14
            ta = "start" if anchor != "end" else "end"
            tag = " · you" if z["you"] else ""
            p.append(f'<text class="tl{" y" if z["you"] else ""}" x="{lx}" y="{y + 4}" text-anchor="{ta}">{E(short(z["repo"]))}#{z["number"]}{tag}</text>')
        if len(here) > 3:
            p.append(f'<text class="tl" x="{x + 14}" y="{ly - 120}">+{len(here) - 3}</text>')
    moving = sum(1 for z in items if z["running"])
    p.append(f'<text class="sn" x="{x0}" y="{h - 6}">{moving} running · {sum(1 for z in items if z["stage"] in ("merged", "deployed"))} arrived today</text>' if not compact else "")
    p.append("</svg>")
    return "".join(p)


def wait_table(items, big=False):
    you = sorted((x for x in items if x["you"]), key=lambda x: x["since"])
    if not you:
        return '<p class="empty">Nothing is waiting on you. The factory has what it needs.</p>'
    rows = "".join(f'<tr><td>{badge(x["kind"])}</td><td>{ref(x)}<span class="ti">{E(x["title"])}</span>{simtag(x)}</td>'
                   f'<td><span class="plat">{dict(STAGES)[x["stage"]]}</span></td><td class="why">{E(x["why"])}</td>'
                   f'<td class="r num">{ago(x["since"])}</td></tr>' for x in you)
    return (f'<table class="dep{" big" if big else ""}"><thead><tr><th>Kind</th><th>Work item</th><th>Station</th><th>Why</th>'
            f'<th class="r">Waiting</th></tr></thead><tbody>{rows}</tbody></table>')


def flight_table(items):
    xs = sorted((x for x in items if not x["you"] and x["stage"] not in ("merged", "deployed")), key=lambda x: [k for k, _ in STAGES].index(x["stage"]))
    if not xs:
        return '<p class="empty">Nothing moving. No runs, no queued tickets, no PRs in CI.</p>'
    rows = "".join(f'<tr><td>{badge(x["kind"])}</td><td>{ref(x)}<span class="ti">{E(x["title"])}</span>{simtag(x)}</td>'
                   f'<td><span class="plat">{dict(STAGES)[x["stage"]]}</span></td><td class="why">{"<span class=live></span>" if x["running"] else ""}{E(x["why"])}</td>'
                   f'<td class="r num">{ago(x["since"])}</td></tr>' for x in xs)
    return f'<table class="dep"><tbody>{rows}</tbody></table>'


def variant_b(d, items, health):
    return f"""<main class="vb"><div class="mapband">{map_svg(items)}</div><div class="grid">
<div><h2>Waiting on you</h2>{wait_table(items)}<h2>In flight</h2>{flight_table(items)}</div>
<aside><h2>Line status</h2><ul class="lst">{status_rows(health)}{report_row(d)}</ul></aside></div></main>"""


# ---------------------------------------------------------------- variant C: departures first

def variant_c(d, items, health):
    you = [x for x in items if x["you"]]
    bad = [h for h in health if not h["ok"]]
    ticker = "".join(f'<span class="tk"><i class="ln ln-{h["line"]}"></i>{E(h["name"])} <b class="{"ok" if h["ok"] else "bad"}">{E(h["state"])}</b></span>' for h in health)
    lead = ("Severe delays on " + ", ".join(E(h["name"]) for h in bad)) if bad else "Good service on all lines"
    return f"""<main class="vc"><div class="board"><div class="bh"><h1><span class="num">{len(you)}</span> waiting on you</h1>
<span class="m">oldest first</span></div>{wait_table(items, big=True)}</div>
<div class="spine">{map_svg(items, w=1360, compact=True)}</div>
<div class="cgrid"><div><h2>In flight</h2>{flight_table(items)}</div>
<div><h2>{lead}</h2><div class="ticker">{ticker}</div><ul class="lst">{report_row(d)}</ul></div></div></main>"""


VARIANTS = {"A": ("Vertical line", variant_a), "B": ("Horizontal map", variant_b), "C": ("Departures first", variant_c)}

# ---------------------------------------------------------------- styles

CSS = """
:root{--f-body:Barlow,system-ui,sans-serif;--f-label:"Barlow Condensed",Barlow,sans-serif;--case:uppercase;--track-ls:.07em;--tw:10px;--kbr:10px;
--ground:#0b1230;--panel:#101a40;--rule:#22305f;--ink:#f4f6fb;--muted:#a3aed2;--track:#34437e;
--issue:#3d7bff;--pr:#22b14c;--incident:#e21d2d;--report:#ffc20e;--good:#5fd47f;--bad:#ff5a5a;--you:#ffffff;color-scheme:dark}
:root.light{--ground:#f3f5fa;--panel:#ffffff;--rule:#d8deee;--ink:#0b1230;--muted:#4f5b86;--track:#b9c3e3;
--issue:#1e5bff;--pr:#13893a;--incident:#c8102e;--report:#b98600;--good:#13893a;--bad:#c8102e;--you:#0b1230;color-scheme:light}
@media (prefers-color-scheme:light){:root:not(.dark){--ground:#f3f5fa;--panel:#ffffff;--rule:#d8deee;--ink:#0b1230;--muted:#4f5b86;--track:#b9c3e3;
--issue:#1e5bff;--pr:#13893a;--incident:#c8102e;--report:#b98600;--good:#13893a;--bad:#c8102e;--you:#0b1230;color-scheme:light}}
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--ink);font:15px/1.45 var(--f-body);font-variant-numeric:tabular-nums}
::selection{background:var(--issue);color:#fff}
a{color:inherit;text-decoration:none}a:hover{text-decoration:underline;text-underline-offset:3px}
a:focus-visible{outline:2px solid var(--ink);outline-offset:2px;border-radius:2px}
.num{font-variant-numeric:tabular-nums}
.m{color:var(--muted);font-size:13px}
h1,h2,.tabs a,.mark,.sl,.plat,.st,.sn,th,.you,.kb{font-family:var(--f-label);text-transform:var(--case);letter-spacing:var(--track-ls)}
h2{font-size:15px;font-weight:600;color:var(--muted);margin:22px 0 8px}
.tabs{display:flex;align-items:center;gap:28px;height:54px;padding:0 36px;border-bottom:1px solid var(--rule)}
.mark{display:flex;align-items:center;gap:10px;font-weight:600;font-size:19px;margin-right:14px}
.mark svg{width:22px;height:22px;fill:none;stroke:var(--ink);stroke-width:2.5}
.tabs a{font-size:16px;font-weight:500;color:var(--muted);height:54px;display:flex;align-items:center;border-bottom:3px solid transparent}
.tabs a.on{color:var(--ink);border-color:var(--ink)}.tabs a:hover{color:var(--ink);text-decoration:none}
.tabs .n{margin-left:7px;background:var(--you);color:var(--ground);border-radius:10px;padding:0 7px;font-size:13px;line-height:18px}
.tabs .at{margin-left:auto;color:var(--muted);font-size:13px}
.kb{display:inline-flex;align-items:center;gap:4px;height:20px;padding:0 7px 0 4px;border-radius:var(--kbr);font-size:12px;font-weight:600;color:#fff;vertical-align:1px;white-space:nowrap}
.kb svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.6}.kb svg .f{fill:currentColor}
.k-issue{background:var(--issue)}.k-pr{background:var(--pr)}.k-incident{background:var(--incident)}.k-report{background:var(--report);color:#1a1300}
.ref{color:var(--muted);margin:0 8px 0 10px;white-space:nowrap}.dep .ref{margin-left:0}.ti{color:var(--ink)}
.sim{font-size:11px;color:var(--muted);border:1px dashed var(--muted);border-radius:3px;padding:0 4px;margin-left:6px}
.you{display:inline-block;background:var(--you);color:var(--ground);font-weight:600;font-size:12px;padding:0 6px;border-radius:3px;margin-right:8px}
.live{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--good);margin-right:7px;vertical-align:1px;animation:pulse 1.6s ease-out infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--good) 70%,transparent)}100%{box-shadow:0 0 0 7px transparent}}
@media (prefers-reduced-motion:reduce){.live,.tr.run{animation:none}}
.empty{color:var(--muted);margin:6px 0 4px}
.grid{display:grid;grid-template-columns:1fr 400px;gap:0 40px;padding:0 36px}
aside{border-left:1px solid var(--rule);padding-left:28px}
.lst{list-style:none;margin:0;padding:0}
.ls{display:grid;grid-template-columns:10px 1fr auto;gap:12px;align-items:center;padding:9px 0;border-bottom:1px solid var(--rule)}
.ln{display:block;width:10px;height:26px;border-radius:5px;background:var(--ink)}
.ln-app{background:var(--pr)}.ln-incident{background:var(--incident)}.ln-report{background:var(--report)}
.st{font-weight:600;font-size:13px}.ok{color:var(--good)}.bad{color:var(--bad)}
/* departures tables */
table.dep{width:100%;border-collapse:collapse}
.dep th{font-size:12px;font-weight:500;color:var(--muted);text-align:left;padding:6px 10px;border-bottom:1px solid var(--rule)}
.dep td{padding:9px 10px;border-bottom:1px solid var(--rule);vertical-align:middle}
.dep td:first-child,.dep th:first-child{padding-left:0;width:96px}
.dep .why{color:var(--muted);font-size:14px}.r{text-align:right;white-space:nowrap}
.plat{font-size:13px;font-weight:600;border:1.5px solid var(--ink);border-radius:3px;padding:1px 7px;white-space:nowrap}
.dep.big td{padding:14px 10px;font-size:17px}.dep.big .ti{font-weight:500}.dep.big .why{font-size:15px}
/* map */
.map{display:block;max-width:100%;height:auto}
.trk{stroke:var(--track);stroke-width:var(--tw);stroke-linecap:round}.trk.done{stroke:var(--pr);opacity:.55}
.tick{stroke:var(--ink);stroke-width:3}.stop{fill:var(--ground);stroke:var(--ink);stroke-width:3}
.xfer{fill:var(--ground);stroke:var(--you);stroke-width:5}
.sn{font:500 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:var(--case);fill:var(--muted)}.sn.hot{fill:var(--ink);font-weight:600}
.tl{font:500 13px var(--f-body);fill:var(--ink)}.tl.y{font-weight:600}
.tr.k-issue{fill:var(--issue)}.tr.k-pr{fill:var(--pr)}.tr.k-incident{fill:var(--incident)}.tr.k-report{fill:var(--report)}
.tr.y{stroke:var(--you);stroke-width:2.5}
.tr.run{animation:blink 1.2s ease-in-out infinite alternate}@keyframes blink{to{opacity:.35}}
.mapband{background:var(--panel);border-bottom:1px solid var(--rule);padding:14px 36px 6px}
/* A: vertical line */
.va .census{margin:0;padding:18px 36px;font:500 22px var(--f-body);border-bottom:1px solid var(--rule);display:flex;align-items:baseline;gap:16px}
.va .census b{font-weight:600}.va .sep{width:6px;height:6px;border-radius:50%;background:var(--track);align-self:center}
.line{padding:14px 0 30px}
.stn{display:grid;grid-template-columns:40px 130px 1fr;align-items:start;min-height:30px}
.rail{position:relative;align-self:stretch}
.rail::before{content:"";position:absolute;left:15px;top:0;bottom:0;width:10px;background:var(--track)}
.stn:first-child .rail::before{top:12px}.stn:last-child .rail::before{bottom:auto;height:12px}
.stn.done .rail::before{background:color-mix(in srgb,var(--pr) 55%,var(--ground))}
.dot{position:absolute;left:9px;top:6px;width:22px;height:4px;margin-top:6px;background:var(--ink)}
.stn.has .dot{left:11px;top:3px;width:18px;height:18px;margin:0;border-radius:50%;background:var(--ground);border:3px solid var(--ink)}
.stn.xfer .dot{left:8px;top:0;width:24px;height:24px;border:5px solid var(--you)}
.sl{font-size:14px;font-weight:600;color:var(--muted);padding-top:3px}.stn.has .sl{color:var(--ink)}
.cnt{margin-left:8px;color:var(--muted)}
.its{padding-bottom:10px}
.it{display:grid;grid-template-columns:auto auto 1fr auto;column-gap:0;align-items:baseline;padding:3px 0}
.it .why{grid-column:2/4;margin-left:10px;color:var(--muted);font-size:13px;padding-bottom:4px}
.it .age{grid-row:1;grid-column:4;color:var(--muted);font-size:13px;padding-left:16px}
.it.y .ti{font-weight:600}
.stn.done .ti{color:var(--muted)}
.more{color:var(--muted);font-size:13px;padding:2px 0 0 4px}
/* C: departures first */
.vc .board{padding:8px 36px 18px;border-bottom:1px solid var(--rule)}
.vc .bh{display:flex;align-items:baseline;gap:16px}
.vc h1{font-size:30px;font-weight:600;margin:16px 0 6px}
.vc .spine{background:var(--panel);border-bottom:1px solid var(--rule);padding:8px 36px 0}
.cgrid{display:grid;grid-template-columns:1fr 460px;gap:40px;padding:0 36px}
.ticker{display:flex;flex-wrap:wrap;gap:8px 18px;padding:6px 0 10px}
.tk{display:inline-flex;align-items:center;gap:8px;font-size:14px}.tk .ln{width:8px;height:18px}
.tk b{font:600 12px var(--f-label);letter-spacing:.07em;text-transform:uppercase}

/* ---- styles (?style=) ---- */
:root.s-graphite{--f-body:Overpass,system-ui,sans-serif;--f-label:Overpass,sans-serif;--track-ls:.04em;--tw:12px;--kbr:3px;
--ground:#111214;--panel:#191a1e;--rule:#2a2c33;--ink:#f2f2f0;--muted:#a0a2aa;--track:#3b3e47;
--issue:#4c8dff;--pr:#2fbf71;--incident:#ff4d4f;--report:#ffb020;--good:#2fbf71;--bad:#ff4d4f;--you:#ffffff;color-scheme:dark}
:root.s-graphite .trk{stroke-linecap:butt}:root.s-graphite .stop,:root.s-graphite .xfer{fill:var(--ink)}
:root.s-amber{--f-body:"Saira Semi Condensed",system-ui,sans-serif;--f-label:"Saira Semi Condensed",sans-serif;--track-ls:.05em;--tw:6px;--kbr:2px;
--ground:#0d0b08;--panel:#15120c;--rule:#2d261a;--ink:#ffcd6b;--muted:#b0915c;--track:#4a3c24;
--issue:#7fb0ff;--pr:#8be09a;--incident:#ff6a4d;--report:#f3ead6;--good:#8be09a;--bad:#ff6a4d;--you:#ffffff;color-scheme:dark}
:root.s-amber .tabs .n{color:#0d0b08}:root.s-amber .kb{background:transparent;border:1.5px solid currentColor}
:root.s-amber .k-issue{color:var(--issue)}:root.s-amber .k-pr{color:var(--pr)}:root.s-amber .k-incident{color:var(--incident)}:root.s-amber .k-report{color:var(--report)}
:root.s-porcelain{--f-body:Archivo,system-ui,sans-serif;--f-label:"Archivo",sans-serif;--case:none;--track-ls:0;--tw:14px;--kbr:3px;
--ground:#f6f6f2;--panel:#ffffff;--rule:#dcdcd4;--ink:#141414;--muted:#5c5c57;--track:#cfcfc8;
--issue:#0019a8;--pr:#00782a;--incident:#dc241f;--report:#ffd300;--good:#00782a;--bad:#dc241f;--you:#141414;color-scheme:light}
:root.s-porcelain h1,:root.s-porcelain h2,:root.s-porcelain .tabs a,:root.s-porcelain .mark,:root.s-porcelain th,:root.s-porcelain .sn{font-stretch:75%;font-weight:600}
:root.s-porcelain .k-report{color:#141414}:root.s-porcelain .mapband{background:#ffffff}
:root.s-verdigris{--f-body:"Red Hat Text",system-ui,sans-serif;--f-label:"Red Hat Display",sans-serif;--case:none;--track-ls:.01em;--tw:8px;--kbr:10px;
--ground:#0e1a19;--panel:#132422;--rule:#23403c;--ink:#e9efe6;--muted:#97aea6;--track:#2e4d48;
--issue:#78b6ff;--pr:#8fd694;--incident:#ff7a6b;--report:#f2c66d;--good:#8fd694;--bad:#ff7a6b;--you:#fff6e0;color-scheme:dark}
:root.s-verdigris .kb{color:#0e1a19}:root.s-verdigris .tabs a.on{border-color:var(--you)}
/* prototype switcher */
.proto{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);display:flex;gap:6px;align-items:center;background:#fff;color:#111;
font:13px/1 system-ui,sans-serif;padding:6px;border-radius:999px;box-shadow:0 6px 24px rgba(0,0,0,.45);z-index:9}
.proto a{padding:7px 11px;border-radius:999px;color:#111}.proto a:hover{background:#eee;text-decoration:none}.proto b{padding:0 8px}
.proto .on{background:#111;color:#fff}.proto span{color:#777;padding:0 2px 0 8px}
"""

FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600&family=Barlow:wght@400;500;600&family=Overpass:wght@400;600;700&family=Saira+Semi+Condensed:wght@400;500;600&family=Archivo:wdth,wght@62..100,400;500;600;700&family=Red+Hat+Text:wght@400;500;600&family=Red+Hat+Display:wght@500;600;700&display=swap" rel="stylesheet">')


STYLES = {"midnight": "Midnight enamel", "graphite": "Graphite", "amber": "Amber board", "porcelain": "Porcelain", "verdigris": "Verdigris"}


def page(d, v, theme, sim, style="midnight", switcher=True):
    items = items_of(d, sim)
    health = health_of(d)
    n_you = sum(1 for x in items if x["you"])
    name, fn = VARIANTS[v]
    cls = " ".join(c for c in ({"light": "light", "dark": "dark"}.get(theme, ""), f"s-{style}" if style != "midnight" else "") if c)
    sw = ""
    if switcher:
        keys = list(STYLES)
        i = keys.index(style)
        q = lambda **k: "?" + urllib.parse.urlencode({"variant": v, "style": style, "theme": theme or "", "sim": "1" if sim else "", **k})  # noqa: E731
        others = "".join(f'<a class="{"on" if k == v else ""}" href="{q(variant=k)}">{k}</a>' for k in VARIANTS)
        sw = (f'<div class="proto"><a href="{q(style=keys[i - 1])}" id="prev">←</a><b>{i + 1}/{len(keys)} · {STYLES[style]}</b>'
              f'<a href="{q(style=keys[(i + 1) % len(keys)])}" id="next">→</a><span>layout</span>{others}'
              f'<a class="{"on" if sim else ""}" href="{q(sim="" if sim else "1")}">simulate busy</a></div>'
              '<script>addEventListener("keydown",e=>{if(e.target.closest("input,textarea,[contenteditable]"))return;'
              'if(e.key==="ArrowLeft")prev.click();if(e.key==="ArrowRight")next.click()})</script>')
    title = f"({n_you}) Software factory" if n_you else "Software factory"
    return (f'<!doctype html><html lang="en" class="{cls}"><head><meta charset="utf-8"><title>{title}</title>{FONTS}<style>{CSS}</style></head>'
            f'<body>{nav(d, n_you)}{fn(d, items, health)}{sw}</body></html>')


def load(src):
    if src.startswith("http"):
        with urllib.request.urlopen(src, timeout=10) as r:
            return json.load(r)
    with open(src) as f:
        return json.load(f)


def main():
    args = sys.argv[1:]
    src = args[args.index("--data") + 1] if "--data" in args else DATA_URL
    if "--dump" in args:
        out = args[args.index("--dump") + 1]
        d = load(src)
        for st in STYLES:
            with open(f"{out}/style-{st}.html", "w") as f:
                f.write(page(d, "B", "", "--sim" in args, st, switcher=False))
        return

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            v = (q.get("variant") or ["B"])[0].upper()
            v = v if v in VARIANTS else "B"
            st = (q.get("style") or ["midnight"])[0]
            st = st if st in STYLES else "midnight"
            body = page(load(src), v, (q.get("theme") or [""])[0], bool((q.get("sim") or [""])[0]), st).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    print("PROTOTYPE: http://localhost:8601/?variant=B&style=midnight  (← → switch style)")
    HTTPServer(("127.0.0.1", 8601), H).serve_forever()


if __name__ == "__main__":
    main()
