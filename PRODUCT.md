# Product

<!-- impeccable:product-schema 1 -->

Scope: the factory dashboard (the Django app in `dashboard/`). The rest of the software factory is workflows and skills with no UI.

## Platform

web

## Users

One person: the Owner, who owns the App repos, plans, reviews and merges. They keep the dashboard as a pinned browser tab on the desktop and glance at it for a few seconds at a time, pulled in by the "(n)" count in the tab title. They also check it on their phone, to see what needs them and tap through to GitHub to review and merge. No login; LAN and Tailscale only (ADR 0013).

## Product Purpose

Show the Owner what the factory needs from them, what it is doing, and whether the host is healthy, so they only plan and review. Success: one glance answers "does anything need me?" and gives them a link straight to it.

## Positioning

It is the only view across every App repo, the Board, the host (relay, autodeploy, containers) and the weekly Report at once, in the factory's own vocabulary (Work item, Run, Round, Incident, Owner).

## Operating Context

- Tabs: Now (landing: the Kanban, with what needs you marked on its Cards, and Status), Activity, Metrics, Report.
- Work item kinds: App repo issue, Agent PR, Incident, Report. Each has its own icon, colour and badge everywhere.
- In-flight work is a pipeline: triage → queued → implementing → PR open → CI → review → steward → merged → deployed.
- Live updates by the push path: a Ping (a signed GitHub delivery, spooled by `factory-ping`), then a targeted collection (`collect --pings` fetches just that item and moves the change stamp), then the stamp poll: an open Now tab asks for the stamp every second and redraws only when it moved. The 60 s `collect` timer stays as the safety net and moves the stamp too. "Open in VS Code worktree" works only on the desktop.
- Data: Django models filled by `manage.py collect` (repos, issues, PRs, running runs, metrics, host health, report).

## Capabilities and Constraints

- Django templates, htmx, server-rendered SVG charts, hand-written CSS. No React, no Node build step.
- Served by gunicorn on bosgame :8600.
- Vocabulary and terms: `GLOSSARY.md`.

## Evidence on Hand

Live data at `http://bosgame:8600/`. Use real titles, repos and numbers. Never invent counts or costs.

## Product Principles

1. What needs the Owner comes first; everything else is context.
2. Glanceable: the state reads in a few seconds without scrolling.
3. Dense over decorated: more information in less space than today, not less.
4. Quiet unless something changed: motion and colour signal state, never decoration.
5. The factory's words, not generic dashboard words.

## Accessibility & Inclusion

Dark theme first (the Owner mostly sees it dark); light theme must work. Colour never carries meaning alone: kinds and states also have an icon or a word.
