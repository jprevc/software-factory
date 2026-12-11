# Each repo keeps its own copy of its Rules

A Rule from loop 3 is written into each repo it binds (its checks, `CODING_STANDARDS.md`, `CLAUDE.md`), through a `needs-triage` issue that loop 1 implements. `conventions/` here is only the template that `setup-software-factory` brings into new repos. Rules are not read from this repo at run time, so a repo's checks and reviews work on their own, and each adoption is a PR the Owner reviews.
