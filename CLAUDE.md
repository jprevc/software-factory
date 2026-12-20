## Agent skills

### Issue tracker

Issues live in GitHub Issues on `jprevc/software-factory`, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Screenshots

Before/after shots of the dashboard come from `scripts/compare`. See `docs/agents/screenshots.md`.

## Do the work, don't hand it back

Interactive sessions act on the Owner's behalf. They don't give the Owner steps they could take themselves:

- **Run every command yourself, on bosgame too.** `ssh bosgame '<cmd>'` runs as the Owner, and `ssh bosgame 'sudo -n -u factory-exec <cmd>'` runs as the executor account.
- **Post it yourself.** Comments, PASS/FAIL results, issues, labels and sub-issue links all go through `gh`. Never draft text for the Owner to post.
- **`ready-for-human` doesn't mean hand it back.** Do every step of such an issue you can, then leave the Owner only what's in the next item.
- **Owner-only:**
  - merging;
  - a secret or credential value;
  - an approval an ADR reserves to the Owner, such as workflow publication;
  - a sudo command that `sudo -n -l` doesn't allow. For that, give the exact sudoers line, once.

## Checks

`scripts/check` runs every check in seconds, so it is both the fast check and the full one. CI (`.github/workflows/check.yml`) runs it plus `actionlint`.

## Layout

- `.github/workflows/factory.yml` is the router every app repo calls. This repo's own trigger is `.github/workflows/self.yml`, so a PR that changes the router or another workflow doesn't change the file that started its run.
- The app repos run these workflows and skills from `main` as soon as they are merged, so a change here reaches every repo at once.
