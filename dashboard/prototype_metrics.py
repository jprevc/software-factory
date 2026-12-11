#!/usr/bin/env python3
"""PROTOTYPE, throw away: three takes on the Metrics tab, drawn as server-rendered SVG.

Answers "Which metrics to chart, and how" (jprevc/software-factory#13). Not production code.
Builds on prototype_now.py ("Midnight enamel", #10) and prototype_activity.py (filter bar, #12).

Three variants of the Metrics tab, switchable via ?variant=, on one throwaway route:
  A  Chart wall        the starting set of six charts, two per row, each with a table twin
  B  Line performance  headline tiles (value, change on the previous window, sparkline); a tile opens its chart; a table per repo
  C  Journey times     one row per merged Agent PR, its lead time split into stages; the rest as small multiples

Run:  python3 dashboard/prototype_metrics.py     then open http://localhost:8603/?variant=A
      ?window=7d|30d|90d|all   time range (default 30d); days up to 31 d, weeks past that
      ?repo=pursegraph,...     filter by repo (short names)
      ?focus=runs|prs|ttm|cost|rounds|deploys   (B) which tile's chart is open
      ?sim=1                   add simulated history before the real first day (every chart says so)
      ?theme=dark|light        override the OS theme
Data: http://bosgame:8600/data.json (or --data FILE). Incidents and origin issue dates come from `gh` once
and are cached in dashboard/.prototype_metrics_cache.json and .prototype_activity_cache.json (not committed).
"""

import datetime as dt
import json
import math
import os
import random
import statistics
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prototype_activity as pa  # noqa: E402
import prototype_now as pn  # noqa: E402

E = pn.E
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".prototype_metrics_cache.json")
WINDOWS = {"7d": 7, "30d": 30, "90d": 90, "all": None}
RUN_KINDS = [("triage", "Triage"), ("implement", "Implement"), ("steward", "Steward"), ("other", "Audit & retro")]
OK = {"pr", "fix", "done", "pushed", "ready", "replied"}
YOU = {"needs-info", "human"}
STUCK = {"stuck"}
STAGES = [("before", "Before implementing", "var(--st1)"), ("impl", "Implementing", "var(--st2)"),
          ("review", "In review", "var(--st3)"), ("deploy", "To deploy", "var(--st4)")]


def t(s):
    return pn.t(s)


def loc(x):
    return x.astimezone()


def fmt_dur(h):
    """Hours as '12 min', '3 h 05', '2.4 d'."""
    if h is None:
        return "–"
    m = h * 60
    if m < 60:
        return f"{max(1, round(m))} min"
    if h < 24:
        return f"{int(h)} h {int(m % 60):02d}"
    return f"{h / 24:.1f} d"


def money(v):
    return f"${v:,.2f}" if v < 100 else f"${v:,.0f}"


# ---------------------------------------------------------------- data (rough; #9 settles the real model)

def board_issues(board):
    if os.path.exists(CACHE):
        with open(CACHE) as f:
            return json.load(f)
    r = subprocess.run(["gh", "issue", "list", "--repo", board, "--state", "all", "--limit", "500", "--json",
                        "number,title,createdAt,closedAt,labels"], capture_output=True, text=True, timeout=60)
    out = [dict(number=i["number"], title=i["title"], created=i["createdAt"], closed=i["closedAt"],
                labels=[lb["name"] for lb in i["labels"]]) for i in json.loads(r.stdout or "[]")]
    with open(CACHE, "w") as f:
        json.dump(out, f, indent=1)
    return out


def result_of(r):
    if r in OK:
        return "ok"
    if r in YOU:
        return "you"
    if r in STUCK:
        return "stuck"
    return "none"


def model(d, sim):
    board = d["board"]
    bi = board_issues(board)
    runs = []
    for m in d["metrics"]:
        fin = t(m["finished"])
        k = m["kind"] if m["kind"] in ("triage", "implement", "steward") else "other"
        runs.append(dict(at=fin, start=fin - dt.timedelta(milliseconds=m.get("duration_ms") or 0), kind=k, raw=m["kind"],
                         res=result_of(m.get("result")), result=m.get("result") or "no result", cost=m.get("cost_estimate_usd") or 0,
                         repo=pn.short(m["repo"]), issue=m["issue"], sim=False))
    deploys = [dict(at=t(x["at"]), app=x["app"], ok=x["result"] == "deployed", result=x["result"], sim=False)
               for x in d["host"]["deploys"]]
    incidents = [dict(at=t(i["created"]), closed=t(i["closed"]), number=i["number"], title=i["title"],
                      app=next((lb[4:] for lb in i["labels"] if lb.startswith("app:")), None), sim=False)
                 for i in bi if "incident" in i["labels"]]
    board_created = {i["number"]: t(i["created"]) for i in bi}

    # Agent PRs and their journeys: filed → implement start → PR opened → merged → deployed
    keys = set()
    for p in d["prs"]:
        b = p["branch"].removeprefix("agent/")
        if b.isdigit():
            keys.add((p["repo"], int(b)))
    origins = pa.fetch_origins(sorted(keys))
    prs = []
    for p in d["prs"]:
        b = p["branch"].removeprefix("agent/")
        filed, okind, onum = None, "issue", None
        if b.isdigit():
            onum = int(b)
            o = origins.get(f'{p["repo"]}#{onum}')
            filed = t(o["created_at"]) if o else None
        else:
            for pre, kd in (("incident-", "incident"), ("retro-", "retro"), ("report-", "report")):
                if b.startswith(pre):
                    okind, onum = kd, int(b[len(pre):])
                    filed = board_created.get(onum)
        created, merged = t(p["created"]), t(p["merged"])
        impl = [r for r in runs if r["raw"] == "implement" and r["repo"] == pn.short(p["repo"]) and r["issue"] == onum
                and r["at"] <= created + dt.timedelta(minutes=15)]
        impl_start = max(impl, key=lambda r: r["at"])["start"] if impl else None
        deployed = None
        if merged:
            app = pn.app_of(p["repo"])
            later = [x["at"] for x in deploys if x["ok"] and x["app"] == app and x["at"] >= merged]
            deployed = min(later) if later else None
        prs.append(dict(repo=pn.short(p["repo"]), number=p["number"], title=p["title"], url=p["url"], okind=okind,
                        created=created, merged=merged, closed=t(p["closed"]), rounds=p["steward_rounds"],
                        filed=filed, impl_start=impl_start, deployed=deployed, sim=False,
                        lead_start=filed or created, end=(deployed or merged) if merged else None,
                        cost=sum(r["cost"] for r in runs if r["repo"] == pn.short(p["repo"]) and r["issue"] in (onum, p["number"]))))
    m = dict(runs=runs, prs=prs, deploys=deploys, incidents=incidents)
    if sim:
        simulate(m)
    return m


def simulate(m):
    """Fill the 90 days before the first real day with real items, each copied onto random days (marked sim)."""
    rng = random.Random(13)
    first = min(r["at"] for r in m["runs"]).astimezone().date()
    real_days = max(1, (pn.now().astimezone().date() - first).days + 1)
    level = 0.5
    for back in range(1, 91):
        day = first - dt.timedelta(days=back)
        level = min(1.3, max(0.1, level + rng.uniform(-0.18, 0.16)))  # quieter the further back
        weekend = day.weekday() >= 5
        p = level / real_days * (0.4 if weekend else 1)
        for key in ("runs", "prs", "deploys", "incidents"):
            for x in [x for x in m[key] if not x["sim"]]:
                if rng.random() < p * (0.35 if key == "incidents" else 1):
                    anchor = x.get("created") or x["at"]
                    shift = dt.datetime.combine(day, anchor.astimezone().timetz()) - anchor
                    y = dict(x, sim=True)
                    for f in ("at", "start", "created", "merged", "closed", "filed", "impl_start", "deployed", "lead_start", "end"):
                        if y.get(f):
                            y[f] = y[f] + shift
                    m[key].append(y)


# ---------------------------------------------------------------- window, bins, filters

def window_of(st, m):
    today = pn.now().astimezone().date()
    days = WINDOWS[st["window"]]
    if days is None:
        firsts = [x.get("created") or x["at"] for k in ("runs", "prs", "deploys") for x in m[k]]
        days = (today - min(firsts).astimezone().date()).days + 1
    start = today - dt.timedelta(days=days - 1)
    grain = "day" if days <= 31 else "week"
    if grain == "week":
        start = start - dt.timedelta(days=start.weekday())
    bins = []
    cur = start
    while cur <= today:
        nxt = cur + dt.timedelta(days=1 if grain == "day" else 7)
        bins.append(dict(start=cur, end=nxt, label=label_of(cur, grain, len(bins))))
        cur = nxt
    return dict(start=start, end=today + dt.timedelta(days=1), bins=bins, grain=grain, days=days)


def label_of(day, grain, i):
    if grain == "week":
        return f"wk {day.strftime('%-d %b')}"
    return day.strftime("%a %-d %b")


def tick_label(b, grain, n, i):
    if grain == "day" and n <= 8:
        return b["start"].strftime("%a %-d")
    step = 1 if n <= 8 else 7 if grain == "day" else max(1, n // 7)
    if (n - 1 - i) % step:
        return ""
    return b["start"].strftime("%-d %b")


def in_win(x, w, f="at"):
    v = x.get(f)
    return v is not None and w["start"] <= v.astimezone().date() < w["end"]


def bin_of(x, w, f="at"):
    d = x[f].astimezone().date()
    for i, b in enumerate(w["bins"]):
        if b["start"] <= d < b["end"]:
            return i
    return None


def filt(m, st):
    if not st["repo"]:
        return m
    apps = {pn.app_of("x/" + r) for r in st["repo"]}
    return dict(runs=[x for x in m["runs"] if x["repo"] in st["repo"]], prs=[x for x in m["prs"] if x["repo"] in st["repo"]],
                deploys=[x for x in m["deploys"] if x["app"] in apps], incidents=[x for x in m["incidents"] if x["app"] in apps])


def prev_window(w):
    span = w["end"] - w["start"]
    return dict(w, start=w["start"] - span, end=w["start"])


# ---------------------------------------------------------------- svg helpers

def nice(v, n=4):
    if v <= 0:
        return 1, 1
    raw = v / n
    mag = 10 ** math.floor(math.log10(raw))
    for s in (1, 2, 2.5, 5, 10):
        if raw <= s * mag:
            step = s * mag
            break
    return step * math.ceil(v / step), step


def tipattr(title, rows):
    return f' tabindex="0" data-tip="{E(json.dumps(dict(t=title, r=rows)))}"'


def colpath(x, y, w, h, top_round):
    if h <= 0:
        return ""
    r = min(4, h, w / 2) if top_round else 0
    return (f'M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}H{x + w - r:.1f}'
            f'Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z')


def yfmt(v, money_axis):
    if money_axis:
        return f"${v:g}"
    return f"{v:g}"


def columns(w, series, *, money_axis=False, lanes=(), height=200, width=640, small=False, aria=""):
    """Stacked columns over the window's bins. series: [(name, css colour, [value per bin])], bottom first.
    lanes: [(name, mark, [count per bin])] drawn as a row of marks under the axis."""
    bins = w["bins"]
    n = len(bins)
    ml, mr, mt = (34, 6, 8) if small else (84 if lanes else 46, 10, 12)
    lane_h = 18 * len(lanes)
    mb = (18 if small else 24) + lane_h
    pw, ph = width - ml - mr, height - mt - mb
    tot = [sum(s[2][i] for s in series) for i in range(n)]
    top, step = nice(max(tot) if tot else 0)
    sy = ph / top
    slot = pw / n
    bw = min(24 if not small else 14, slot * 0.62)
    out = [f'<svg class="ch" viewBox="0 0 {width} {height}" role="img" aria-label="{E(aria)}">']
    v = 0
    while v <= top + 1e-9:
        y = mt + ph - v * sy
        out.append(f'<line class="gl" x1="{ml}" x2="{width - mr}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text class="ax" x="{ml - 6}" y="{y + 4:.1f}" text-anchor="end">{yfmt(round(v, 2), money_axis)}</text>')
        v += step
    for i, b in enumerate(bins):
        x = ml + slot * i + (slot - bw) / 2
        y0 = mt + ph
        segs = [(s[0], s[1], s[2][i]) for s in series if s[2][i] > 0]
        rows = [[money(s[2][i]) if money_axis else f"{s[2][i]:g}", s[0], s[1]] for s in series]
        rows += [[f"{lz[2][i]}", lz[0], ""] for lz in lanes if lz[2][i]]
        out.append(f'<g class="col"{tipattr(b["label"] + (" · " + (money(tot[i]) if money_axis else f"{tot[i]:g}") + " total" if len(series) > 1 else ""), rows)}>'
                   f'<rect class="bg" x="{ml + slot * i:.1f}" y="{mt}" width="{slot:.1f}" height="{ph + lane_h + 4}"/>')
        for j, (_, col, val) in enumerate(segs):
            h = val * sy
            last = j == len(segs) - 1
            hh = h if last else max(1, h - 2)
            out.append(f'<path d="{colpath(x, y0 - h, bw, hh, last)}" style="fill:{col}"/>')
            y0 -= h
        for k, lz in enumerate(lanes):
            c = lz[2][i]
            if c:
                cy = mt + ph + (18 if small else 22) + 18 * k + 4
                out.append(lane_mark(lz[1], x + bw / 2, cy) + (f'<text class="ax" x="{x + bw / 2 + 8:.1f}" y="{cy + 4:.1f}">{c}</text>' if c > 1 and slot >= 30 else ""))
        out.append("</g>")
    out.append(f'<line class="base" x1="{ml}" x2="{width - mr}" y1="{mt + ph}" y2="{mt + ph}"/>')
    for i, b in enumerate(bins):
        lab = tick_label(b, w["grain"], n, i)
        if lab and not small or (small and i in (0, n - 1)):
            lab = lab or b["start"].strftime("%-d %b")
            out.append(f'<text class="ax" x="{ml + slot * i + slot / 2:.1f}" y="{mt + ph + 15}" text-anchor="middle">{lab}</text>')
    for k, lz in enumerate(lanes):
        cy = mt + ph + 22 + 18 * k + 4
        out.append(f'<text class="ax ln" x="{ml - 6}" y="{cy + 4}" text-anchor="end">{E(lz[0])}</text>')
    out.append("</svg>")
    return "".join(out)


def lane_mark(kind, cx, cy):
    if kind == "stuck":
        return f'<circle cx="{cx:.1f}" cy="{cy}" r="4.5" class="mk-bad"/>'
    if kind == "you":
        return f'<circle cx="{cx:.1f}" cy="{cy}" r="4" class="mk-you"/>'
    if kind == "incident":
        return f'<path d="M{cx:.1f},{cy - 6}l6,6l-6,6l-6,-6z" class="mk-inc"/>'
    return ""


LOG_TICKS = [(5 / 60, "5 min"), (0.25, "15 min"), (1, "1 h"), (4, "4 h"), (24, "1 d"), (72, "3 d"), (240, "10 d"), (720, "30 d")]


def ttm_scatter(w, prs, height=220, width=640):
    """Each merged Agent PR as a dot: x = when deployed (merged where the repo has no autodeploy),
    y = lead time from issue filed on a log axis; median as a reference line."""
    pts = [p for p in prs if p["end"] and in_win(p, w, "end")]
    ml, mr, mt, mb = 52, 96, 12, 26
    pw, ph = width - ml - mr, height - mt - mb
    hrs = [(p["end"] - p["lead_start"]).total_seconds() / 3600 for p in pts]
    lo, hi = 5 / 60, max([24] + hrs) * 1.2
    ly = lambda h: mt + ph - (math.log(max(h, lo)) - math.log(lo)) / (math.log(hi) - math.log(lo)) * ph  # noqa: E731
    t0 = dt.datetime.combine(w["start"], dt.time(), tzinfo=pn.now().astimezone().tzinfo)
    span = (dt.datetime.combine(w["end"], dt.time(), tzinfo=t0.tzinfo) - t0).total_seconds()
    lx = lambda x: ml + (x - t0).total_seconds() / span * pw  # noqa: E731
    out = [f'<svg class="ch" viewBox="0 0 {width} {height}" role="img" aria-label="Time to merge per Agent PR">']
    for h, lab in LOG_TICKS:
        if h <= hi:
            out.append(f'<line class="gl" x1="{ml}" x2="{ml + pw}" y1="{ly(h):.1f}" y2="{ly(h):.1f}"/>'
                       f'<text class="ax" x="{ml - 6}" y="{ly(h) + 4:.1f}" text-anchor="end">{lab}</text>')
    n = len(w["bins"])
    for i, b in enumerate(w["bins"]):
        lab = tick_label(b, w["grain"], n, i)
        if lab:
            bx = dt.datetime.combine(b["start"], dt.time(12 if w["grain"] == "day" else 0), tzinfo=t0.tzinfo)
            out.append(f'<text class="ax" x="{lx(bx):.1f}" y="{mt + ph + 16}" text-anchor="middle">{lab}</text>')
    out.append(f'<line class="base" x1="{ml}" x2="{ml + pw}" y1="{mt + ph}" y2="{mt + ph}"/>')
    if hrs:
        med = statistics.median(hrs)
        out.append(f'<line class="rl" x1="{ml}" x2="{ml + pw}" y1="{ly(med):.1f}" y2="{ly(med):.1f}"/>'
                   f'<text class="rlt" x="{ml + pw + 6}" y="{ly(med) + 4:.1f}">median {fmt_dur(med)}</text>')
    for p, h in sorted(zip(pts, hrs), key=lambda z: z[1]):
        cx, cy = lx(p["end"]), ly(h)
        out.append(f'<g class="dot"{tipattr(f"{p["repo"]}#{p["number"]}" + (" (simulated)" if p["sim"] else ""), [[fmt_dur(h), "filed → deployed", "var(--pr)"], [str(p["rounds"]), "Rounds", ""], ["", p["title"][:60], ""]])}>'
                   f'<circle class="hit" cx="{cx:.1f}" cy="{cy:.1f}" r="12"/><circle class="pt" cx="{cx:.1f}" cy="{cy:.1f}" r="4.5"/></g>')
    out.append("</svg>")
    return "".join(out), hrs


def rounds_hist(prs, height=200, width=640, small=False):
    cats = ["0", "1", "2", "3", "4", "5+"]
    cnt = [0] * len(cats)
    for p in prs:
        cnt[min(p["rounds"], 5)] += 1
    ml, mr, mt, mb = (34, 6, 8, 20) if small else (46, 10, 18, 40)
    pw, ph = width - ml - mr, height - mt - mb
    top, step = nice(max(cnt))
    sy = ph / top
    slot = pw / len(cats)
    bw = min(24 if not small else 16, slot * 0.6)
    out = [f'<svg class="ch" viewBox="0 0 {width} {height}" role="img" aria-label="Agent PRs by number of steward Rounds">']
    v = 0
    while v <= top:
        y = mt + ph - v * sy
        out.append(f'<line class="gl" x1="{ml}" x2="{width - mr}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text class="ax" x="{ml - 6}" y="{y + 4:.1f}" text-anchor="end">{v:g}</text>')
        v += step
    for i, c in enumerate(cats):
        x = ml + slot * i + (slot - bw) / 2
        h = cnt[i] * sy
        over = i >= 3
        out.append(f'<g class="col"{tipattr(f"{c} Rounds", [[str(cnt[i]), "Agent PRs", "var(--rk3)"]])}><rect class="bg" x="{ml + slot * i:.1f}" y="{mt}" width="{slot:.1f}" height="{ph}"/>'
                   f'<path d="{colpath(x, mt + ph - h, bw, h, True)}" style="fill:var(--rk3)"/>')
        if cnt[i] and not small:
            out.append(f'<text class="vl" x="{x + bw / 2:.1f}" y="{mt + ph - h - 5:.1f}" text-anchor="middle">{cnt[i]}</text>')
        out.append(f'<text class="ax{" bd" if over else ""}" x="{x + bw / 2:.1f}" y="{mt + ph + 15}" text-anchor="middle">{c}</text></g>')
    rx = ml + slot * 3
    out.append(f'<line class="base" x1="{ml}" x2="{width - mr}" y1="{mt + ph}" y2="{mt + ph}"/>')
    if not small:
        out.append(f'<line class="rl" x1="{rx:.1f}" x2="{rx:.1f}" y1="{mt - 8}" y2="{mt + ph}"/>'
                   f'<text class="rlt" x="{rx + 6:.1f}" y="{mt}">steward stops after 2 (ADR 0011)</text>'
                   f'<text class="ax" x="{ml + pw / 2:.1f}" y="{height - 6}" text-anchor="middle">steward Rounds on the Agent PR</text>')
    out.append("</svg>")
    return "".join(out)


def sparkline(vals, width=150, height=34, cls="spk"):
    n = len(vals)
    if n < 2:
        return ""
    top = max(vals) or 1
    pts = [(2 + i * (width - 8) / (n - 1), height - 4 - v / top * (height - 10)) for i, v in enumerate(vals)]
    path = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    x, y = pts[-1]
    return (f'<svg class="{cls}" viewBox="0 0 {width} {height}" aria-hidden="true"><path class="sl2" d="{path}"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" class="sd"/></svg>')


def legend(items):
    return '<div class="lgd">' + "".join(
        f'<span><i class="sw {"sw-" + c if not c.startswith("var") else ""}" style="{"background:" + c if c.startswith("var") else ""}"></i>{E(n)}</span>'
        for n, c in items) + "</div>"


def table(head, rows):
    h = "".join(f"<th>{E(x)}</th>" for x in head)
    b = "".join("<tr>" + "".join(f"<td>{E(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f'<details class="tw"><summary>Table</summary><table class="dt"><tr>{h}</tr>{b}</table></details>'


# ---------------------------------------------------------------- the six charts (shared by the variants)

def per_bin(items, w, f="at", pred=lambda x: True, val=lambda x: 1):
    out = [0] * len(w["bins"])
    for x in items:
        if x.get(f) and in_win(x, w, f) and pred(x):
            i = bin_of(x, w, f)
            if i is not None:
                out[i] += val(x)
    return out


def sim_note(items, w, f="at"):
    return any(x["sim"] and x.get(f) and in_win(x, w, f) for x in items)


def chart_runs(m, w, small=False, wide=False):
    runs = m["runs"]
    series = [(name, f"var(--rk{i + 1})", per_bin(runs, w, pred=lambda x, k=k: x["kind"] == k)) for i, (k, name) in enumerate(RUN_KINDS)]
    lanes = [("Stuck", "stuck", per_bin(runs, w, pred=lambda x: x["res"] == "stuck")),
             ("Asked you", "you", per_bin(runs, w, pred=lambda x: x["res"] == "you"))]
    inw = [x for x in runs if in_win(x, w)]
    n_stuck = sum(1 for x in inw if x["res"] == "stuck")
    n_you = sum(1 for x in inw if x["res"] == "you")
    head = f"{len(inw)} Runs · {n_stuck} stuck · {n_you} asked you"
    svg = columns(w, series, lanes=() if small else lanes, small=small, **dims(small, wide), aria="Runs per " + w["grain"] + " by kind")
    rows = [[b["label"]] + [s[2][i] for s in series] + [lanes[0][2][i], lanes[1][2][i]] for i, b in enumerate(w["bins"])]
    return dict(key="runs", title="Runs", head=head, svg=svg, sim=sim_note(runs, w),
                legend=legend([(n, c) for n, c, _ in series] + [("Stuck", "bad"), ("Asked you", "you")]),
                table=table([w["grain"].title()] + [n for _, n in RUN_KINDS] + ["Stuck", "Asked you"], rows),
                spark=[sum(s[2][i] for s in series) for i in range(len(w["bins"]))], value=len(inw))


def chart_prs(m, w, small=False, wide=False):
    prs = m["prs"]
    merged = per_bin(prs, w, "closed", lambda x: bool(x["merged"]))
    closed = per_bin(prs, w, "closed", lambda x: not x["merged"])
    n_open = sum(1 for p in prs if not p["closed"] and in_win(p, w, "created"))
    series = [("Merged", "var(--pr)", merged), ("Closed unmerged", "var(--muted)", closed)]
    head = f"{sum(merged)} merged · {sum(closed)} closed unmerged · {n_open} open"
    svg = columns(w, series, small=small, **dims(small, wide), aria="Agent PR outcomes")
    rows = [[b["label"], merged[i], closed[i]] for i, b in enumerate(w["bins"])]
    return dict(key="prs", title="Agent PR outcomes", head=head, svg=svg, sim=sim_note(prs, w, "closed"),
                legend=legend([(n, c) for n, c, _ in series]), table=table([w["grain"].title(), "Merged", "Closed unmerged"], rows),
                spark=merged, value=sum(merged))


def chart_ttm(m, w, small=False, wide=False):
    svg, hrs = ttm_scatter(w, m["prs"], **dims(small, wide))
    med = statistics.median(hrs) if hrs else None
    p90 = sorted(hrs)[int(len(hrs) * 0.9)] if len(hrs) >= 5 else None
    head = f"median {fmt_dur(med)}" + (f" · 90% within {fmt_dur(p90)}" if p90 else "") + f" · {len(hrs)} Agent PRs"
    pts = sorted([p for p in m["prs"] if p["end"] and in_win(p, w, "end")], key=lambda p: p["end"])
    rows = [[p["end"].astimezone().strftime("%a %-d %b %H:%M"), f'{p["repo"]}#{p["number"]}', fmt_dur((p["end"] - p["lead_start"]).total_seconds() / 3600),
             "deployed" if p["deployed"] else "merged (no autodeploy)" if p["merged"] else ""] for p in pts]
    spark = []
    for b in w["bins"]:
        hs = [(p["end"] - p["lead_start"]).total_seconds() / 3600 for p in pts if b["start"] <= p["end"].astimezone().date() < b["end"]]
        spark.append(statistics.median(hs) if hs else 0)
    return dict(key="ttm", title="Lead time, filed → deployed", head=head, svg=svg, sim=sim_note(m["prs"], w, "end"),
                legend=legend([("Agent PR, issue filed → deployed", "var(--pr)"), ("Median", "ref")]),
                table=table(["Deployed", "Agent PR", "Filed → deployed", "Ends at"], rows), spark=spark, value=med)


def chart_cost(m, w, small=False, wide=False):
    runs = m["runs"]
    series = [(name, f"var(--rk{i + 1})", per_bin(runs, w, pred=lambda x, k=k: x["kind"] == k, val=lambda x: x["cost"]))
              for i, (k, name) in enumerate(RUN_KINDS)]
    total = sum(sum(s[2]) for s in series)
    merged = sum(1 for p in m["prs"] if p["merged"] and in_win(p, w, "merged"))
    head = f"{money(total)} estimated" + (f" · {money(total / merged)} per merged Agent PR" if merged else "")
    svg = columns(w, series, money_axis=True, small=small, **dims(small, wide),
                  aria="Estimated cost per " + w["grain"] + " by Run kind")
    rows = [[b["label"]] + [money(s[2][i]) for s in series] for i, b in enumerate(w["bins"])]
    return dict(key="cost", title="Estimated cost", head=head, svg=svg, sim=sim_note(runs, w),
                legend=legend([(n, c) for n, c, _ in series]), table=table([w["grain"].title()] + [n for _, n in RUN_KINDS], rows),
                spark=[sum(s[2][i] for s in series) for i in range(len(w["bins"]))], value=total)


def chart_rounds(m, w, small=False, wide=False):
    prs = [p for p in m["prs"] if p["merged"] and in_win(p, w, "merged") or (not p["merged"] and p["closed"] and in_win(p, w, "closed"))]
    over = sum(1 for p in prs if p["rounds"] > 2)
    mean = statistics.mean([p["rounds"] for p in prs]) if prs else 0
    head = f"{mean:.1f} Rounds per Agent PR · {over} past the limit of 2"
    rows = [[f'{p["repo"]}#{p["number"]}', p["rounds"]] for p in sorted(prs, key=lambda p: -p["rounds"])]
    spark = []
    for b in w["bins"]:
        rs = [p["rounds"] for p in prs if p["closed"] and b["start"] <= p["closed"].astimezone().date() < b["end"]]
        spark.append(statistics.mean(rs) if rs else 0)
    return dict(key="rounds", title="Rounds per Agent PR", head=head, sim=any(p["sim"] for p in prs),
                svg=rounds_hist(prs, **dims(small, wide), small=small),
                legend="", table=table(["Agent PR", "Rounds"], rows), spark=spark, value=mean)


def chart_deploys(m, w, small=False, wide=False):
    ok = per_bin(m["deploys"], w, pred=lambda x: x["ok"])
    bad = per_bin(m["deploys"], w, pred=lambda x: not x["ok"])
    inc = per_bin(m["incidents"], w)
    series = [("Deployed", "var(--good)", ok), ("Failed or skipped (CI red)", "var(--bad)", bad)]
    head = f"{sum(ok)} deployed · {sum(bad)} failed or skipped · {sum(inc)} Incident{'s' if sum(inc) != 1 else ''}"
    svg = columns(w, series, lanes=() if small else [("Incidents", "incident", inc)], small=small,
                  **dims(small, wide), aria="Deploys and Incidents")
    rows = [[b["label"], ok[i], bad[i], inc[i]] for i, b in enumerate(w["bins"])]
    return dict(key="deploys", title="Deploys and Incidents", head=head, svg=svg, sim=sim_note(m["deploys"], w) or sim_note(m["incidents"], w),
                legend=legend([(n, c) for n, c, _ in series] + [("Incident opened", "inc")]),
                table=table([w["grain"].title(), "Deployed", "Failed or skipped", "Incidents"], rows), spark=ok, value=sum(ok), inc=sum(inc))


def dims(small, wide):
    return dict(height=110, width=300) if small else dict(height=300, width=1400) if wide else dict(height=230, width=640)


CHARTS = [chart_runs, chart_prs, chart_ttm, chart_cost, chart_rounds, chart_deploys]


def panel(c, cls=""):
    sim = '<span class="sim">includes simulated days</span>' if c["sim"] else ""
    return (f'<section class="pnl {cls}"><h2>{E(c["title"])}{sim}</h2><p class="hd">{E(c["head"])}</p>{c["legend"]}'
            f'{c["svg"]}{c["table"]}</section>')


# ---------------------------------------------------------------- variant A: chart wall

def variant_a(m, w, st):
    return '<main class="wall">' + "".join(panel(f(m, w)) for f in CHARTS) + "</main>"


# ---------------------------------------------------------------- variant B: line performance

def delta(cur, prev, good_up, fmt):
    if prev in (None, 0) or cur is None:
        return '<span class="dl m">no earlier window</span>'
    ch = (cur - prev) / prev
    if abs(ch) < 0.05:
        return f'<span class="dl m">≈ previous {fmt(prev)}</span>'
    up = ch > 0
    good = up == good_up if good_up is not None else None
    cls = "" if good is None else ("ok" if good else "bad")
    return f'<span class="dl {cls}">{"▲" if up else "▼"} {abs(ch) * 100:.0f}% <span class="m">vs {fmt(prev)}</span></span>'


def variant_b(m, w, st):
    pw = prev_window(w)
    cs = {f.__name__[6:]: f(m, w) for f in CHARTS}
    focus = st.get("focus") or "runs"
    wide = {f.__name__[6:]: f for f in CHARTS}[focus](m, w, wide=True)
    pr = dict(runs=sum(1 for x in m["runs"] if in_win(x, pw)),
              stuck=sum(1 for x in m["runs"] if in_win(x, pw) and x["res"] == "stuck"),
              prs=sum(1 for p in m["prs"] if p["merged"] and in_win(p, pw, "merged")),
              cost=sum(x["cost"] for x in m["runs"] if in_win(x, pw)),
              deploys=sum(1 for x in m["deploys"] if in_win(x, pw) and x["ok"]))
    hp = [(p["merged"] - p["created"]).total_seconds() / 3600 for p in m["prs"] if p["merged"] and in_win(p, pw, "merged")]
    pr["ttm"] = statistics.median(hp) if hp else None
    rp = [p["rounds"] for p in m["prs"] if p["closed"] and in_win(p, pw, "closed")]
    pr["rounds"] = statistics.mean(rp) if rp else None
    n_stuck = sum(1 for x in m["runs"] if in_win(x, w) and x["res"] == "stuck")
    tiles = [
        ("runs", "Runs", f'{cs["runs"]["value"]}', delta(cs["runs"]["value"], pr["runs"], None, str), f"{n_stuck} stuck"),
        ("prs", "Agent PRs merged", f'{cs["prs"]["value"]}', delta(cs["prs"]["value"], pr["prs"], True, str), cs["prs"]["head"].split(" · ", 1)[1]),
        ("ttm", "Median time to merge", fmt_dur(cs["ttm"]["value"]), delta(cs["ttm"]["value"], pr["ttm"], False, fmt_dur), cs["ttm"]["head"].split(" · ", 1)[-1]),
        ("cost", "Estimated cost", money(cs["cost"]["value"]), delta(cs["cost"]["value"], pr["cost"], False, money), (cs["cost"]["head"].split(" · ") + [""])[1]),
        ("rounds", "Rounds per Agent PR", f'{cs["rounds"]["value"]:.1f}', delta(cs["rounds"]["value"], pr["rounds"], False, lambda v: f"{v:.1f}"), cs["rounds"]["head"].split(" · ")[1]),
        ("deploys", "Deploys", f'{cs["deploys"]["value"]}', delta(cs["deploys"]["value"], pr["deploys"], True, str), f'{cs["deploys"]["inc"]} Incidents'),
    ]
    th = []
    for key, label, val, dl, note in tiles:
        on = " on" if key == focus else ""
        th.append(f'<a class="tile{on}" href="{qs(st, focus=key)}"><span class="tl2">{label}</span><span class="tv">{val}</span>'
                  f'{dl}<span class="tn m">{E(note)}</span>{sparkline(cs[key]["spark"])}</a>')
    sim = any(c["sim"] for c in cs.values())
    simtag = '<span class="sim">includes simulated days</span>' if sim else ""
    win = {"7d": "last 7 days", "30d": "last 30 days", "90d": "last 90 days", "all": "all time"}[st["window"]]
    body = [f'<div class="kh"><h2>{win}, against the {w["days"]} days before{simtag}</h2></div><div class="tiles">{"".join(th)}</div>',
            panel(wide, "wide"), repo_table(m, w)]
    return '<main class="perf">' + "".join(body) + "</main>"


def repo_table(m, w):
    repos = sorted({x["repo"] for x in m["runs"]} | {p["repo"] for p in m["prs"]})
    rows = []
    for r in repos:
        runs = [x for x in m["runs"] if x["repo"] == r and in_win(x, w)]
        prs = [p for p in m["prs"] if p["repo"] == r and p["merged"] and in_win(p, w, "merged")]
        app = pn.app_of("x/" + r)
        dep = [x for x in m["deploys"] if x["app"] == app and in_win(x, w)]
        inc = [x for x in m["incidents"] if x["app"] == app and in_win(x, w)]
        hrs = [(p["merged"] - p["created"]).total_seconds() / 3600 for p in prs]
        rows.append(dict(repo=r, runs=len(runs), stuck=sum(1 for x in runs if x["res"] == "stuck"), merged=len(prs),
                         ttm=statistics.median(hrs) if hrs else None, cost=sum(x["cost"] for x in runs),
                         rounds=statistics.mean([p["rounds"] for p in prs]) if prs else None,
                         deploys=sum(1 for x in dep if x["ok"]), failed=sum(1 for x in dep if not x["ok"]), inc=len(inc)))
    rows = [x for x in rows if x["runs"] or x["merged"]]
    rows.sort(key=lambda x: -x["runs"])
    mx = {k: max([x[k] or 0 for x in rows] + [1e-9]) for k in ("runs", "merged", "cost")}

    def bar(v, k, col):
        return (f'<span class="ib"><span class="ibv">{v if k != "cost" else money(v)}</span>'
                f'<i style="width:{(v or 0) / mx[k] * 100:.0f}%;background:{col}"></i></span>')
    trs = "".join(
        f'<tr><td class="rn"><i class="ln ln-app"></i>{E(x["repo"])}</td><td>{bar(x["runs"], "runs", "var(--rk2)")}</td>'
        f'<td class="r">{x["stuck"] or "–"}</td><td>{bar(x["merged"], "merged", "var(--pr)")}</td><td class="r">{fmt_dur(x["ttm"])}</td>'
        f'<td class="r">{"–" if x["rounds"] is None else format(x["rounds"], ".1f")}</td>'
        f'<td>{bar(x["cost"], "cost", "var(--rk3)")}</td><td class="r">{x["deploys"]}{" <span class=bad>· " + str(x["failed"]) + " failed</span>" if x["failed"] else ""}</td>'
        f'<td class="r">{x["inc"] or "–"}</td></tr>' for x in rows)
    return (f'<section class="pnl wide"><h2>By line</h2><table class="dep rtab"><tr><th>Repo</th><th>Runs</th><th class="r">Stuck</th>'
            f'<th>Merged</th><th class="r">Median to merge</th><th class="r">Rounds</th><th>Cost</th><th class="r">Deploys</th><th class="r">Incidents</th></tr>{trs}</table></section>')


# ---------------------------------------------------------------- variant C: journey times

def stages_of(p):
    """Hours in each stage: before implementing (filed → implement start), implementing (→ PR opened),
    in review (→ merged), to deploy (→ first deploy after the merge). None where the data doesn't say."""
    if not p["merged"]:
        return None
    s = {}
    start = p["impl_start"] or p["created"]
    s["before"] = max(0, (start - p["filed"]).total_seconds() / 3600) if p["filed"] else None
    s["impl"] = max(0, (p["created"] - p["impl_start"]).total_seconds() / 3600) if p["impl_start"] else None
    s["review"] = (p["merged"] - p["created"]).total_seconds() / 3600
    s["deploy"] = (p["deployed"] - p["merged"]).total_seconds() / 3600 if p["deployed"] else None
    return s


def segbar(parts, tall=False, total=None):
    """Segmented bar: parts [(name, colour, hours)]; widths are shares of the whole."""
    tot = total or sum(v for _, _, v in parts if v) or 1
    out, rows = [], []
    for name, col, v in parts:
        if not v:
            continue
        pct = v / tot * 100
        lab = f'<b>{pct:.0f}%</b>' if tall and pct >= 9 else ""
        out.append(f'<span class="sg" style="flex-basis:{pct:.2f}%;background:{col}">{lab}</span>')
        rows.append([fmt_dur(v), name, col])
    title = f"{fmt_dur(sum(v for _, _, v in parts if v))} in all"
    return f'<span class="seg2{" tall" if tall else ""}"{tipattr(title, rows)}>{"".join(out)}</span>'


def variant_c(m, w, st):
    prs = sorted([p for p in m["prs"] if p["merged"] and in_win(p, w, "merged")], key=lambda p: p["merged"], reverse=True)
    js = [(p, stages_of(p)) for p in prs]
    sums = {k: sum(s[k] or 0 for _, s in js) for k, _, _ in STAGES}
    leads = [sum(v or 0 for v in s.values()) for _, s in js]
    med = statistics.median(leads) if leads else None
    lg = legend([(n, c) for _, n, c in STAGES])
    sim = '<span class="sim">includes simulated days</span>' if any(p["sim"] for p in prs) else ""
    mk = {k: statistics.median([s[k] for _, s in js if s[k] is not None]) if any(s[k] is not None for _, s in js) else None for k, _, _ in STAGES}
    whole = segbar([(n, c, mk[k]) for k, n, c in STAGES], tall=True)
    tot = sum(sums.values()) or 1
    meds = f'of all hours, {sums["before"] / tot * 100:.0f}% were spent before implementing (the backlog), {sums["review"] / tot * 100:.0f}% in review'
    rows = []
    shown = js[: int(st.get("limit") or 20)]
    for p, s in shown:
        lead = sum(v or 0 for v in s.values())
        badge = pa.badge(p["okind"])
        partial = " partial" if s["before"] is None or s["impl"] is None else ""
        rows.append(
            f'<tr class="jr{" simr" if p["sim"] else ""}"><td>{badge}</td><td><a class="ref" href="{E(p["url"])}">{E(p["repo"])}#{p["number"]}</a>'
            f'<span class="ti">{E(p["title"][:70])}</span>{" <span class=sim>simulated</span>" if p["sim"] else ""}</td>'
            f'<td class="r m">{p["merged"].astimezone().strftime("%a %-d %b %H:%M")}</td>'
            f'<td class="r lead{partial}">{fmt_dur(lead)}</td>'
            f'<td class="jb">{segbar([(n, c, s[k]) for k, n, c in STAGES])}</td>'
            f'<td class="r m">{"×" + str(p["rounds"]) if p["rounds"] else ""}</td><td class="r m">{money(p["cost"]) if p["cost"] else ""}</td></tr>')
    more = (f'<a class="more2" href="{qs(st, limit=int(st.get("limit") or 20) + 20)}">Show 20 more journeys · {len(js) - len(shown)} older</a>'
            if len(js) > len(shown) else "")
    smalls = "".join(
        f'<section class="sm"><h3>{E(c["title"])}</h3><p class="hd">{E(c["head"])}</p>{c["svg"]}</section>'
        for c in (f(m, w, small=True) for f in (chart_runs, chart_cost, chart_deploys, chart_rounds)))
    return (f'<main class="jt"><section class="pnl wide"><h2>Where the time went{sim}</h2>'
            f'<p class="hd">{len(js)} Agent PRs merged · median lead time {fmt_dur(med)}, filed to deployed · {meds}</p>'
            f'<h3 class="sub">A typical journey (the median of each stage)</h3>{whole}{lg}</section>'
            f'<section class="pnl wide"><h2>Journeys, newest first</h2>'
            f'<table class="dep jt2"><tr><th>Kind</th><th>Agent PR</th><th class="r">Merged</th><th class="r">Lead time</th>'
            f'<th>Split</th><th class="r">Rounds</th><th class="r">Cost</th></tr>{"".join(rows)}</table>{more}</section>'
            f'<div class="smalls">{smalls}</div></main>')


VARIANTS = {"A": ("Chart wall", variant_a), "B": ("Line performance", variant_b), "C": ("Journey times", variant_c)}


# ---------------------------------------------------------------- page

def qs(st, **k):
    s = dict(variant=st["variant"], window=st["window"], repo=",".join(sorted(st["repo"])), sim="1" if st["sim"] else "",
             theme=st.get("theme") or "", focus=st.get("focus") or "", limit=st.get("limit") or "")
    s.update({a: (",".join(sorted(b)) if isinstance(b, set) else b) for a, b in k.items()})
    return "?" + urllib.parse.urlencode({a: b for a, b in s.items() if b not in ("", None)})


def toggle(s, v):
    return s ^ {v}


def filter_bar(st, m, w):
    wl = {"7d": "7 d", "30d": "30 d", "90d": "90 d", "all": "All"}
    wc = "".join(f'<a class="fw{" on" if k == st["window"] else ""}" href="{qs(st, window=k, limit="")}">{v}</a>' for k, v in wl.items())
    repos = sorted({x["repo"] for x in m["runs"]} | {p["repo"] for p in m["prs"]})
    rc = "".join(f'<a class="fr{" on" if r in st["repo"] else ""}" href="{qs(st, repo=toggle(st["repo"], r), limit="")}">{E(r)}</a>' for r in repos)
    clear = f'<a class="clr" href="{qs(st, repo=set())}">Clear filters</a>' if st["repo"] else ""
    rng = f'{w["start"].strftime("%-d %b")} – {(w["end"] - dt.timedelta(days=1)).strftime("%-d %b")} · by {w["grain"]}'
    return (f'<div class="fbar"><div class="frow"><span class="fl">Window</span><span class="fg seg">{wc}</span>'
            f'<span class="fl">Repo</span><span class="fg">{rc}</span>{clear}<span class="cnt m num">{rng}</span></div></div>')


CSS = """
:root{--rk1:#b5ecf3;--rk2:#5fcbdc;--rk3:#2a9bb4;--rk4:#1d6f8a;--st1:#a3aed2;--st2:#5fcbdc;--st3:#22b14c;--st4:#ffffff}
:root.light{--rk1:#5fc3d4;--rk2:#2a9bb4;--rk3:#177a92;--rk4:#0d5468;--st1:#4f5b86;--st2:#2a9bb4;--st3:#13893a;--st4:#0b1230}
@media (prefers-color-scheme:light){:root:not(.dark){--rk1:#5fc3d4;--rk2:#2a9bb4;--rk3:#177a92;--rk4:#0d5468;--st1:#4f5b86;--st2:#2a9bb4;--st3:#13893a;--st4:#0b1230}}
.pnl{padding:6px 0 18px;border-bottom:1px solid var(--rule);min-width:0}
.pnl h2{margin:14px 0 2px;display:flex;align-items:center;gap:10px}
.pnl .hd{margin:0 0 8px;font-size:15px}
.wall{display:grid;grid-template-columns:1fr 1fr;gap:0 56px;padding:0 36px 80px}
.ch{display:block;width:100%;max-width:820px;height:auto;overflow:visible}
.gl{stroke:var(--rule);stroke-width:1}.base{stroke:var(--track);stroke-width:1}
.ax{font:500 11px var(--f-body);fill:var(--muted);font-variant-numeric:tabular-nums}.ax.bd{fill:var(--ink);font-weight:600}
.ax.ln{font:600 11px var(--f-label);letter-spacing:.07em;text-transform:uppercase}
.vl{font:600 12px var(--f-body);fill:var(--ink)}
.rl{stroke:var(--muted);stroke-width:1.5;stroke-dasharray:6 4}.rlt{font:500 12px var(--f-body);fill:var(--muted)}
.col .bg{fill:transparent}.col.hov .bg,.col:focus .bg{fill:color-mix(in srgb,var(--ink) 6%,transparent)}
.col:focus,.dot:focus,.seg2:focus{outline:none}.col.hov path{filter:brightness(1.18)}
.mk-bad{fill:var(--bad);stroke:var(--ground);stroke-width:2}.mk-you{fill:var(--ground);stroke:var(--you);stroke-width:2.5}
.mk-inc{fill:var(--incident);stroke:var(--ground);stroke-width:2}
.dot .hit{fill:transparent}.dot .pt{fill:var(--pr);stroke:var(--ground);stroke-width:2}.dot.hov .pt,.dot:focus .pt{stroke:var(--ink)}
.lgd{display:flex;flex-wrap:wrap;gap:4px 16px;margin:0 0 6px;font-size:13px;color:var(--muted)}
.lgd span{display:inline-flex;align-items:center;gap:6px}.sw{display:inline-block;width:12px;height:12px;border-radius:3px}
.sw-bad{background:var(--bad);border-radius:50%;width:10px;height:10px}.sw-you{border:2.5px solid var(--you);border-radius:50%;width:10px;height:10px}
.sw-inc{background:var(--incident);transform:rotate(45deg);width:9px;height:9px;border-radius:1px}
.sw-ref{height:0;border-top:1.5px dashed var(--muted);border-radius:0;width:18px}
.tw{margin-top:6px}.tw summary{font:600 12px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--muted);cursor:pointer}
.dt{border-collapse:collapse;margin-top:6px;font-size:13px}.dt th,.dt td{padding:3px 14px 3px 0;text-align:left;border-bottom:1px solid var(--rule)}
.dt th{color:var(--muted);font-weight:500}
.tip{position:fixed;display:none;z-index:20;pointer-events:none;background:var(--panel);border:1px solid var(--track);border-radius:6px;
padding:8px 10px;font-size:13px;box-shadow:0 8px 24px rgba(0,0,0,.4);max-width:340px}
.tip .th{color:var(--muted);margin-bottom:4px}.tip .tr2{display:grid;grid-template-columns:14px auto 1fr;gap:8px;align-items:center}
.tip .tr2 i{height:2px;border-radius:1px}.tip b{font-weight:600;font-variant-numeric:tabular-nums}.tip span{color:var(--muted)}
/* B */
.perf{padding:0 36px 80px}.kh h2{margin:18px 0 10px;display:flex;gap:10px;align-items:center}
.tiles{display:grid;grid-template-columns:repeat(6,1fr);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule)}
.tile{display:flex;flex-direction:column;gap:2px;padding:12px 16px 8px;border-left:1px solid var(--rule);position:relative}
.tile:first-child{border-left:0;padding-left:0}.tile:hover{text-decoration:none;background:color-mix(in srgb,var(--ink) 4%,transparent)}
.tile.on{box-shadow:inset 0 -3px 0 var(--ink)}
.tl2{font:600 13px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--muted)}
.tv{font:600 34px/1.15 var(--f-body);font-variant-numeric:proportional-nums}
.dl{font-size:13px;font-weight:600}.tn{font-size:13px}
.spk{width:100%;height:34px;margin-top:4px}.sl2{fill:none;stroke:var(--track);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}.sd{fill:var(--ink)}
.pnl.wide .ch{max-width:1400px}
.rtab td{padding:8px 10px}.rn{white-space:nowrap}.rn .ln{display:inline-block;width:6px;height:16px;margin-right:10px;vertical-align:-3px}
.ib{display:grid;grid-template-columns:52px 1fr;align-items:center;gap:8px;min-width:150px}.ibv{text-align:right}
.ib i{display:block;height:8px;border-radius:0 4px 4px 0;min-width:1px}
/* C */
.jt{padding:0 36px 80px}
.seg2{display:flex;gap:2px;height:8px;width:100%;min-width:200px}.seg2 .sg{border-radius:4px;min-width:2px}
.seg2.tall{height:28px;margin:10px 0 10px}.seg2.tall .sg{display:flex;align-items:center;padding-left:8px;color:#0b1230;font-size:13px}
:root.light .seg2.tall .sg:first-child,:root.light .seg2.tall .sg:last-child{color:#fff}
.jt2 td{padding:7px 10px}.jb{width:34%}.lead.partial::after{content:"*";color:var(--muted)}
.simr td{opacity:.75}
.sub{font:600 13px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--muted);margin:14px 0 0}
.smalls{display:grid;grid-template-columns:repeat(4,1fr);gap:0 40px;border-bottom:1px solid var(--rule);padding-bottom:16px}
.sm h3{font:600 14px var(--f-label);letter-spacing:.07em;text-transform:uppercase;color:var(--muted);margin:16px 0 0}.sm .hd{margin:0 0 6px;font-size:13px}
.more2{display:inline-block;margin-top:10px;color:var(--muted);font-size:14px;text-decoration:underline;text-underline-offset:3px}
"""

JS = """
const tip=document.createElement('div');tip.className='tip';document.body.append(tip);
function clear(){document.querySelectorAll('.hov').forEach(e=>e.classList.remove('hov'))}
function show(el,x,y){const d=JSON.parse(el.dataset.tip);tip.replaceChildren();const h=document.createElement('div');h.className='th';h.textContent=d.t;tip.append(h);
for(const [v,l,c] of d.r){const r=document.createElement('div');r.className='tr2';const k=document.createElement('i');if(c&&c.startsWith('var'))k.style.background=c;
const b=document.createElement('b');b.textContent=v;const s=document.createElement('span');s.textContent=l;r.append(k,b,s);tip.append(r)}
tip.style.display='block';const R=tip.getBoundingClientRect();let L=x+14,T=y+14;if(L+R.width>innerWidth-8)L=x-R.width-14;if(T+R.height>innerHeight-8)T=y-R.height-14;
tip.style.left=L+'px';tip.style.top=T+'px';clear();el.classList.add('hov')}
document.addEventListener('pointermove',e=>{const el=e.target.closest('[data-tip]');if(el)show(el,e.clientX,e.clientY);else{tip.style.display='none';clear()}});
document.addEventListener('focusin',e=>{const el=e.target.closest('[data-tip]');if(el){const r=el.getBoundingClientRect();show(el,r.right,r.top)}});
document.addEventListener('focusout',()=>{tip.style.display='none';clear()});
"""


def page(d, st):
    m = filt(model(d, st["sim"]), st)
    w = window_of(st, m)
    name, fn = VARIANTS[st["variant"]]
    body = fn(m, w, st)
    keys = list(VARIANTS)
    i = keys.index(st["variant"])
    nav = (f'<nav class="tabs"><span class="mark"><svg viewBox="0 0 22 22"><path d="M2 11h18"/><circle cx="11" cy="11" r="4.5"/></svg>'
           f'Software factory</span><a href="#">Now</a><a href="#">Activity</a><a class="on" href="#">Metrics</a><a href="#">Report</a>'
           f'<span class="at">data from {pn.hm(d["collected"])} · {len(d["repos"])} repos + board</span></nav>')
    sw = (f'<div class="proto"><a href="{qs(st, variant=keys[i - 1], limit="")}" id="prev">←</a>'
          f'<b>{st["variant"]} · {name}</b><a href="{qs(st, variant=keys[(i + 1) % len(keys)], limit="")}" id="next">→</a>'
          f'<a class="{"on" if st["sim"] else ""}" href="{qs(st, sim="" if st["sim"] else "1")}">simulate 90 days</a></div>'
          '<script>addEventListener("keydown",e=>{if(e.target.closest("input,textarea,[contenteditable]"))return;'
          'if(e.key==="ArrowLeft")prev.click();if(e.key==="ArrowRight")next.click()})</script>')
    cls = {"light": "light", "dark": "dark"}.get(st.get("theme"), "")
    return (f'<!doctype html><html lang="en" class="{cls}"><head><meta charset="utf-8"><title>Metrics · Software factory</title>{pn.FONTS}'
            f'<style>{pn.CSS}{pa.CSS}{CSS}</style></head><body>{nav}{filter_bar(st, m, w)}{body}{sw}<script>{JS}</script></body></html>')


def state_of(path):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    g = lambda k, dflt="": (q.get(k) or [dflt])[0]  # noqa: E731
    v = g("variant", "A").upper()
    w = g("window", "30d")
    return dict(variant=v if v in VARIANTS else "A", window=w if w in WINDOWS else "30d",
                repo=set(filter(None, g("repo").split(","))), sim=bool(g("sim")), theme=g("theme"),
                focus=g("focus"), limit=g("limit"))


def main():
    args = sys.argv[1:]
    src = args[args.index("--data") + 1] if "--data" in args else pn.DATA_URL
    if "--dump" in args:  # --dump DIR "query" ...: write pages as static HTML, for screenshots
        out = args[args.index("--dump") + 1]
        d = pn.load(src)
        for n, qq in enumerate(args[args.index("--dump") + 2:]):
            with open(f"{out}/metrics-{n}.html", "w") as f:
                f.write(page(d, state_of("/?" + qq)))
        return

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if not self.path.startswith("/?") and self.path != "/":
                self.send_response(404)
                self.end_headers()
                return
            body = page(pn.load(src), state_of(self.path)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    print("PROTOTYPE: http://localhost:8603/?variant=A  (← → switch layout)")
    HTTPServer(("127.0.0.1", 8603), H).serve_forever()


if __name__ == "__main__":
    main()
