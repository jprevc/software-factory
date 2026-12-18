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

## Type hints say what the code does

**Kind:** standard
**Rule:** A type hint tells the reader what the code takes and gives back, and follows the Python typing community's practice: a parameter asks for no more than the body uses, a return names what the caller gets.
**How:** in `CODING_STANDARDS.md`:

    **Type hints say what the code does:** a reader should learn from the signature what the function is for.
    - **Parameters** take the most general type the body actually relies on, so any caller whose argument behaves that way can pass it (the Liskov substitution principle): `Sequence[Item]` if the body only indexes and iterates, `Iterable[Item]` if it only loops, `Mapping[str, Item]` if it only reads. Use `list[Item]` or `dict[str, Item]` only when the body mutates the argument or needs a list's own methods.
    - **Returns** are concrete: `list[Item]`, not `Sequence[Item]` or `Iterable[Item]`, unless the function is a generator.
    - **Never a hint that tells the reader nothing** when a real type is known: no bare `list` or `dict` (give the element types), no `Any` or `object` for a value with a known shape. Use a `TypedDict` or dataclass for a record, a `Literal` or enum for a fixed set of values, a `Protocol` for "anything with these methods", and a named type or `NewType` where a bare `str` or `int` would hide its meaning.
    - `Any` is a last resort for data whose shape is truly unknown, such as parsed JSON before it is validated, with a comment saying why.
    A hint that hides what the code does, or asks for more than the body uses, is a finding.

**Source:** https://github.com/jprevc/listing-watch-notificators/pull/5#issuecomment-7614000066, reworded on https://github.com/jprevc/software-factory/pull/3#discussion_r4884947507

## All Python code is fully annotated

**Kind:** check
**Rule:** Every function in every Python file (source, tests, fixtures, `conftest.py`, scripts, helpers) has type hints on every parameter and its return, enforced by mypy.
**How:** the whole-repo `mypy .` run (see "The whole repo is type-checked") fails on an unannotated function. Where the repo does not already set them, add to `[tool.mypy]`:

    disallow_untyped_defs = true
    disallow_incomplete_defs = true

Executable scripts without a `.py` suffix (`bin/`, `scripts/`, `host/`) count too: the check command lists them by shebang (`#!` line containing `python3`, whatever the path) and passes them to `mypy` beside the `.py` files, so none escapes the run. A test function returns `-> None`; a fixture's parameters and return carry real types. Remove any override that loosens these flags for any module, tests included.

**Source:** https://github.com/jprevc/software-factory/pull/49#discussion_r4892500638, refined on https://github.com/jprevc/software-factory/pull/253#discussion_r4941913053

## A docstring or comment opens with what the code returns

**Kind:** standard
**Rule:** A function's docstring or comment tells the reader, first, what the function returns or does, in plain words, with the result named.
**How:** in `CODING_STANDARDS.md`:

    **A docstring opens with the result:** its first line says what the function returns (or does) in plain words, such as "Returns the time as "14:05", or "Tue 9 Dec 14:05" for another day." A line that only gestures at the shape (`repo -> app`, `HH:MM today, else ...`) or names an implementation detail instead of the result is a finding. Say what `None` or an empty value means when the function can return one.

**Source:** https://github.com/jprevc/software-factory/pull/55#discussion_r4897081567

## Names say what they are, tests included

**Kind:** standard
**Rule:** Every name, not only function names, is in full words, in tests as in code: no one-letter names, abbreviations or shape-only names.
**How:** in `CODING_STANDARDS.md` (replacing any "Clear function names" entry):

    - **Clear names:** every name a reader meets is in full words: functions (private `_name` too), classes, methods, parameters, variables, fixtures, and everything in tests, whose helpers and locals follow the same rule as the code under test. A short or cryptic name (`when`, `_kind_of`, `clock`, `_run`) that the reader must look up is a finding. One-letter names (`r`, `e`, `a`, `s`, `w`), abbreviations (`oks`, `rows` for attempts) and names that say a shape instead of a meaning (`both`, `refreshes`) are findings; name what the value is: `readings`, `eligibility`, `refresh_attempts`, `reading_options`. Only a loop index over a trivial range (`i`) or a conventional `for key, value in ...` pair stays short. Name functions for what they do or return: `format_time_of_day`, not `clock`; `build_run_entry`, not `_run`. Where the name cannot carry the whole intent, a docstring says the rest. Review every name in the diff, test files included, before finishing.

**Source:** https://github.com/jprevc/software-factory/pull/55#discussion_r4897088396, refined on https://github.com/jprevc/listing-watch-spiders/pull/48#discussion_r4961162314 and https://github.com/jprevc/software-factory/pull/326#discussion_r4979998444

## Private module-level functions, not inline ones

**Kind:** standard
**Rule:** A helper lives at module level as a private function (`_name`), not defined inside another function. Every function whose name does not fully state its intent, and every one that does real work, has a docstring saying what it does, private ones too.
**How:** in `CODING_STANDARDS.md`:

    - **Private functions, not inline ones:** a helper is a module-level `_name` function that takes what it needs as arguments, not a function defined inside another function. A nested `def` holding more than a line or two is a finding.
    - **A docstring when the name can't say it all:** a function whose name does not fully state its intent has a docstring, private ones too. A function with several steps, a loop, a retry or process handling, and no docstring, is a finding.

**Source:** https://github.com/jprevc/software-factory/pull/188#discussion_r4920565935, https://github.com/jprevc/software-factory/pull/188#discussion_r4920409502, refined on https://github.com/jprevc/listing-watch-spiders/pull/48#discussion_r4961162314

## Tests are pytest, not unittest

**Kind:** standard
**Rule:** Tests are plain pytest functions with bare `assert`, fixtures and `pytest.mark.parametrize`, not `unittest.TestCase` classes. A Django repo uses pytest-django, not `django.test.TestCase`.
**How:** in `CODING_STANDARDS.md`:

    **Tests are pytest, not unittest:** a test is a module-level `test_*` function using bare `assert`, `pytest.raises`, fixtures (`tmp_path`, `monkeypatch`, `capsys`, `conftest.py`) and `pytest.mark.parametrize`. No `unittest.TestCase` subclasses, `setUp`/`tearDown`, or `self.assert*` calls; in a Django repo, pytest-django's `client`, `django_user_model` and `pytest.mark.django_db` replace `django.test.TestCase`. `unittest.mock` is fine. A new or touched `TestCase` class is a finding.

**Source:** the owner, 2026-12-15 (some factory repos still used unittest)

## Optional and flag parameters are keyword-only

**Kind:** standard
**Rule:** A parameter with a default value, and any boolean or `None`-able option, is keyword-only, so each call site names what it passes.
**How:** in `CODING_STANDARDS.md`:

    **Optional parameters are keyword-only:** a parameter with a default, and any flag or `None`-able option, comes after a bare `*`: `def _trim(text, *, start_at=None, end_after=None)`, called as `_trim(text, start_at=a)`. The leading parameters the function can't do without stay positional. A call that passes an option by position (`_trim(text, a, b)`) is a finding.

**Source:** https://github.com/jprevc/debate-skill/pull/51#discussion_r4926453100

## A record is a dataclass, not a nested tuple or dict type

**Kind:** standard
**Rule:** A value with named parts is a dataclass; a signature does not hold nested containers such as `dict[tuple[str, str], dict[str, tuple[str, set[str]]]]` or a `tuple` read by `[0]`/`[1]`.
**How:** in `CODING_STANDARDS.md`:

    **A record is a dataclass:** a value with named parts is a dataclass (a pydantic model where it validates input), not a tuple read by index or a dict with fixed keys. A hint that nests containers more than one level deep (`dict[K, dict[str, tuple[str, set[str]]]]`) or returns a tuple of unlike things is a finding: name the parts as a dataclass, so the code reads `item.evidence`, not `item[1]`. A short-lived local tuple, such as a `for key, value in ...` pair, stays a tuple. This extends "Type hints say what the code does": the dataclass is the named type for a record.

**Source:** https://github.com/jprevc/debate-skill/pull/51#discussion_r4926463941

## Missing docstrings are a lint error

**Kind:** check
**Rule:** Every public module, class, function and method has a docstring, enforced by ruff's `D1` rules.
**How:** add `"D1"` to `select` in `[tool.ruff.lint]`; the check command and CI run `ruff check`. Tests, migrations and `__init__.py` package markers name what they do, so they are exempt; in a Django repo also ignore `D105`, `D106`, `D107` (magic methods, nested `Meta`, `__init__`). Executable scripts without a `.py` suffix are passed to `ruff check` too (see "All Python code is fully annotated"). For example:

    [tool.ruff.lint]
    select = ["E", "W", "F", "I", "B", "UP", "SIM", "D1"]

    [tool.ruff.lint.per-file-ignores]
    "**/tests/**" = ["D1"]
    "**/migrations/**" = ["D1"]
    "**/__init__.py" = ["D104"]

**Source:** https://github.com/jprevc/software-factory/pull/271#issuecomment-7762937096

## Every Python file, scripts included

**Kind:** standard
**Rule:** Every Python rule binds every Python file, including extension-less scripts.
**How:** in `CODING_STANDARDS.md`:

    **Every Python file, scripts included:** every Python rule here binds every Python file, including extension-less scripts (`bin/`, `scripts/`, `host/`); a finding in a script is a finding like any other. Ruff's `D1` rules enforce the missing docstrings in the check command.

**Source:** https://github.com/jprevc/software-factory/pull/271#issuecomment-7762937096

## Code is not bent for the sake of tests

**Kind:** standard
**Rule:** Production code takes no extra parameter, protocol, hook or layer whose only purpose is to let a test swap something in. The test conforms to the code (e.g. by using `monkeypatch`), and not the other way around.
**How:** in `CODING_STANDARDS.md`:

    **Tests conform to the code:** never add complexity to code just so a test can reach it: no constructor parameter, protocol or indirection that only a test uses (dependency injection for testing). The test conforms to the code, and not the other way around (e.g. by using `monkeypatch` to patch the real dependency: `monkeypatch.setattr(module, "HttpSource", FakeSource)`). An injection point that production code also uses stays. A parameter or abstraction whose only caller outside the definition is a test is a finding.

**Source:** https://github.com/jprevc/listing-watch-spiders/pull/48#discussion_r4961182550

## Every CLI prints a useful `--help`

**Kind:** standard
**Rule:** Every command-line program, argparse or Django management command, describes itself: the parser has a `description`, each subcommand has a `help` line and a `description`, and every argument has `help` text. `--help` then reads as documentation.
**How:** Add this to `CODING_STANDARDS.md`:

    - **A CLI explains itself in `--help`:** every `ArgumentParser` (and every Django `BaseCommand`, through `help` and `add_arguments`) has a `description`; every subparser has `help=` and `description=`; every `add_argument` has `help=` (say what the value is, its unit or choices, and its default). An argument or subcommand without help text is a finding. Run `--help` for the command and each subcommand, and read the output.

**Source:** https://github.com/jprevc/software-factory/pull/329#discussion_r4980511569
