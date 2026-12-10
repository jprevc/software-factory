# Conventions

The owner's rules that bind every factory repo of a kind: every repo, or every repo in a language. Loop 3 writes them: when a `factory:` note on a PR says "always", "every project" or "in the future", `factory-retro` adds the rule here and files an issue in each existing repo it binds. `setup-software-factory` reads this folder from the factory repo's default branch and brings each rule that fits into a new repo, so it starts with the latest ones.

Each repo keeps its own copy of the rules it follows (its check configuration and `CODING_STANDARDS.md`): this folder is the template, not something the repos read at run time.

## Files

One file per scope: `all.md` for every repo, `<language>.md` (such as `python.md`) for repos in that language. Its first line after the title says which repos it fits, such as "Repos with Python code (a `pyproject.toml` or `*.py` files)".

## An entry

```markdown
## Imports sorted by ruff

**Kind:** check
**Rule:** Imports are sorted and grouped by ruff's isort rules.
**How:** `select` in `[tool.ruff.lint]` includes `"I"`, and the check command runs `ruff check`. For example:

    [tool.ruff.lint]
    select = ["E", "F", "I"]

**Source:** https://github.com/<owner>/<repo>/pull/<n>#discussion_r<id>
```

- **Kind:** `check` (a linter or type-checker setting the check command and CI run) or `standard` (an entry for `CODING_STANDARDS.md`, which `code-review` reads).
- **How:** for a check, the exact configuration to copy; for a standard, the entry's text as it goes into `CODING_STANDARDS.md`.
- **Source:** the note it came from. A later note that refines the rule updates the entry and adds its link.
