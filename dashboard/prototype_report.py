#!/usr/bin/env python3
"""PROTOTYPE, throw away: three layouts of the Report tab in the transit-diagram world.

Answers "The Report tab" (jprevc/software-factory#14). Not production code.
Builds on prototype_now.py ("Midnight enamel", the chosen direction of #10) and reuses its styles.

Run:  python3 dashboard/prototype_report.py     then open http://localhost:8604/?variant=A
      ?variant=A|B|C   A Notice board (audit beside a number board), B Week line (weeks as stations
                       over a timetable of numbers), C Follow-through (every audit promise and whether it moved)
      ?week=YYYY-MM-DD|now   the week shown; `now` is this week so far (factory numbers only)
      ?sim=1           add five simulated earlier weeks with simulated audit answers (labelled), to judge trends
      ?theme=dark|light
Data: http://bosgame:8600/data.json (or --data FILE): the latest Report, its audit's comment, and the Runs and
Agent PRs it is derived from. Nothing private is stored in this file; it is all read at run time.

The audit's answer is parsed here into the structured shape the Owner chose (#14): changed (with PR and the
number it targets), unexplained leads, and suggestions for your sessions, each with the number it should move.
"""

import collections
import datetime as dt
import json
import os
import re
import statistics
import subprocess
import sys
import urllib.parse
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prototype_now as pn  # noqa: E402

E = pn.E
VARIANTS = {"A": "Notice board", "B": "Week line", "C": "Follow-through"}

# The fixed vocabulary of numbers a Report records and an audit may target.
# key: (label, group, better, format)
METRICS = {
    "runs": ("Runs", "factory", None, "n"),
    "cost": ("Cost estimate", "factory", "down", "usd"),
    "merged": ("Agent PRs merged", "factory", "up", "n"),
    "median_hours_to_merge": ("PR to merge, median", "factory", "down", "h"),
    "incidents": ("Incidents filed", "factory", "down", "n"),
    "impl_no_result": ("Implement runs with no result", "factory", "down", "n"),
    "sessions": ("Sessions", "sessions", None, "n"),
    "input_tokens": ("Input tokens", "sessions", "down", "tok"),
    "cache_share": ("From cache", "sessions", "up", "pct"),
    "big_results": ("Tool results over 20k", "sessions", "down", "n"),
    "extra_reads": ("Repeated reads", "sessions", "down", "n"),
    "tool_errors": ("Failed tool calls", "sessions", "down", "n"),
    "compactions": ("Compactions", "sessions", "down", "n"),
}


def fmt(key, v):
    if v is None:
        return "–"
    f = METRICS[key][3]
    if f == "usd":
        return f"${v:,.2f}"
    if f == "h":
        return f"{v:.1f} h"
    if f == "pct":
        return f"{v:.0%}"
    if f == "tok":
        return f"{v / 1e6:.0f} M" if v >= 1e7 else f"{v / 1e6:.1f} M"
    return f"{v:,.0f}"


def day(s):
    return dt.date.fromisoformat(s[:10]).strftime("%-d %b")


# ---------------------------------------------------------------- weeks

SIM = [  # oldest first; numbers invented, labelled "simulated" wherever shown
    dict(runs=3, cost=0.62, merged=1, median_hours_to_merge=40.2, incidents=0, impl_no_result=1, sessions=21,
         input_tokens=150e6, cache_share=.951, big_results=22, extra_reads=8, tool_errors=30, compactions=6),
    dict(runs=5, cost=1.08, merged=2, median_hours_to_merge=31.5, incidents=1, impl_no_result=2, sessions=25,
         input_tokens=190e6, cache_share=.962, big_results=30, extra_reads=15, tool_errors=41, compactions=8),
    dict(runs=4, cost=0.91, merged=2, median_hours_to_merge=35.0, incidents=0, impl_no_result=1, sessions=18,
         input_tokens=140e6, cache_share=.958, big_results=19, extra_reads=6, tool_errors=25, compactions=4),
    dict(runs=7, cost=1.61, merged=4, median_hours_to_merge=27.8, incidents=2, impl_no_result=3, sessions=33,
         input_tokens=260e6, cache_share=.969, big_results=44, extra_reads=20, tool_errors=55, compactions=11),
    dict(runs=6, cost=1.22, merged=3, median_hours_to_merge=26.4, incidents=1, impl_no_result=2, sessions=27,
         input_tokens=240e6, cache_share=.963, big_results=41, extra_reads=17, tool_errors=52, compactions=10),
]
SIM_AUDITS = {
    0: dict(headline="Changed nothing: 3 runs is too few to judge.", changed=[], unexplained=[], suggestions=[]),
    1: dict(headline="Changed nothing: 5 runs, no explained lead.", changed=[],
            unexplained=[dict(lead="2 implement runs ended with no result", explain="how the session ended")],
            suggestions=[dict(what="Narrow WebFetch prompts", metric="big_results", frm=30, to=15)]),
    2: dict(headline="Changed nothing: thin week.", changed=[], unexplained=[], suggestions=[]),
    3: dict(headline="Changed triage to use quiet `gh` flags, because triage output filled its context.",
            changed=[dict(what="Triage reads `gh issue view` with `--json` fields only", metric="cost", frm=1.61, to=1.2,
                          pr="#", pr_state="merged")],
            unexplained=[dict(lead="2 Incidents in one week", explain="which app raised them")],
            suggestions=[dict(what="Read screenshots once, resized; grep CSS instead of reading it whole",
                              metric="extra_reads", frm=20, to=5),
                         dict(what="`/compact` when the topic changes", metric="compactions", frm=11, to=6)]),
    4: dict(headline="Changed steward to read only the failing job's log tail, because steward runs cost the most.",
            changed=[dict(what="Steward reads the failing CI job's last 80 lines", metric="cost", frm=1.22, to=0.9,
                          pr="#", pr_state="merged")],
            unexplained=[],
            suggestions=[dict(what="Ask WebFetch a narrow question, or fetch to a file and grep it",
                              metric="big_results", frm=41, to=15),
                         dict(what="`/compact` at a topic change", metric="compactions", frm=10, to=6)]),
}


def in_win(t, a, b):
    return bool(t) and a <= pn.t(t) < b


def factory_detail(d, a, b):
    runs = [m for m in d["metrics"] if in_win(m.get("finished"), a, b)]
    merged = [p for p in d["prs"] if in_win(p.get("merged"), a, b)]
    by_kind = []
    for kind in ("implement", "triage", "steward", "audit", "retro"):
        k = [m for m in runs if m.get("kind") == kind]
        if k:
            by_kind.append(dict(kind=kind, n=len(k), results=collections.Counter(m.get("result") or "none" for m in k),
                                cost=sum(m.get("cost_estimate_usd") or 0 for m in k),
                                minutes=statistics.median((m.get("duration_ms") or 0) / 60000 for m in k),
                                turns=statistics.median(m.get("turns") or 0 for m in k)))
    return dict(runs=runs, merged=merged, by_kind=by_kind,
                top=sorted(runs, key=lambda m: -(m.get("cost_estimate_usd") or 0))[:3])


def factory_totals(det):
    runs, merged = det["runs"], det["merged"]
    return dict(runs=len(runs), cost=round(sum(m.get("cost_estimate_usd") or 0 for m in runs), 2), merged=len(merged),
                median_hours_to_merge=round(statistics.median(
                    (pn.t(p["merged"]) - pn.t(p["created"])).total_seconds() / 3600 for p in merged), 1) if merged else None,
                impl_no_result=sum(1 for m in runs if m.get("kind") == "implement" and not m.get("result")))


METRIC_WORDS = [("20k", "big_results"), ("input token", "input_tokens"), ("repeated read", "extra_reads"),
                ("compaction", "compactions"), ("failed tool", "tool_errors"), ("cost", "cost")]


def audit_struct(text, pr_state):
    """The audit's comment, parsed into the structured answer factory-audit would write as audit.json."""
    lines = [ln.rstrip() for ln in text.splitlines()]
    out = dict(headline="", changed=[], unexplained=[], suggestions=[])
    pr = next((re.search(r"https://\S+", ln).group(0) for ln in lines if ln.startswith("PR:")), "")
    part = None
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if s.startswith("Changed:"):
            out["headline"] = s
            m = re.match(r"Changed: (.*?), because (.*)", s)
            what, why = (m.group(1), m.group(2)) if m else (s[9:], "")
            n = re.search(r"(\d+) of (\d+) implement runs ended", why)
            out["changed"].append(dict(what=what, detail="because " + why if why else "", metric="impl_no_result", frm=int(n.group(1)) if n else None,
                                       to=0, pr=pr, pr_state=pr_state))
        elif s.lower().startswith("unexplained"):
            part = "u"
        elif s.lower().startswith("your sessions"):
            part = "s"
        elif s.startswith("PR:"):
            part = None
        elif part == "u" and s.startswith("- "):
            lead, _, rest = s[2:].partition(": ")
            out["unexplained"].append(dict(lead=lead, explain=rest))
        elif part == "s" and re.match(r"\d+\. ", s):
            body = s.split(". ", 1)[1]
            metric = next((k for w, k in METRIC_WORDS if w in body.lower()), None)
            m = re.search(r"from (\d+)\D+?(\d+)", body.split("Should")[-1] if "Should" in body else body)
            depth, cut = 0, -1
            for i, ch in enumerate(body):
                depth += {"(": 1, ")": -1}.get(ch, 0)
                if ch == ":" and depth == 0:
                    cut = i
                    break
            head, rest = (body[:cut], body[cut + 2:]) if cut >= 0 else (body, "")
            out["suggestions"].append(dict(what=head, detail=rest, metric=metric,
                                           frm=int(m.group(1)) if m else None, to=int(m.group(2)) if m else None))
    nc, ns = len(out["changed"]), len(out["suggestions"])
    out["headline"] = (f"Changed {nc} thing{'s' * (nc != 1)} in the factory" if nc else "Changed nothing in the factory") + (
        f", and suggests {ns} for your sessions." if ns else ".")
    return out


@lru_cache(maxsize=8)
def pr_state(url):
    if not url:
        return ""
    try:
        r = subprocess.run(["gh", "pr", "view", url, "--json", "state"], capture_output=True, text=True, timeout=10)
        return json.loads(r.stdout)["state"].lower()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return ""


def weeks_of(d, sim):
    r = d["report"]
    start = pn.t(r["week"] + "T00:00:00+00:00")
    filed = pn.t(r["filed"])
    det = factory_detail(d, start, filed)
    f = dict(r["factory"], impl_no_result=factory_totals(det)["impl_no_result"])
    s = dict(r["sessions"], **{k: r["detail"].get(k) for k in ("extra_reads", "tool_errors", "cache_share")})
    audit = r.get("audit")
    pr = re.search(r"PR: (https://\S+)", audit["text"]).group(1) if audit and "PR:" in audit["text"] else ""
    real = dict(week=r["week"], filed=r["filed"], url=r["url"], issue=r["issue"], nums={**f, **s}, detail=r["detail"],
                fdet=det, audit=audit_struct(audit["text"], pr_state(pr)) if audit else None,
                audit_url=audit["url"] if audit else "", audit_at=audit["at"] if audit else "", sim=False)
    weeks = []
    if sim:
        for i, nums in enumerate(SIM):
            w = (start - dt.timedelta(days=7 * (len(SIM) - i))).date().isoformat()
            weeks.append(dict(week=w, filed=w, url="#", issue=None, nums=dict(nums), detail={}, fdet=None,
                              audit=SIM_AUDITS[i], audit_url="#", audit_at="", sim=True))
    weeks.append(real)
    now_det = factory_detail(d, filed, pn.now() + dt.timedelta(minutes=1))
    weeks.append(dict(week="now", filed="", url="", issue=None, nums=factory_totals(now_det) | dict(
        incidents=sum(1 for i in d["issues"] if i.get("board") and in_win(i.get("created"), filed, pn.now()))),
        detail={}, fdet=now_det, audit=None, sim=False, sofar=True, since=r["filed"]))
    return weeks


def verdict(prom, later, key, cur=None):
    """How a targeted number moved by the next Report: met, moved, not moved, worse, or due."""
    if prom.get("frm") is None and cur and key:
        prom["frm"] = cur["nums"].get(key)
    if prom.get("frm") is None or key is None:
        return "due", "Not measurable"
    if later is None or later["nums"].get(key) is None:
        return "due", "Judged in the next Report"
    v, frm, to = later["nums"][key], prom["frm"], prom.get("to")
    down = METRICS[key][2] != "up"
    better = v < frm if down else v > frm
    if to is not None and (v <= to if down else v >= to):
        return "met", f"Met: {fmt(key, frm)} → {fmt(key, v)}"
    if better:
        return "moved", f"Moved: {fmt(key, frm)} → {fmt(key, v)}" + (f", target {fmt(key, to)}" if to is not None else "")
    if v == frm:
        return "flat", f"Not moved: still {fmt(key, v)}"
    return "worse", f"Worse: {fmt(key, frm)} → {fmt(key, v)}"


# ---------------------------------------------------------------- shared pieces

def qs(st, **over):
    q = {"variant": st["variant"], "week": st["week"], "sim": "1" if st["sim"] else "", "theme": st["theme"], **over}
    return "?" + urllib.parse.urlencode({k: v for k, v in q.items() if v})


def label_of(w):
    return "This week so far" if w.get("sofar") else f"Week from {day(w['week'])}"


def delta(key, cur, prev):
    if cur is None or prev is None:
        return '<span class="dl m">no earlier week</span>'
    diff = cur - prev
    if abs(diff) < 1e-9:
        return '<span class="dl m">same</span>'
    better = METRICS[key][2]
    sign = "+" if diff > 0 else "−"
    if METRICS[key][3] == "pct":
        txt = f"{sign}{abs(diff) * 100:.1f} pt"
    elif METRICS[key][3] == "usd":
        txt = f"{sign}${abs(diff):.2f}"
    elif METRICS[key][3] == "tok":
        txt = f"{sign}{abs(diff) / 1e6:.0f} M"
    elif METRICS[key][3] == "h":
        txt = f"{sign}{abs(diff):.1f} h"
    else:
        txt = f"{sign}{abs(diff):.0f}"
    if not better:
        return f'<span class="dl m">{txt}</span>'
    good = (diff < 0) == (better == "down")
    return f'<span class="dl {"good" if good else "bad"}">{txt} <i>{"better" if good else "worse"}</i></span>'


def strip(weeks, key, sel):
    """Week bars for one number: earlier weeks in track colour, the shown week in ink, so far dashed."""
    ws = [w for w in weeks if w["nums"].get(key) is not None and not w.get("sofar")]
    if len(ws) < 2:
        return ""
    top = max(w["nums"][key] for w in ws) or 1
    bw, gap, h = 8, 4, 24
    bars = []
    for i, w in enumerate(ws):
        v = w["nums"][key]
        bh = max(2, round(v / top * (h - 2)))
        x = i * (bw + gap)
        cls = "on" if w is sel else "so" if w.get("sofar") else ""
        bars.append(f'<g><title>{E(label_of(w))}: {fmt(key, v)}{" (simulated)" if w["sim"] else ""}</title>'
                    f'<rect class="b {cls}" x="{x}" y="{h - bh}" width="{bw}" height="{bh}" rx="2"/></g>')
    wd = len(ws) * (bw + gap) - gap
    return f'<svg class="wk" width="{wd}" height="{h}" viewBox="0 0 {wd} {h}" role="img" aria-label="{E(METRICS[key][0])} by week">{"".join(bars)}</svg>'


def prev_of(weeks, w):
    i = weeks.index(w)
    return next((x for x in reversed(weeks[:i]) if not x.get("sofar")), None) if i else None


def next_of(weeks, w):
    i = weeks.index(w)
    nxt = weeks[i + 1] if i + 1 < len(weeks) else None
    return None if nxt is None or nxt.get("sofar") else nxt


def code(s):
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", E(s))


PLATE = {"met": "good", "moved": "good", "flat": "", "worse": "bad", "due": "due"}


def vplate(v, text):
    return f'<span class="vp v-{PLATE[v]}">{E(text)}</span>'


def pr_link(c):
    if not c.get("pr"):
        return ""
    state = c.get("pr_state") or ""
    word = {"merged": "merged", "closed": "closed unmerged", "open": "open"}.get(state, "")
    if c["pr"] == "#":
        return f'<span class="prl">{pn.badge("pr")} <span class="m">simulated PR · {word}</span></span>'
    n = c["pr"].rstrip("/").split("/")[-1]
    return (f'<a class="prl" href="{E(c["pr"])}">{pn.badge("pr")} <span class="ref">software-factory#{n}</span></a>'
            f'<span class="m">{word}</span>')


def notice(weeks, w, compact=False):
    """The audit's answer, structured."""
    if w.get("sofar"):
        return ('<p class="empty">The week is not over. Your sessions, the audit and its answer come with '
                'Monday\'s Report; until then this shows the factory\'s own numbers as they stand.</p>')
    a = w["audit"]
    if not a:
        return '<p class="empty">No answer from the audit yet.</p>'
    nxt = next_of(weeks, w)
    out = [f'<p class="hl">{code(a["headline"])}{pn.simtag(w)}</p>']
    if a["changed"]:
        out.append('<h3>Changed</h3><ul class="pl">')
        for c in a["changed"]:
            v, t = verdict(c, nxt, c.get("metric"), w)
            tgt = (f'<span class="tg">targets {E(METRICS[c["metric"]][0].lower())} {fmt(c["metric"], c["frm"])}'
                   f'{" → " + fmt(c["metric"], c["to"]) if c.get("to") is not None else ""}</span>' if c.get("metric") and c.get("frm") is not None else "")
            cd = f'<span class="m dt2">{code(c["detail"])}</span>' if c.get("detail") else ""
            out.append(f'<li><span class="pt">{code(c["what"])}{cd}</span>'
                       f'<span class="pm">{pr_link(c)}{tgt}{vplate(v, t)}</span></li>')
        out.append("</ul>")
    if a["suggestions"]:
        out.append('<h3>For your sessions</h3><ul class="pl">')
        for s in a["suggestions"]:
            v, t = verdict(s, nxt, s.get("metric"), w)
            tgt = (f'<span class="tg">{E(METRICS[s["metric"]][0].lower())} {fmt(s["metric"], s["frm"])}'
                   f'{" → " + fmt(s["metric"], s["to"]) if s.get("to") is not None else ""}</span>' if s.get("metric") and s.get("frm") is not None else "")
            det = f'<span class="m dt2">{code(s["detail"])}</span>' if s.get("detail") and not compact else ""
            out.append(f'<li><span class="pt">{code(s["what"])}{det}</span><span class="pm">{tgt}{vplate(v, t)}</span></li>')
        out.append("</ul>")
    if a["unexplained"]:
        out.append('<h3>Unexplained</h3><ul class="ul">')
        out += [f'<li>{code(u["lead"])}<span class="m"> · {code(u["explain"])}</span></li>' for u in a["unexplained"]]
        out.append("</ul>")
    if w.get("audit_at"):
        out.append(f'<p class="foot m">Answered {E(day(w["audit_at"]))} · <a href="{E(w["audit_url"])}">the answer on the Board</a></p>')
    return "".join(out)


def board_rows(weeks, w, group):
    prev = prev_of(weeks, w)
    rows = []
    for key, (label, g, _, _) in METRICS.items():
        if g != group or w["nums"].get(key) is None:
            continue
        rows.append(f'<tr><th scope="row">{E(label)}</th><td class="v">{fmt(key, w["nums"][key])}</td>'
                    f'<td>{delta(key, w["nums"][key], prev["nums"].get(key) if prev else None)}</td>'
                    f'<td class="sp">{strip(weeks, key, w)}</td></tr>')
    return "".join(rows)


def week_picker(st, weeks, w):
    i = weeks.index(w)
    prv = weeks[i - 1] if i else None
    nxt = weeks[i + 1] if i + 1 < len(weeks) else None
    a = (lambda x, t, cls: f'<a class="{cls}" href="{qs(st, week=x["week"])}">{t}</a>' if x else f'<span class="{cls} off">{t}</span>')
    chips = "".join(f'<a class="wc{" on" if x is w else ""}{" so" if x.get("sofar") else ""}" href="{qs(st, week=x["week"])}">'
                    f'{"So far" if x.get("sofar") else day(x["week"])}{"*" if x["sim"] else ""}</a>' for x in weeks)
    return (f'<div class="wp">{a(prv, "← Earlier", "wa")}<span class="wcs">{chips}</span>{a(nxt, "Later →", "wa")}'
            f'{"<span class=m>* simulated</span>" if st["sim"] else ""}</div>')


def links(w):
    if w.get("sofar"):
        return f'<p class="foot m">Since the last Report was filed, {E(day(w["since"]))} {E(pn.hm(w["since"]))}.</p>'
    if w["sim"]:
        return '<p class="foot m">A simulated week: totals and the audit\'s answer only.</p>'
    return (f'<p class="foot m"><a href="{E(w["url"])}">{pn.badge("report")} The Report on the Board, '
            f'factory-board#{w["issue"]}</a> · filed {E(day(w["filed"]))} {E(pn.hm(w["filed"]))}</p>')


RES_TONE = {"pr": "good", "fix": "good", "done": "good", "pushed": "good", "ready": "good", "replied": "good",
            "stuck": "bad", "human": "you", "needs-info": "you", "none": ""}


def details(w):
    """Below the first viewport: the evidence. Same in every variant."""
    out = []
    det = w.get("fdet")
    if det and det["by_kind"]:
        rows = "".join(
            f'<tr><td class="k">{E(k["kind"])}</td><td class="n">{k["n"]}</td><td>'
            + " ".join(f'<span class="res t-{RES_TONE.get(r, "")}">{E(r)} {n}</span>' for r, n in k["results"].most_common())
            + f'</td><td class="n">${k["cost"]:.2f}</td><td class="n">{k["minutes"]:.1f} min</td><td class="n">{k["turns"]:.0f}</td></tr>'
            for k in det["by_kind"])
        out.append('<section><h2>Factory runs by kind</h2><table class="dt"><thead><tr><th>Kind</th><th class="n">Runs</th>'
                   f'<th>Results</th><th class="n">Cost</th><th class="n">Median time</th><th class="n">Median turns</th></tr></thead><tbody>{rows}</tbody></table></section>')
        top = "".join(
            f'<tr><td><a href="{E(m["run"])}">{E(pn.short(m["repo"]))}#{m["issue"]}</a></td><td class="k">{E(m["kind"])}</td>'
            f'<td><span class="res t-{RES_TONE.get(m.get("result") or "none", "")}">{E(m.get("result") or "none")}</span></td>'
            f'<td class="n">${m.get("cost_estimate_usd") or 0:.2f}</td><td class="n">{m.get("turns")}</td>'
            f'<td class="m">{E(", ".join(f"{k} {v}" for k, v in sorted((m.get("tools") or {}).items(), key=lambda x: -x[1])[:4]))}</td></tr>'
            for m in det["top"])
        out.append('<section><h2>The most expensive runs</h2><table class="dt"><thead><tr><th>Run</th><th>Kind</th><th>Result</th>'
                   f'<th class="n">Cost</th><th class="n">Turns</th><th>Tools</th></tr></thead><tbody>{top}</tbody></table></section>')
    if det and det["merged"]:
        rows = "".join(
            f'<li>{pn.badge("pr", False)}<a class="ref" href="{E(p["url"])}">{E(pn.short(p["repo"]))}#{p["number"]}</a>'
            f'<span class="ti">{E(p["title"])}</span><span class="m num">'
            f'{(pn.t(p["merged"]) - pn.t(p["created"])).total_seconds() / 3600:.0f} h · {p.get("steward_rounds", 0)} rounds</span></li>'
            for p in sorted(det["merged"], key=lambda p: p["merged"], reverse=True))
        out.append(f'<section><h2>Agent PRs merged · {len(det["merged"])}</h2><ul class="mg">{rows}</ul></section>')
    d2 = w.get("detail") or {}
    if d2.get("big"):
        rows = "".join(f'<tr><td><code>{E(t)}</code></td><td class="n">{n}</td><td class="n">{E(c)}</td></tr>' for t, n, c in d2["big"])
        lg = "".join(f'<li><span>{E(p)} <span class="m">on {E(h)}</span></span><span class="m num">{s / 1e6:.0f} M input · {r} requests · {c} compactions</span></li>'
                     for p, h, s, r, c in d2.get("largest", []))
        out.append('<section class="two"><div><h2>Waste suspects in your sessions</h2>'
                   '<table class="dt"><thead><tr><th>Tool results over 20k chars from</th><th class="n">Times</th><th class="n">Chars</th></tr></thead>'
                   f'<tbody>{rows}</tbody></table><p class="m">{d2.get("extra_reads", 0)} repeated reads · {d2.get("tool_errors", 0)} failed tool calls, '
                   f'{d2.get("denials", 0)} of them denied</p></div><div><h2>Your largest sessions</h2><ul class="lg2">{lg}</ul></div></section>')
    return "".join(out)


# ---------------------------------------------------------------- A: notice beside a number board

def variant_a(st, weeks, w):
    board = (f'<table class="nb"><tbody><tr class="gh"><th colspan="4">Factory</th></tr>{board_rows(weeks, w, "factory")}'
             + (f'<tr class="gh"><th colspan="4">Your sessions</th></tr>{board_rows(weeks, w, "sessions")}' if not w.get("sofar") else "")
             + '</tbody></table>')
    return (f'<div class="ahead"><h1>{E(label_of(w))}{pn.simtag(w)}</h1>{week_picker(st, weeks, w)}</div>'
            f'<div class="va3"><div class="nt"><h2>What the audit says</h2>{notice(weeks, w)}</div>'
            f'<div><h2>Numbers · against the week before</h2>{board}</div></div>{links(w)}<div class="more">{details(w)}</div>')


# ---------------------------------------------------------------- B: weeks as stations over a timetable

LINE_KEYS = ["runs", "cost", "merged", "median_hours_to_merge", "big_results", "input_tokens"]


def variant_b(st, weeks, w):
    cols = len(weeks)
    head = "".join(
        f'<a class="wl{" on" if x is w else ""}{" so" if x.get("sofar") else ""}" href="{qs(st, week=x["week"])}">'
        f'{"So far" if x.get("sofar") else day(x["week"])}{"<i>sim</i>" if x["sim"] else ""}</a>' for x in weeks)
    stops = "".join(f'<a class="ws{" on" if x is w else ""}{" so" if x.get("sofar") else ""}" href="{qs(st, week=x["week"])}" '
                    f'aria-label="{E(label_of(x))}"><i></i></a>' for x in weeks)
    rows = ""
    for key in LINE_KEYS:
        cells = "".join(f'<span class="wn{" on" if x is w else ""}">{fmt(key, x["nums"].get(key))}</span>' for x in weeks)
        rows += f'<span class="rl">{E(METRICS[key][0])}</span>{cells}'
    band = (f'<div class="tt" style="--c:{cols}"><span class="rl"></span>{head}<span class="rl"></span>'
            f'<div class="trk2" style="grid-column:2/span {cols}">{stops}</div>{rows}</div>')
    prev = prev_of(weeks, w)
    vs = "".join(
        f'<li><span>{E(METRICS[k][0])}</span><span class="v">{fmt(k, w["nums"].get(k))}</span>'
        f'{delta(k, w["nums"].get(k), prev["nums"].get(k) if prev else None)}</li>'
        for k in METRICS if w["nums"].get(k) is not None)
    return (f'<div class="mapband bb">{band}</div>'
            f'<div class="vb3"><div class="nt"><h1>{E(label_of(w))}{pn.simtag(w)}</h1>{notice(weeks, w)}</div>'
            f'<aside><h2>Against the week before</h2><ul class="vs">{vs}</ul></aside></div>{links(w)}<div class="more">{details(w)}</div>')


# ---------------------------------------------------------------- C: every promise and whether it moved

def variant_c(st, weeks, w):
    census = " ".join(
        f'<span><b>{fmt(k, w["nums"][k])}</b> {E(METRICS[k][0].lower())}</span><i class="sep"></i>'
        for k in ("runs", "cost", "merged", "median_hours_to_merge", "sessions", "input_tokens", "big_results")
        if w["nums"].get(k) is not None)
    rows = []
    real = [x for x in weeks if not x.get("sofar")]
    for x in reversed(real):
        if not x["audit"]:
            continue
        nxt = next_of(weeks, x)
        for kind, items in (("Changed", x["audit"]["changed"]), ("For you", x["audit"]["suggestions"])):
            for p in items:
                v, t = verdict(p, nxt, p.get("metric"), x)
                rows.append(
                    f'<tr class="{"on" if x is w else ""}"><td class="m"><a href="{qs(st, week=x["week"])}">{day(x["week"])}</a>'
                    f'{"<span class=sim>sim</span>" if x["sim"] else ""}</td><td class="kd">{kind}</td>'
                    f'<td>{code(p["what"])}{"<br>" + pr_link(p) if p.get("pr") else ""}</td>'
                    f'<td class="m">{E(METRICS[p["metric"]][0]) if p.get("metric") else "–"}</td>'
                    f'<td>{vplate(v, t)}</td></tr>')
        if not x["audit"]["changed"] and not x["audit"]["suggestions"]:
            rows.append(f'<tr class="{"on" if x is w else ""}"><td class="m"><a href="{qs(st, week=x["week"])}">{day(x["week"])}</a>'
                        f'{"<span class=sim>sim</span>" if x["sim"] else ""}</td><td class="kd">Nothing</td>'
                        f'<td class="m" colspan="3">{code(x["audit"]["headline"])}</td></tr>')
    ledger = ('<table class="ld"><thead><tr><th>Week</th><th>Kind</th><th>What the audit did or asked</th><th>Number</th>'
              f'<th>By the next Report</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')
    unexp = ""
    if w.get("audit") and w["audit"]["unexplained"]:
        unexp = ('<h2>Still unexplained</h2><ul class="ul">'
                 + "".join(f'<li>{code(u["lead"])}<span class="m"> · {code(u["explain"])}</span></li>' for u in w["audit"]["unexplained"])
                 + "</ul>")
    return (f'<div class="ahead"><h1>{E(label_of(w))}{pn.simtag(w)}</h1>{week_picker(st, weeks, w)}</div>'
            f'<p class="census">{census}</p>'
            f'<div class="vc3"><h2>Did it work? Every change and suggestion, judged by the next Report</h2>{ledger}{unexp}'
            # Chosen (#14): A's number board under the ledger
            f'<h2>Numbers · against the week before</h2><div class="cb">'
            f'<table class="nb"><tbody><tr class="gh"><th colspan="4">Factory</th></tr>{board_rows(weeks, w, "factory")}</tbody></table>'
            + (f'<table class="nb"><tbody><tr class="gh"><th colspan="4">Your sessions</th></tr>{board_rows(weeks, w, "sessions")}</tbody></table>'
               if not w.get("sofar") else "")
            + f'</div></div>{links(w)}<div class="more">{details(w)}</div>')


CSS = """
:root{--sim-c:var(--muted)}
.ahead{display:flex;align-items:center;gap:24px;flex-wrap:wrap;padding:16px 36px 10px;border-bottom:1px solid var(--rule)}
h1{font-size:22px;font-weight:600;margin:0;color:var(--ink)}
h3{font:600 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);margin:16px 0 4px}
.wp{display:flex;align-items:center;gap:10px;margin-left:auto}
.wa{font:600 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase}.wa.off{color:var(--track)}
.wcs{display:inline-flex}.wc{height:26px;padding:0 10px;display:inline-flex;align-items:center;border:1px solid var(--rule);margin-left:-1px;font-size:13px;color:var(--muted)}
.wc:first-child{border-radius:13px 0 0 13px}.wc:last-child{border-radius:0 13px 13px 0}
.wc.on,.wc.on:hover{background:var(--ink);color:var(--ground);border-color:var(--ink)}.wc.so{border-style:dashed}.wc:hover{text-decoration:none;color:var(--ink)}
.va3{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,560px);gap:0 48px;padding:0 36px}
.va3>div:last-child{border-left:1px solid var(--rule);padding-left:32px}
.hl{font-size:18px;line-height:1.4;margin:4px 0 4px;max-width:68ch}
code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace;background:color-mix(in srgb,var(--panel) 80%,var(--rule));padding:0 4px;border-radius:3px}
.pl{list-style:none;margin:0;padding:0}.pl li{display:flex;flex-direction:column;gap:4px;padding:8px 0;border-bottom:1px solid var(--rule)}
.pt{max-width:70ch}.dt2{display:block;margin-top:2px}.pm{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}
.tg{font-size:13px;color:var(--muted)}
.vp{font:600 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;padding:1px 7px;border-radius:3px;border:1px solid var(--rule);color:var(--muted);white-space:nowrap}
.vp.v-good{color:var(--good);border-color:color-mix(in srgb,var(--good) 55%,transparent)}.vp.v-bad{color:var(--bad);border-color:var(--bad)}
.vp.v-due{border-style:dashed}
.prl{display:inline-flex;align-items:center}.prl .ref{margin:0 6px 0 6px}
.ul{margin:0;padding-left:18px}.ul li{padding:3px 0;max-width:80ch}
.foot{padding:4px 36px 0}.nt .foot{padding:8px 0 0}
.foot .kb{margin-right:6px}
/* number board */
.nb{border-collapse:collapse;width:100%}
.nb th{text-align:left;font:500 14px var(--f-body);text-transform:none;letter-spacing:0;color:var(--ink);padding:5px 12px 5px 0;white-space:nowrap}
.nb td{padding:5px 12px 5px 0;border-bottom:1px solid var(--rule)}.nb th[scope=row]{border-bottom:1px solid var(--rule)}
.nb .gh th{font:600 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);padding:14px 0 4px;border-bottom:1px solid var(--rule)}
.nb .v{font-weight:600;font-size:17px;text-align:right}.nb .sp{text-align:right;padding-right:0;width:1%}
.dl{font-size:13px;white-space:nowrap}.dl.good{color:var(--good)}.dl.bad{color:var(--bad)}.dl i{font-style:normal;opacity:.85}
.wk{display:inline-block;vertical-align:middle}.wk .b{fill:var(--track)}.wk .b.on{fill:var(--ink)}
.wk .b.so{fill:none;stroke:var(--muted);stroke-width:1;stroke-dasharray:2 2}
/* B */
.bb{padding:12px 36px 14px;overflow-x:auto}
.tt{display:grid;grid-template-columns:200px repeat(var(--c),minmax(96px,1fr));align-items:center;row-gap:2px}
.tt .rl{font:500 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted)}
.wl{text-align:center;font:600 14px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);padding-bottom:2px}
.wl i{display:block;font:11px var(--f-body);text-transform:none;letter-spacing:0;font-style:normal}
.wl.on{color:var(--ink)}.wl:hover{color:var(--ink);text-decoration:none}
.trk2{display:grid;grid-template-columns:repeat(var(--c),1fr);position:relative;height:30px;align-items:center;margin-bottom:6px}
.trk2::before{content:"";position:absolute;left:calc(50% / var(--c));right:calc(50% / var(--c));height:var(--tw);background:var(--track);border-radius:5px}
.ws{display:flex;justify-content:center;position:relative;z-index:1}
.ws i{width:18px;height:18px;border-radius:50%;background:var(--ground);border:3px solid var(--ink)}
.ws.on i{width:26px;height:26px;background:var(--ink);box-shadow:0 0 0 4px var(--panel)}
.ws.so i{border-style:dashed;border-color:var(--muted)}
.ws:hover i{background:var(--muted)}
.wn{text-align:center;color:var(--muted);font-size:14px;padding:3px 0;border-top:1px solid var(--rule)}.wn.on{color:var(--ink);font-weight:600;font-size:15px}
.tt>.rl:nth-of-type(n+3){border-top:1px solid var(--rule);padding:3px 0}
.vb3{display:grid;grid-template-columns:minmax(0,1fr) 400px;gap:0 40px;padding:16px 36px 0}
.vb3 h1{margin-bottom:6px}
.vs{list-style:none;margin:0;padding:0}.vs li{display:grid;grid-template-columns:1fr auto 120px;gap:12px;padding:5px 0;border-bottom:1px solid var(--rule);font-size:14px;align-items:baseline}
.vs .v{font-weight:600;text-align:right}.vs .dl{text-align:right}
/* C */
.census{margin:0;padding:14px 36px;font:500 18px var(--f-body);border-bottom:1px solid var(--rule);display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 14px}
.census b{font-weight:600}.census .sep{width:5px;height:5px;border-radius:50%;background:var(--track);align-self:center}.census .sep:last-child{display:none}
.vc3{padding:0 36px}.cb{display:grid;grid-template-columns:1fr 1fr;gap:0 48px}
.ld{border-collapse:collapse;width:100%}.ld th{font:500 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);text-align:left;padding:6px 14px 6px 0;border-bottom:1px solid var(--rule)}
.ld td{padding:9px 14px 9px 0;border-bottom:1px solid var(--rule);vertical-align:baseline}
.ld tr.on td{background:color-mix(in srgb,var(--panel) 85%,transparent)}.ld tr.on td:first-child{font-weight:600;color:var(--ink)}
.ld .kd{font:600 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;white-space:nowrap}
/* details */
.more{padding:8px 36px 90px}
.more section{margin-top:22px}.more .two{display:grid;grid-template-columns:1fr 1fr;gap:40px}
table.dt{border-collapse:collapse;width:100%;font-size:14px}.dt th{font:500 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);text-align:left;padding:5px 12px 5px 0;border-bottom:1px solid var(--rule)}
.dt td{padding:6px 12px 6px 0;border-bottom:1px solid var(--rule)}.dt .n{text-align:right}.dt .k{font:600 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase}
.res{font:600 11px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;padding:1px 6px;border-radius:3px;border:1px solid var(--rule);margin-right:4px;white-space:nowrap}
.res.t-good{color:var(--good);border-color:color-mix(in srgb,var(--good) 50%,transparent)}.res.t-bad{color:var(--bad);border-color:var(--bad)}.res.t-you{background:var(--you);color:var(--ground);border-color:var(--you)}
.mg,.lg2{list-style:none;margin:0;padding:0}.mg li{display:grid;grid-template-columns:auto auto 1fr auto;align-items:baseline;gap:0;padding:6px 0;border-bottom:1px solid var(--rule);font-size:14px}
.mg .kb{padding:0 3px}.lg2 li{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid var(--rule);font-size:14px}
"""


def page(d, st):
    weeks = weeks_of(d, st["sim"])
    filed = [x for x in weeks if not x.get("sofar")]
    w = next((x for x in weeks if x["week"] == st["week"]), filed[-1])
    body = {"A": variant_a, "B": variant_b, "C": variant_c}[st["variant"]](st, weeks, w)
    nav = (f'<nav class="tabs"><span class="mark"><svg viewBox="0 0 22 22"><path d="M2 11h18"/><circle cx="11" cy="11" r="4.5"/></svg>'
           f'Software factory</span><a href="#">Now</a><a href="#">Activity</a><a href="#">Metrics</a><a class="on" href="#">Report</a>'
           f'<span class="at">data from {pn.hm(d["collected"])} · {len(d["repos"])} repos + board</span></nav>')
    keys = list(VARIANTS)
    i = keys.index(st["variant"])
    sw = (f'<div class="proto"><a href="{qs(st, variant=keys[i - 1])}" id="prev">←</a>'
          f'<b>{st["variant"]} · {VARIANTS[st["variant"]]}</b><a href="{qs(st, variant=keys[(i + 1) % 3])}" id="next">→</a>'
          f'<a class="{"on" if st["sim"] else ""}" href="{qs(st, sim="" if st["sim"] else "1", week="")}">simulate 5 earlier weeks</a></div>'
          '<script>addEventListener("keydown",e=>{if(e.target.closest("input,textarea,[contenteditable]"))return;'
          'if(e.key==="ArrowLeft")prev.click();if(e.key==="ArrowRight")next.click()})</script>')
    cls = {"light": "light", "dark": "dark"}.get(st["theme"], "")
    return (f'<!doctype html><html lang="en" class="{cls}"><head><meta charset="utf-8"><title>Software factory · Report</title>{pn.FONTS}'
            f'<style>{pn.CSS}{CSS}</style></head><body>{nav}<main>{body}</main>{sw}</body></html>')


def state_of(path):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    g = lambda k, dflt="": (q.get(k) or [dflt])[0]  # noqa: E731
    v = g("variant", "A").upper()
    return dict(variant=v if v in VARIANTS else "A", week=g("week"), sim=bool(g("sim")), theme=g("theme"))


def main():
    args = sys.argv[1:]
    src = args[args.index("--data") + 1] if "--data" in args else pn.DATA_URL
    if "--dump" in args:  # --dump DIR "query" ...: static pages, for screenshots
        out = args[args.index("--dump") + 1]
        d = pn.load(src)
        for n, qq in enumerate(args[args.index("--dump") + 2:]):
            with open(f"{out}/report-{n}.html", "w") as f:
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

    print("PROTOTYPE: http://localhost:8604/?variant=A  (← → switch layout)")
    HTTPServer(("127.0.0.1", 8604), H).serve_forever()


if __name__ == "__main__":
    main()
