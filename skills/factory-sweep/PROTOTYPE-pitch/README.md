# PROTOTYPE: what a Pitch looks like

Throwaway. Answers the wayfinder ticket "What a Pitch looks like" (jprevc/software-factory#182).
Three sample Pitches against `jprevc/listing-watch` at 353f236, one per kind, written as a Sweep
would file them. None was filed.

- [bug: Email and Pushover keep the space after a comma in recipients](bug-recipients.md)
- [feature: Email Notificator works with any SMTP server, not only Gmail](feature-smtp-host.md)
- [docs: Email Notificator docstring still talks about system variables](docs-docstring.md)

## The template

Title: `<area>: <the change, as an outcome>`, the same form as the Owner's own issues. No "Pitch:" prefix:
the label says that, and an approved Pitch reads as an ordinary issue in triage.

Labels: `pitch` and exactly one kind: `bug`, `feature`, `docs`, `naming`, `dead-code`, `slop`.

Body:

```
## What I found        the fact, with permalinks to the lines at the swept commit
## Why it's worth it   who is hurt or helped, and how much; one short paragraph
## Proposed change     the shape of the fix, not the diff; the decision it asks for, if any
## Size and risk       S / M / L (L = more than one PR) and what could break
---
footer: the Owner's three moves, and the commit swept
```

Four sections, not five: Size and Risk are one line each and read together.

## The Owner's three moves

| Move    | What the Owner does                        | What it means                                   |
| ------- | ------------------------------------------ | ----------------------------------------------- |
| Approve | add `needs-triage`                         | loop 1 triages it like any issue; `pitch` stays |
| Park    | add `later`                                | open, counts against the cap? (open question)   |
| Decline | close as **not planned**, reason optional  | never pitched again; the reason feeds the Sweep |

`pitch` stays on the issue for life, so the Report can count approved / declined / parked per kind
from labels and close reason alone: approved = has `needs-triage` (or was triaged), declined = closed
not planned, parked = `later`.

## Open questions this prototype raises

1. **Kind labels collide with GitHub's defaults.** Every repo already has `bug`, `documentation` and
   `enhancement`. `docs` beside `documentation` and `feature` beside `enhancement` is two names for one
   thing. Options: bare kinds as the ticket lists (`docs`, `feature`, ...); or prefixed `pitch:docs`,
   `pitch:feature` ...; or reuse `documentation`/`enhancement`/`bug` and add only the new three.
2. **Does a parked Pitch count against the cap?** If it does, three parked Pitches stop the repo's
   Sweeps until the Owner decides them; if not, `later` piles up unbounded.
3. **Footer or no footer.** The footer tells the Owner the moves on every Pitch. It is noise after the
   first week; the dashboard Card could say it instead.
