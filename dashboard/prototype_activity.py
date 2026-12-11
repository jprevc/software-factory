#!/usr/bin/env python3
"""PROTOTYPE, throw away: three layouts of the Activity tab in the transit-diagram world.

Answers "Activity feed grouped by Work item" (jprevc/software-factory#12). Not production code.
Builds on prototype_now.py ("Midnight enamel", the chosen direction of #10) and reuses its styles.

Run:  python3 dashboard/prototype_activity.py     then open http://localhost:8602/?variant=A
      ?variant=A|B|C       A Journeys (a line per Work item), B Timetable (lanes on a time axis), C Ledger (list + thread)
      ?kind=issue,pr,...   filter by Work item kind (issue, pr, incident, report, retro, host)
      ?repo=pursegraph,... filter by repo (short names)
      ?window=1d|7d|14d|30d   how far back (default 7d)
      ?sim=1               add three older copies of the real threads (labelled), to judge windows and paging
      ?theme=dark|light    override the OS theme
Data: http://bosgame:8600/data.json (or --data FILE). Issue titles and dates come from `gh` once and are
cached in dashboard/.prototype_activity_cache.json (not committed).

Threads follow #9: one thread per origin (issue, Incident, Retro, Report) together with its Agent PR,
chronological inside, threads ordered by their latest Event. Deploys of changes that came from no Work
item form a "Host" thread per day.
"""

import concurrent.futures
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prototype_now as pn  # noqa: E402

E = pn.E
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".prototype_activity_cache.json")
WINDOWS = {"1d": 1, "7d": 7, "14d": 14, "30d": 30}
KIND_WORD = {"issue": "Issue", "pr": "PR", "incident": "Incident", "report": "Report", "retro": "Retro", "host": "Host"}
ICON = dict(pn.ICON,
            retro='<svg viewBox="0 0 16 16"><path d="M12.6 6.2A5 5 0 1 0 13 9.5"/><path d="M13 2.8v3.6H9.4"/></svg>',
            host='<svg viewBox="0 0 16 16"><path d="M2.5 3.5h11v4h-11zM2.5 8.5h11v4h-11z"/><path d="M5 5.5h.1M5 10.5h.1"/></svg>')
BUBBLE = '<svg class="cm" viewBox="0 0 16 16"><path d="M2.5 3h11v7.5H7L4 13v-2.5H2.5z"/></svg>'
GOOD = {"pr", "fix", "done", "pushed", "ready", "replied", "deployed"}
YOU = {"human", "needs-info"}
BAD = {"stuck", "failed", "ci-red"}


def local(x):
    return x.astimezone()


def hm(x):
    return local(x).strftime("%H:%M")


def day_label(x):
    d = local(x).date()
    today = pn.now().astimezone().date()
    if d == today:
        return "Today"
    if d == today - dt.timedelta(days=1):
        return "Yesterday"
    return local(x).strftime("%a %-d %b")


def when(x):
    """HH:MM today, else 'Tue 9 Dec HH:MM'."""
    lab = day_label(x)
    return hm(x) if lab == "Today" else f"{lab} {hm(x)}"


def dur(s):
    s = int(s or 0)
    if s < 60:
        return f"{s} s"
    m = s // 60
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d}"


def ago(x):
    return pn.ago(x.isoformat())


# ---------------------------------------------------------------- titles and dates of origins, from gh, cached

def fetch_origins(keys):
    cache = {}
    if os.path.exists(CACHE):
        with open(CACHE) as f:
            cache = json.load(f)
    missing = [k for k in keys if f"{k[0]}#{k[1]}" not in cache]

    def one(k):
        r = subprocess.run(["gh", "api", f"repos/{k[0]}/issues/{k[1]}", "--jq",
                            "{title,created_at,closed_at,html_url,labels:[.labels[].name]}"],
                           capture_output=True, text=True, timeout=30)
        return k, (json.loads(r.stdout) if r.returncode == 0 else None)

    if missing:
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            for k, v in ex.map(one, missing):
                if v:
                    cache[f"{k[0]}#{k[1]}"] = v
        with open(CACHE, "w") as f:
            json.dump(cache, f, indent=1)
    return cache


# ---------------------------------------------------------------- threads (rough; #9 settles the real model)

def ev(at, typ, label, kind, detail="", url="", result=None, you=False, text=""):
    return dict(at=at, typ=typ, label=label, kind=kind, detail=detail, url=url, result=result, you=you, text=text)


def threads_of(d, sim):
    board = d["board"]
    t = pn.t
    prs = {(p["repo"], p["number"]): p for p in d["prs"]}

    def origin_of_pr(p):
        b = p["branch"].removeprefix("agent/")
        for pre in ("incident-", "retro-", "report-"):
            if b.startswith(pre):
                return (board, int(b[len(pre):]))
        return (p["repo"], int(b)) if b.isdigit() else (p["repo"], p["number"])

    pr_origin = {k: origin_of_pr(p) for k, p in prs.items()}
    keys = set(pr_origin.values())
    for m in d["metrics"]:
        if m["kind"] != "steward":
            keys.add((m["repo"], m["issue"]))
    for c in d["comments"]:
        keys.add(pr_origin.get((c["repo"], c["number"]), (c["repo"], c["number"])))
    meta = fetch_origins(sorted(keys))

    def kind_of(k):
        if k[0] != board:
            return "issue"
        if d["report"].get("issue") == k[1] or any(m["kind"] == "audit" and m["issue"] == k[1] for m in d["metrics"]) \
                or any(p["branch"] == f"agent/report-{k[1]}" for p in d["prs"]):
            return "report"
        if any(m["kind"] == "retro" and m["issue"] == k[1] for m in d["metrics"]) \
                or any(p["branch"] == f"agent/retro-{k[1]}" for p in d["prs"]):
            return "retro"
        return "incident"

    th = {}
    for k in keys:
        mt = meta.get(f"{k[0]}#{k[1]}") or {}
        kind = kind_of(k)
        th[k] = dict(key=f"{pn.short(k[0])}-{k[1]}", kind=kind, repo=k[0], number=k[1],
                     url=mt.get("html_url") or f"https://github.com/{k[0]}/issues/{k[1]}",
                     title=mt.get("title") or "(title unknown)", pr=None, events=[], sim=False,
                     labels=mt.get("labels") or [])
        if mt.get("created_at"):
            th[k]["events"].append(ev(t(mt["created_at"]), "filed", {"issue": "Filed", "incident": "Incident opened",
                                                                       "report": "Report filed", "retro": "Retro opened"}[kind], kind,
                                      url=th[k]["url"]))
    deploys = [dict(x, at=t(x["at"]), used=False) for x in d["host"]["deploys"]]
    for pk, p in prs.items():
        x = th[pr_origin[pk]]
        x["pr"] = p
        x["events"].append(ev(t(p["created"]), "pr_open", "PR opened", "pr", f"#{p['number']} {p['title']}", p["url"]))
        if p["merged"]:
            x["events"].append(ev(t(p["merged"]), "merged", "Merged", "pr", f"open {dur((t(p['merged']) - t(p['created'])).total_seconds())}",
                                  p["url"], "merged"))
            dep = sorted((z for z in deploys if z["app"] == pn.app_of(p["repo"]) and z["result"] == "deployed"
                          and z["at"] >= t(p["merged"]) and not z["used"]), key=lambda z: z["at"])
            if dep and pn.short(p["repo"]) != "software-factory":
                dep[0]["used"] = True
                x["events"].append(ev(dep[0]["at"], "deployed", "Deployed", "pr",
                                      f"{dep[0]['app']} {dep[0]['sha'][:7]} · {dur((dep[0]['at'] - t(p['merged'])).total_seconds())} after merge",
                                      "", "deployed"))
        elif p["closed"]:
            x["events"].append(ev(t(p["closed"]), "closed", "Closed unmerged", "pr", "", p["url"], "stuck"))
    for k, x in th.items():
        mt = meta.get(f"{k[0]}#{k[1]}") or {}
        merged = [e for e in x["events"] if e["typ"] == "merged"]
        if mt.get("closed_at") and not any(abs((e["at"] - t(mt["closed_at"])).total_seconds()) < 180 for e in merged):
            x["events"].append(ev(t(mt["closed_at"]), "closed", "Closed", x["kind"], url=x["url"]))
    word = {"triage": "Triage", "implement": "Implement", "audit": "Audit", "retro": "Retro"}
    stew = sorted((m for m in d["metrics"] if m["kind"] == "steward"), key=lambda m: m["finished"])
    rounds = {}
    for m in d["metrics"]:
        if m["kind"] == "steward":
            pk = (m["repo"], m["issue"])
            k = pr_origin.get(pk)
            rounds[pk] = rounds.get(pk, 0)
            if k is None:
                continue
            rounds[pk] = 1 + sum(1 for s in stew if (s["repo"], s["issue"]) == pk and s["finished"] < m["finished"])
            label, kind = f"Round {rounds[pk]}", "pr"
        else:
            k, label, kind = (m["repo"], m["issue"]), word.get(m["kind"], m["kind"]), None
        x = th[k]
        detail = f"{dur((m.get('duration_ms') or 0) / 1000)} · {m.get('turns') or '?'} turns"
        if m.get("cost_estimate_usd") is not None:
            detail += f" · ${m['cost_estimate_usd']:.2f}"
        start_ = t(m["finished"]) - dt.timedelta(milliseconds=m.get("duration_ms") or 0)  # a Run sits where it started
        x["events"].append(ev(start_, "run", label, kind or x["kind"], detail, m.get("run") or "", m.get("result") or "run"))
    for c in d["comments"]:
        k = pr_origin.get((c["repo"], c["number"]), (c["repo"], c["number"]))
        th[k]["events"].append(ev(t(c["at"]), "comment", "You" if c["kind"] == "you" else "Factory", th[k]["kind"],
                                  url=c["url"], you=c["kind"] == "you", text=c["text"]))
    for z in deploys:  # deploys that came from no Work item: one Host thread per day
        if z["used"]:
            continue
        dkey = local(z["at"]).date().isoformat()
        x = th.setdefault(("host", dkey), dict(key=f"host-{dkey}", kind="host", repo="host", number=None, url="",
                                                title="Deploys not tied to a Work item", pr=None, events=[], sim=False, labels=[]))
        word_ = {"deployed": "Deployed", "failed": "Deploy failed", "ci-red": "Not deployed: CI red"}.get(z["result"], z["result"])
        x["events"].append(ev(z["at"], "deploy", word_, "host", f"{z['app']} {z['sha'][:15]} · {z['subject']}", "", z["result"]))
    out = []
    for x in th.values():
        if not x["events"]:
            continue
        x["events"].sort(key=lambda e: e["at"])
        out.append(finish(x))
    if sim:
        for back in (7, 14, 21):
            for x in list(out):
                if x["kind"] == "host":
                    continue
                y = dict(x, key=f"{x['key']}-sim{back}", sim=True,
                         events=[dict(e, at=e["at"] - dt.timedelta(days=back)) for e in x["events"]])
                out.append(finish(y))
    out.sort(key=lambda x: x["last"], reverse=True)
    return out


def finish(x):
    es = x["events"]
    x["first"], x["last"] = es[0]["at"], es[-1]["at"]
    typs = [e["typ"] for e in es]
    lastrun = next((e for e in reversed(es) if e["typ"] == "run"), None)
    x["you"] = bool(set(x["labels"]) & set(pn.HUMAN)) or bool(lastrun and lastrun["result"] in YOU and "merged" not in typs
                                                               and "closed" not in typs)
    if x["kind"] == "host":
        ok = sum(1 for e in es if e["result"] == "deployed")
        x["state"] = f"{ok} deployed" + (f" · {len(es) - ok} not" if len(es) - ok else "") if ok else f"{len(es)} not deployed"
    elif "deployed" in typs:
        x["state"] = "Deployed"
    elif "merged" in typs:
        x["state"] = "Merged"
    elif "closed" in typs:
        x["state"] = "Closed"
    elif x["pr"]:
        x["state"] = "PR open"
    elif x["you"]:
        x["state"] = "Waiting on you"
    else:
        x["state"] = lastrun["label"] if lastrun else "Filed"
    x["n_comments"] = typs.count("comment")
    x["repos"] = {pn.short(x["repo"]) if x["repo"] != "host" else "host"} | ({pn.short(x["pr"]["repo"])} if x["pr"] else set())
    x["kinds"] = {x["kind"]} | ({"pr"} if x["pr"] else set())
    x["cost"] = sum(float(e["detail"].rsplit("$", 1)[1]) for e in es if e["typ"] == "run" and "$" in e["detail"])
    return x


# ---------------------------------------------------------------- shared pieces

def badge(kind, label=True):
    return f'<span class="kb k-{kind}" title="{KIND_WORD[kind]}">{ICON[kind]}{KIND_WORD[kind] if label else ""}</span>'


def ref_of(x):
    if x["kind"] == "host":
        return f'<span class="ref">{E(day_label(x["first"]))}</span>'
    s = f'<a class="ref" href="{E(x["url"])}">{E(pn.short(x["repo"]))}#{x["number"]}</a>'
    return s


def pr_ref(x):
    p = x["pr"]
    if not p:
        return ""
    return f'<span class="via">{badge("pr", False)}<a class="ref" href="{E(p["url"])}">{E(pn.short(p["repo"]))}#{p["number"]}</a></span>'


def simtag(x):
    return ' <span class="sim">simulated</span>' if x.get("sim") else ""


def tone(e):
    r = e["result"]
    if e["you"] or r in YOU:
        return "wait"
    if r in BAD or e["typ"] == "closed" and e["kind"] == "pr":
        return "bad"
    if r in GOOD or r == "merged":
        return "good"
    return ""


def result_plate(e):
    r = e["result"]
    if not r or r in ("merged", "deployed"):
        return ""
    return f'<span class="res t-{tone(e) or "n"}">{E(r)}</span>'


def state_plate(x):
    cls = "wait" if x["you"] else "good" if x["state"] in ("Deployed", "Merged") else ""
    return f'<span class="plat {cls}">{E(x["state"])}</span>'


def event_table(x, comments="inline"):
    rows = []
    for e in x["events"]:
        if e["typ"] == "comment":
            who = '<span class="you">You</span>' if e["you"] else '<span class="fac">Factory</span>'
            rows.append(f'<tr class="c"><td class="r num m">{when(e["at"])}</td><td>{BUBBLE}</td><td colspan="2">{who}'
                        f'<a class="q" href="{E(e["url"])}">{E(e["text"])}</a></td></tr>')
            continue
        lab = f'<a href="{E(e["url"])}">{E(e["label"])}</a>' if e["url"] else E(e["label"])
        rows.append(f'<tr><td class="r num m">{when(e["at"])}</td><td><i class="dt d-{e["kind"]} {tone(e)}"></i></td>'
                    f'<td class="lb">{lab}</td><td class="m">{E(e["detail"])} {result_plate(e)}</td></tr>')
    return f'<table class="evt"><tbody>{"".join(rows)}</tbody></table>'


# ---------------------------------------------------------------- filter bar

def qs(st, **over):
    p = dict(st, **over)
    p = {k: (",".join(sorted(v)) if isinstance(v, (set, list)) else v) for k, v in p.items()}
    return "?" + urllib.parse.urlencode({k: v for k, v in p.items() if v not in ("", None, False)})


def toggle(s, v):
    return set(s) ^ {v}


def filter_bar(st, all_threads, shown, n_events):
    kinds = ["issue", "pr", "incident", "report", "retro", "host"]
    kc = "".join(f'<a class="fk{" on" if k in st["kind"] else ""} f-{k}" href="{qs(st, kind=toggle(st["kind"], k), limit="", item="")}">'
                 f'{ICON[k]}{KIND_WORD[k]}</a>' for k in kinds)
    repos = sorted({r for x in all_threads for r in x["repos"]} - {"host"})
    rc = "".join(f'<a class="fr{" on" if r in st["repo"] else ""}" href="{qs(st, repo=toggle(st["repo"], r), limit="", item="")}">{E(r)}</a>'
                 for r in repos)
    wc = "".join(f'<a class="fw{" on" if w == st["window"] else ""}" href="{qs(st, window=w, limit="", item="", shift="")}">{w[:-1]} d</a>'
                 if w != "1d" else f'<a class="fw{" on" if w == st["window"] else ""}" href="{qs(st, window=w, limit="", item="", shift="")}">24 h</a>'
                 for w in WINDOWS)
    clear = f'<a class="clr" href="{qs(st, kind=set(), repo=set(), limit="", item="")}">Clear filters</a>' if st["kind"] or st["repo"] else ""
    return (f'<div class="fbar"><div class="frow"><span class="fl">Kind</span><span class="fg">{kc}</span><span class="fl">Window</span>'
            f'<span class="fg seg">{wc}</span>{clear}<span class="cnt m num">{shown} Work items · {n_events} events</span></div>'
            f'<div class="frow"><span class="fl">Repo</span><span class="fg">{rc}</span></div></div>')


# ---------------------------------------------------------------- variant A: journeys (a line per Work item)

def journey(x):
    """The thread as stations on a line: comments left out, consecutive steward Rounds folded into one stop."""
    stops = []
    for e in x["events"]:
        if e["typ"] == "comment":
            continue
        if e["label"].startswith("Round") and stops and stops[-1]["label"].startswith("Round"):
            s = stops[-1]
            s["n"] += 1
            s["to"] = e["at"]
            s["tone"] = tone(e) or s["tone"]
            continue
        stops.append(dict(label=e["label"], kind=e["kind"], at=e["at"], to=None, n=1, tone=tone(e), done=e["typ"] in ("merged", "deployed")))
    lis = []
    for s in stops:
        lab = s["label"] if s["n"] == 1 else f"Rounds ×{s['n']}"
        tm = hm(s["at"]) if not s["to"] else f"{hm(s['at'])}–{hm(s['to'])}"
        lis.append(f'<li class="d-{s["kind"]} {s["tone"]}{" done" if s["done"] else ""}"><i></i><b>{E(lab)}</b><span class="num">{tm}</span></li>')
    return f'<ol class="jl">{"".join(lis)}</ol>'


def variant_a(st, threads):
    out, day = [], None
    for x in threads:
        lab = day_label(x["last"])
        if lab != day:
            out.append(f'<h2 class="dh">{E(lab)}</h2>')
            day = lab
        cm = f'<span class="cmc m">{BUBBLE}{x["n_comments"]}</span>' if x["n_comments"] else ""
        cost = f'<span class="m num">${x["cost"]:.2f}</span>' if x["cost"] else '<span></span>'
        out.append(f'<details class="jr{" y" if x["you"] else ""}"><summary>'
                   f'<span class="k">{badge(x["kind"])}</span><span class="tt">{ref_of(x)}<span class="ti">{E(x["title"])}</span>{pr_ref(x)}{simtag(x)}</span>'
                   f'{cm}{cost}{state_plate(x)}<span class="r m num">{ago(x["last"])}</span>'
                   f'<span class="ln2">{journey(x)}</span></summary>{event_table(x)}</details>')
    return "".join(out)


# ---------------------------------------------------------------- variant B: timetable (lanes on a time axis)

def lane_svg(x, start, end, w=1000, h=30):
    span = (end - start).total_seconds()

    def X(at):
        return max(0, min(w, (at - start).total_seconds() / span * w))

    es = [e for e in x["events"] if start <= e["at"] <= end]
    p = [f'<svg class="lane" viewBox="0 0 {w} {h}" preserveAspectRatio="none" aria-hidden="true">']
    if es:
        a, b = X(es[0]["at"]), X(es[-1]["at"])
        p.append(f'<line class="lt d-{x["kind"]}" x1="{a:.1f}" y1="{h / 2}" x2="{max(b, a + 2):.1f}" y2="{h / 2}"/>')
    for e in es:
        cx = X(e["at"])
        tip = f'<title>{E(when(e["at"]))} · {E(e["label"])} {E(e["detail"] or e["text"])}</title>'
        if e["typ"] == "comment":
            p.append(f'<line class="mc{" wait" if e["you"] else ""}" x1="{cx:.1f}" y1="5" x2="{cx:.1f}" y2="{h - 5}">{tip}</line>')
        elif e["typ"] == "deployed" or (e["typ"] == "deploy" and e["result"] == "deployed"):
            p.append(f'<rect class="md" x="{cx - 4:.1f}" y="{h / 2 - 7}" width="8" height="14">{tip}</rect>')
        else:
            p.append(f'<rect class="mk d-{e["kind"]} {tone(e)}" x="{cx - 2.5:.1f}" y="{h / 2 - 6}" width="5" height="12">{tip}</rect>')
    p.append("</svg>")
    return "".join(p)


def axis(start, end, days):
    span = (end - start).total_seconds()
    ticks = []
    if days == 1:
        t0 = local(start).replace(minute=0, second=0, microsecond=0)
        k = t0
        while k <= end:
            if k >= start and k.hour % 3 == 0:
                ticks.append((k, k.strftime("%H:%M"), k.hour == 0))
            k += dt.timedelta(hours=1)
    else:
        k = local(start).replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
        while k <= end:
            ticks.append((k, k.strftime("%a %-d") if days <= 14 or k.weekday() == 0 else "", True))
            k += dt.timedelta(days=1)
    marks = "".join(f'<span class="tk{" maj" if maj else ""}" style="left:{(k - start).total_seconds() / span * 100:.3f}%"><b>{E(lab)}</b></span>'
                    for k, lab, maj in ticks)
    return marks


def variant_b(st, threads, start, end, days):
    ax = axis(start, end, days)
    rows = []
    for x in threads:
        rows.append(f'<details class="tr{" y" if x["you"] else ""}"><summary><span class="who">{badge(x["kind"], False)}{ref_of(x)}'
                    f'<span class="ti">{E(x["title"])}</span>{simtag(x)}</span><span class="lw"><span class="grid">{ax}</span>'
                    f'{lane_svg(x, start, end)}</span><span class="r st2">{state_plate(x)}</span></summary>'
                    f'<div class="tx">{pr_ref(x)}{event_table(x)}</div></details>')
    shift = int(st.get("shift") or 0)
    nav = (f'<div class="tnav"><a href="{qs(st, shift=shift + 1)}">← Earlier {days} d</a>'
           f'<span class="m num">{local(start).strftime("%a %-d %b %H:%M")} – {local(end).strftime("%a %-d %b %H:%M")}</span>'
           + (f'<a href="{qs(st, shift=shift - 1 or "")}">Later {days} d →</a>' if shift else '<span class="m">now</span>') + '</div>')
    head = f'<div class="thead"><span></span><span class="lw ax">{ax}</span><span></span></div>'
    legend = ('<p class="lg m"><span><i class="lgk"></i>Run, PR opened, merged</span><span><i class="lgd"></i>Deployed</span>'
              '<span><i class="lgc"></i>Comment</span><span><i class="lgy"></i>Waiting on you</span>'
              '<span>Hover a mark for its Event; open a row for the whole thread.</span></p>')
    return f'{nav}{head}<div class="tt2">{"".join(rows)}</div>{legend}'


# ---------------------------------------------------------------- variant C: ledger (Work item list + one thread)

def rail(x):
    lis, i, es = [], 0, x["events"]
    while i < len(es):
        e = es[i]
        if e["typ"] == "comment":
            j = i
            while j < len(es) and es[j]["typ"] == "comment":
                j += 1
            group = es[i:j]
            who = sorted({("You" if c["you"] else "Factory") for c in group})
            qs_ = "".join(f'<li><span class="m num">{hm(c["at"])}</span>{"<span class=you>You</span>" if c["you"] else "<span class=fac>Factory</span>"}'
                          f'<a class="q" href="{E(c["url"])}">{E(c["text"])}</a></li>' for c in group)
            lis.append(f'<li class="rs cmt"><time class="num">{hm(group[0]["at"])}</time><i></i><details><summary>{BUBBLE}'
                       f'{len(group)} comment{"s" if len(group) > 1 else ""} · {", ".join(who)}</summary><ul class="qs">{qs_}</ul></details></li>')
            i = j
            continue
        lab = f'<a href="{E(e["url"])}">{E(e["label"])}</a>' if e["url"] else E(e["label"])
        day = "" if i and day_label(es[i - 1]["at"]) == day_label(e["at"]) else f'<span class="rd">{E(day_label(e["at"]))}</span>'
        lis.append(f'<li class="rs d-{e["kind"]} {tone(e)}{" done" if e["typ"] in ("merged", "deployed") else ""}"><time class="num">{day}{hm(e["at"])}</time><i></i>'
                   f'<div><b>{lab}</b> {result_plate(e)}<span class="m">{E(e["detail"])}</span></div></li>')
        i += 1
    return f'<ol class="rl">{"".join(lis)}</ol>'


def variant_c(st, threads):
    sel = next((x for x in threads if x["key"] == st.get("item")), threads[0] if threads else None)
    items = []
    for x in threads:
        on = sel is x
        items.append(f'<a class="li{" on" if on else ""}{" y" if x["you"] else ""}" href="{qs(st, item=x["key"])}"{" aria-current=true" if on else ""}>'
                     f'{badge(x["kind"], False)}<span class="lt2"><span class="ti">{E(x["title"])}</span>'
                     f'<span class="m">{E(pn.short(x["repo"]) + "#" + str(x["number"]) if x["number"] else day_label(x["first"]))} · {len(x["events"])} events'
                     f'{f" · {x['n_comments']} comment" + ("s" if x["n_comments"] > 1 else "") if x["n_comments"] else ""}{" · simulated" if x["sim"] else ""}</span></span>'
                     f'<span class="rt">{state_plate(x)}<span class="m num">{ago(x["last"])}</span></span></a>')
    if not sel:
        return '<p class="empty pad">No Work item has an Event in this window with these filters.</p>'
    took = dur((sel["last"] - sel["first"]).total_seconds())
    head = (f'<div class="ch">{badge(sel["kind"])}{ref_of(sel)}{pr_ref(sel)}{simtag(sel)}<h1>{E(sel["title"])}</h1>'
            f'<p class="m num">{state_plate(sel)} {len(sel["events"])} events over {took}'
            f'{f" · ${sel["cost"]:.2f} of runs" if sel["cost"] else ""} · last {ago(sel["last"])} ago</p></div>')
    return f'<div class="cl"><nav class="list">{"".join(items)}</nav><section class="pane">{head}{rail(sel)}</section></div>'


VARIANTS = {"A": "Journeys", "B": "Timetable", "C": "Ledger"}

CSS = """
.fbar{display:flex;flex-direction:column;gap:8px;padding:10px 36px;}.frow{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}
.fbar{border-bottom:1px solid var(--rule);background:var(--panel)}
.fl{font:600 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);margin-left:14px;min-width:44px}.fl:first-child{margin-left:0}
.fg{display:inline-flex;gap:6px;flex-wrap:wrap}
.fk,.fr,.fw{display:inline-flex;align-items:center;gap:5px;height:26px;padding:0 9px;border:1px solid var(--rule);border-radius:13px;font-size:13px;color:var(--muted)}
.fk svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.6}.fk svg .f{fill:currentColor}
.fk:hover,.fr:hover,.fw:hover{color:var(--ink);border-color:var(--muted);text-decoration:none}
.fk.on{color:#fff;border-color:transparent}.f-issue.on{background:var(--issue)}.f-pr.on{background:var(--pr)}.f-incident.on{background:var(--incident)}
.f-report.on{background:var(--report);color:#1a1300}.f-retro.on{background:var(--retro);color:var(--ground)}.f-host.on{background:var(--ink);color:var(--ground)}
.fr.on,.fw.on{background:var(--ink);color:var(--ground);border-color:var(--ink)}
.seg{gap:0}.seg .fw{border-radius:0;margin-left:-1px}.seg .fw:first-child{border-radius:13px 0 0 13px}.seg .fw:last-child{border-radius:0 13px 13px 0}
.clr{font-size:13px;color:var(--muted);text-decoration:underline;text-underline-offset:3px}
.fbar .cnt{margin-left:auto}
:root{--retro:#8f9bd0}:root.light{--retro:#5a66a0}
.k-retro{background:var(--retro);color:var(--ground)}.k-host{background:transparent;color:var(--ink);box-shadow:inset 0 0 0 1.5px var(--ink)}
.via{display:inline-flex;align-items:center;margin-left:10px}.via .kb{padding:0 3px;margin-right:6px}.via .ref{margin:0}
.cm{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.5;vertical-align:-2px;margin-right:4px}
.fac{display:inline-block;font:600 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);margin-right:8px}
.q{color:var(--ink)}
.plat.wait{background:var(--you);color:var(--ground);border-color:var(--you)}.plat.good{color:var(--good);border-color:var(--good)}
.res{font:600 11px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;padding:1px 6px;border-radius:3px;border:1px solid var(--rule);margin:0 6px}
.res.t-good{color:var(--good);border-color:color-mix(in srgb,var(--good) 50%,transparent)}.res.t-bad{color:var(--bad);border-color:var(--bad)}
.res.t-you{background:var(--you);color:var(--ground);border-color:var(--you)}
summary{cursor:pointer;list-style:none}summary::-webkit-details-marker{display:none}
summary:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.pad{padding:0 36px}
/* event table (A, B) */
table.evt{border-collapse:collapse;margin:4px 0 14px 96px;font-size:14px}
.evt td{padding:4px 12px 4px 0;vertical-align:baseline}.evt td.r{width:120px}.evt .lb{font-weight:500;white-space:nowrap}
.evt tr.c td{color:var(--muted)}
.dt{display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--ground);border:2.5px solid var(--track);vertical-align:-1px}
.d-issue{--c:var(--issue)}.d-pr{--c:var(--pr)}.d-incident{--c:var(--incident)}.d-report{--c:var(--report)}.d-retro{--c:var(--retro)}.d-host{--c:var(--ink)}
.dt{border-color:var(--c)}.dt.good{background:var(--c)}.dt.bad{background:var(--bad);border-color:var(--bad)}.dt.wait{border-color:var(--you);border-width:3px}
/* A */
.va2{padding:0 36px 80px}
.dh{margin:22px 0 4px}
.jr{border-bottom:1px solid var(--rule)}
.jr>summary{display:grid;grid-template-columns:96px 1fr auto auto auto 70px;align-items:baseline;column-gap:16px;padding:10px 0 8px}
.jr>summary:hover .ti{text-decoration:underline;text-underline-offset:3px}
.jr .tt .ref{margin-left:0}.jr.y .ti{font-weight:600}
.cmc{display:inline-flex;align-items:center}
.ln2{grid-column:2/-1;overflow-x:auto;scrollbar-width:thin;scrollbar-color:var(--track) transparent}
.jl{display:flex;list-style:none;margin:8px 0 2px;padding:0}
.jl li{position:relative;flex:0 0 auto;min-width:104px;padding:20px 16px 0 0}
.jl li::before{content:"";position:absolute;top:5px;left:6px;right:-6px;height:4px;background:var(--track)}
.jl li:last-child::before{display:none}.jl li.done::before,.jl li.done+li::before{background:color-mix(in srgb,var(--pr) 60%,var(--ground))}
.jl li i{position:absolute;top:0;left:0;width:14px;height:14px;border-radius:50%;background:var(--ground);border:3px solid var(--c);z-index:1}
.jl li.good i{background:var(--c)}.jl li.bad i{background:var(--bad);border-color:var(--bad)}
.jl li.wait i{border-color:var(--you);border-width:4px;width:18px;height:18px;top:-2px;left:-2px}
.jl b{display:block;font:600 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;white-space:nowrap}
.jl span{font-size:12px;color:var(--muted)}
.more2{display:block;margin:18px 0;color:var(--ink);font:600 14px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase}
/* B */
.vb2{padding:0 36px 80px}
.tnav{display:flex;justify-content:space-between;align-items:center;padding:12px 0 2px;font-size:14px}
.tnav a{font:600 13px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase}
.thead,.tr>summary{display:grid;grid-template-columns:minmax(300px,420px) 1fr 170px;column-gap:16px;align-items:center}
.thead{position:sticky;top:0;background:var(--ground);z-index:2;height:28px;border-bottom:1px solid var(--rule)}
.lw{position:relative;display:block;height:30px}.ax{height:28px}
.grid .tk{position:absolute;top:0;bottom:0;border-left:1px solid color-mix(in srgb,var(--rule) 70%,transparent)}.grid .tk b{display:none}
.ax .tk{position:absolute;bottom:0;height:8px;border-left:1px solid var(--track)}
.ax .tk b{position:absolute;bottom:9px;left:4px;font:500 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--muted);white-space:nowrap}
.tr{border-bottom:1px solid var(--rule)}.tr>summary{padding:3px 0}.tr>summary:hover{background:color-mix(in srgb,var(--panel) 70%,transparent)}
.who{display:flex;align-items:center;gap:0;min-width:0;white-space:nowrap}.who .kb{padding:0 3px;margin-right:8px}
.who .ref{margin:0 8px 0 0}.who .ti{overflow:hidden;text-overflow:ellipsis}.tr.y .ti{font-weight:600}
.lane{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.lt{stroke:var(--c);stroke-width:3;opacity:.45;vector-effect:non-scaling-stroke}
.mk{fill:var(--c)}.mk.bad{fill:var(--bad)}.mk.wait{fill:var(--you)}
.md{fill:none;stroke:var(--good);stroke-width:2;vector-effect:non-scaling-stroke}
.mc{stroke:var(--muted);stroke-width:1.5;vector-effect:non-scaling-stroke}.mc.wait{stroke:var(--you);stroke-width:2}
.st2{text-align:right}.tx{padding:4px 0 0 0}.tx .via{margin:6px 0 0 96px}
.lg{display:flex;gap:22px;flex-wrap:wrap;font-size:13px;margin:14px 0}
.lg i{display:inline-block;width:5px;height:12px;margin-right:7px;vertical-align:-1px;background:var(--pr)}
.lg .lgd{width:8px;height:14px;background:none;border:2px solid var(--good)}.lg .lgc{width:1.5px;background:var(--muted)}.lg .lgy{background:var(--you)}
/* C */
.cl{display:grid;grid-template-columns:480px 1fr;min-height:calc(100vh - 110px)}
.list{border-right:1px solid var(--rule);overflow-y:auto;max-height:calc(100vh - 110px);scrollbar-width:thin;scrollbar-color:var(--track) transparent}
.li{display:grid;grid-template-columns:auto 1fr auto;gap:10px;align-items:start;padding:10px 20px 10px 36px;border-bottom:1px solid var(--rule)}
.li:hover{background:color-mix(in srgb,var(--panel) 60%,transparent);text-decoration:none}
.li.on{background:var(--panel)}.li.on .ti{font-weight:600}
.li .kb{padding:0 3px;margin-top:1px}.lt2{display:flex;flex-direction:column;min-width:0}
.lt2 .ti{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.lt2 .m{font-size:12px}
.li.y .ti{font-weight:600}
.rt{display:flex;flex-direction:column;align-items:flex-end;gap:4px}.rt .plat{font-size:11px}
.pane{padding:22px 36px 80px}
.ch .ref{margin-left:10px}.ch h1{font:600 24px/1.25 var(--f-body);text-transform:none;letter-spacing:0;margin:10px 0 6px;max-width:60ch}
.ch p{margin:0 0 18px;display:flex;align-items:center;gap:10px}
.rl{list-style:none;margin:0;padding:0}
.rs{display:grid;grid-template-columns:110px 26px 1fr;column-gap:12px;align-items:baseline;position:relative;padding:0 0 16px}
.rs time{text-align:right;color:var(--muted);font-size:13px}.rd{display:block;font:600 12px var(--f-label);letter-spacing:var(--track-ls);text-transform:uppercase;color:var(--ink)}
.rs::before{content:"";position:absolute;left:131px;top:8px;bottom:-8px;width:4px;background:var(--track)}.rs:last-child::before{display:none}
.rs.done::before{background:color-mix(in srgb,var(--pr) 60%,var(--ground))}
.rs i{width:16px;height:16px;border-radius:50%;border:3px solid var(--c);background:var(--ground);position:relative;z-index:1;align-self:start;margin:2px 0 0 1px}
.rs.good i{background:var(--c)}.rs.bad i{background:var(--bad);border-color:var(--bad)}.rs.wait i{border-color:var(--you);border-width:5px;width:20px;height:20px;margin:0 0 0 -1px}
.rs.cmt i{width:10px;height:10px;border:2px solid var(--muted);margin:5px 0 0 4px}
.rs b{font-weight:600}.rs .m{display:block;font-size:13px}
.rs summary{color:var(--muted);font-size:14px}.rs summary:hover{color:var(--ink)}
.qs{list-style:none;margin:6px 0 0;padding:0}.qs li{padding:3px 0;font-size:14px}.qs .m{margin-right:10px}
.cnote{padding:12px 36px;border-top:1px solid var(--rule)}
"""


def page(d, st):
    threads = threads_of(d, st["sim"])
    days = WINDOWS[st["window"]]
    shift = int(st.get("shift") or 0) if st["variant"] == "B" else 0
    end = pn.now() - dt.timedelta(days=days * shift)
    start = end - dt.timedelta(days=days)
    shown = [x for x in threads if x["last"] >= start and x["first"] <= end
             and (not st["kind"] or x["kinds"] & st["kind"]) and (not st["repo"] or x["repos"] & st["repo"])]
    if st["variant"] == "B":
        shown.sort(key=lambda x: max(e["at"] for e in x["events"] if e["at"] <= end), reverse=True)
    n_events = sum(1 for x in shown for e in x["events"] if start <= e["at"] <= end)
    limit = int(st.get("limit") or 15)
    if st["variant"] == "A":
        body = variant_a(st, shown[:limit]) if shown else '<p class="empty">No Work item has an Event in this window with these filters.</p>'
        if len(shown) > limit:
            body += f'<a class="more2" href="{qs(st, limit=limit + 15)}">Show {min(15, len(shown) - limit)} more Work items · {len(shown) - limit} older</a>'
        body = f'<main class="va2">{body}</main>'
    elif st["variant"] == "B":
        body = f'<main class="vb2">{variant_b(st, shown, start, end, days)}</main>'
    else:
        body = f'<main>{variant_c(st, shown)}</main>'
    n_you = sum(1 for x in threads if x["you"] and not x["sim"])
    nav = (f'<nav class="tabs"><span class="mark"><svg viewBox="0 0 22 22"><path d="M2 11h18"/><circle cx="11" cy="11" r="4.5"/></svg>'
           f'Software factory</span><a href="#">Now{f"<span class=n>{n_you}</span>" if n_you else ""}</a><a class="on" href="#">Activity</a>'
           f'<a href="#">Metrics</a><a href="#">Report</a><span class="at">data from {pn.hm(d["collected"])} · {len(d["repos"])} repos + board</span></nav>')
    keys = list(VARIANTS)
    i = keys.index(st["variant"])
    sw = (f'<div class="proto"><a href="{qs(st, variant=keys[i - 1], limit="", item="", shift="")}" id="prev">←</a>'
          f'<b>{st["variant"]} · {VARIANTS[st["variant"]]}</b><a href="{qs(st, variant=keys[(i + 1) % 3], limit="", item="", shift="")}" id="next">→</a>'
          f'<a class="{"on" if st["sim"] else ""}" href="{qs(st, sim="" if st["sim"] else "1", limit="", item="")}">simulate 4 weeks</a></div>'
          '<script>addEventListener("keydown",e=>{if(e.target.closest("input,textarea,[contenteditable]"))return;'
          'if(e.key==="ArrowLeft")prev.click();if(e.key==="ArrowRight")next.click()})</script>')
    cls = {"light": "light", "dark": "dark"}.get(st.get("theme"), "")
    title = f"({n_you}) Software factory" if n_you else "Software factory"
    return (f'<!doctype html><html lang="en" class="{cls}"><head><meta charset="utf-8"><title>{title}</title>{pn.FONTS}'
            f'<style>{pn.CSS}{CSS}</style></head><body>{nav}{filter_bar(st, threads, len(shown), n_events)}{body}{sw}</body></html>')


def state_of(path):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    g = lambda k, dflt="": (q.get(k) or [dflt])[0]  # noqa: E731
    v = g("variant", "A").upper()
    w = g("window", "7d")
    return dict(variant=v if v in VARIANTS else "A", window=w if w in WINDOWS else "7d",
                kind=set(filter(None, g("kind").split(","))), repo=set(filter(None, g("repo").split(","))),
                sim=bool(g("sim")), theme=g("theme"), limit=g("limit"), item=g("item"), shift=g("shift"))


def main():
    args = sys.argv[1:]
    src = args[args.index("--data") + 1] if "--data" in args else pn.DATA_URL
    if "--dump" in args:  # --dump DIR "query" ...: write pages as static HTML, for screenshots
        out = args[args.index("--dump") + 1]
        d = pn.load(src)
        for n, qq in enumerate(args[args.index("--dump") + 2:]):
            with open(f"{out}/activity-{n}.html", "w") as f:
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

    print("PROTOTYPE: http://localhost:8602/?variant=A  (← → switch layout)")
    HTTPServer(("127.0.0.1", 8602), H).serve_forever()


if __name__ == "__main__":
    main()
