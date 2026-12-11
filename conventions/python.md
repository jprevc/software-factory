# Python

Repos with Python code (a `pyproject.toml` or `*.py` files).

## Imports sorted by ruff

**Kind:** check
**Rule:** Imports are sorted and grouped by ruff's isort rules, with pursegraph's lint selection.
**How:** `ruff` in the dev dependencies, and the check command and CI run `ruff check`. Keep the repo's own `line-length` and formatter; add `"DJ"` to `select` only in a Django repo.

    [tool.ruff]
    target-version = "py312"

    [tool.ruff.lint]
    select = ["E", "W", "F", "I", "B", "UP", "SIM"]
    ignore = ["E501"]  # line length is the formatter's job

**Source:** https://github.com/jprevc/listing-watch-spiders/pull/29#discussion_r4874886129

## The whole repo is type-checked, tests included

**Kind:** check
**Rule:** mypy checks every Python file in the repo, tests included, with pursegraph's settings.
**How:** the check command and CI run `mypy .`, not only on the package. Keep stricter flags the repo already sets.

    [tool.mypy]
    python_version = "3.12"
    # Most code isn't annotated; still type-check the bodies of unannotated functions.
    check_untyped_defs = true
    warn_unused_ignores = true
    warn_redundant_casts = true

**Source:** https://github.com/jprevc/listing-watch-spiders/pull/29#discussion_r4874906360

## Docstrings are reST

**Kind:** standard
**Rule:** Docstrings use reST field lists.
**How:** in `CODING_STANDARDS.md`:

    **Docstrings are reST:** parameters, returns and raises use field lists (`:param name:`, `:returns:`, `:raises Type:`), not Google or NumPy sections.

**Source:** https://github.com/jprevc/listing-watch-spiders/pull/29#discussion_r4875026567

## A data class's docstring describes the class

**Kind:** standard
**Rule:** A data class's docstring says what the class is, not what produces it.
**How:** in `CODING_STANDARDS.md`:

    **A data class's docstring describes the class:** it opens with what the class is and lists its fields, such as "One results page, as read by a page reader: its Items, reported count and blocked flag." An opener like "What a page reader makes of one page" is a finding.

**Source:** https://github.com/jprevc/listing-watch-spiders/pull/29#discussion_r4875051487

## Type hints are as specific as the code allows

**Kind:** standard
**Rule:** A type hint is never more generic than needed, and is more specific where the code allows.
**How:** in `CODING_STANDARDS.md`:

    **Type hints are as specific as the code allows:** a parameter or return type names what the code accepts or returns, not a wider supertype. Prefer `list[Item]` to `list` or `Sequence[Item]` when only lists arrive, a `TypedDict` or dataclass to `dict[str, Any]`, a `Literal` or enum to `str` for a fixed set of values, and a concrete class to `object` or `Any`. A hint wider than the code needs is a finding.

**Source:** https://github.com/jprevc/listing-watch-notificators/pull/5#issuecomment-7614000066
