# Coding standards

What a review checks a factory diff against. `scripts/check` already enforces shell, Python and workflow lint, and that no called job asks for more permission than its Caller grants, so a review skips those.

## Sources

- **`GLOSSARY.md`**: skills, workflow comments and messages use its terms and none of its _Avoid_ terms.
- **`docs/adr/`**: an ADR the diff contradicts is a finding.
- **mattpocock-skills' `writing-for-agents`**: for every change to a skill or `CLAUDE.md`.

## Rules

Each is a judgement call: report it with the hunk and the reason.

- **A failure says why:** a run that ends without a result tells the Owner the reason where the Owner looks (the issue or PR), not only in the Actions log.
- **Acknowledge with a reaction:** a run that picks up the Owner's comment or review reacts 👀 to it. A comment is only for something the Owner must read.
- **Docs in step:** a change to how a loop behaves updates the README's section on it in the same diff, and a new hard-to-reverse decision gets an ADR.
- **A skill matches the skill it wraps:** a difference from the mattpocock-skills skill it calls is a finding unless the diff names the headless or security limit that forces it (ADR-0001).
- **Least privilege per job:** a job asks only for the permissions and secrets it uses, even when the Caller grants more.
- **Screenshots from the script:** before/after screenshots come from `scripts/compare`, documented in `docs/agents/screenshots.md`. Run it; extend it when a page it doesn't cover changes. Write no one-off screenshot script.
