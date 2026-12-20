## Agent skills

### Issue tracker

Issues live in GitHub Issues on `jprevc/software-factory`, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Screenshots

Before/after shots of the dashboard come from `scripts/compare`. See `docs/agents/screenshots.md`.

## Checks

`scripts/check` runs every check in seconds, so it is both the fast check and the full one. CI (`.github/workflows/check.yml`) runs it plus `actionlint`.

## Layout

- `.github/workflows/factory.yml` is the router every app repo calls. This repo's own trigger is `.github/workflows/self.yml`, so a PR that changes the router or another workflow doesn't change the file that started its run.
- The app repos run these workflows and skills from `main` as soon as they are merged, so a change here reaches every repo at once.
