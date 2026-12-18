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
- **Every Python file, scripts included:** every Python rule here binds every Python file, including the extension-less scripts in `bin/`, `host/` and `scripts/`; a finding in a script is a finding like any other. Ruff's `D1` rules enforce the missing docstrings in `scripts/check`.
- **A docstring opens with the result:** its first line says what the function returns (or does) in plain words, such as "Returns the time as "14:05", or "Tue 9 Dec 14:05" for another day." A line that only gestures at the shape (`repo -> app`, `HH:MM today, else ...`) or names an implementation detail instead of the result is a finding. Say what `None` or an empty value means when the function can return one.
- **Clear names:** every name a reader meets is in full words: functions (private `_name` too), classes, methods, parameters, variables, fixtures, and everything in tests, whose helpers and locals follow the same rule as the code under test. A short or cryptic name (`when`, `_kind_of`, `clock`, `_run`) that the reader must look up is a finding. One-letter names (`r`, `e`, `a`, `s`, `w`), abbreviations (`kw`, `oks`, `rows` for attempts) and names that say a shape instead of a meaning (`both`, `refreshes`) are findings; name what the value is: `readings`, `eligibility`, `refresh_attempts`, `reading_options`. Only a loop index over a trivial range (`i`) or a conventional `for key, value in ...` pair stays short. Name functions for what they do or return: `format_time_of_day`, not `clock`; `build_run_entry`, not `_run`. Where the name cannot carry the whole intent, a docstring says the rest. Review every name in the diff, test files included, before finishing.
- **Private functions, not inline ones:** a helper is a module-level `_name` function that takes what it needs as arguments, not a `def` inside another function. A nested `def` holding more than a line or two is a finding. Test-local fakes and stubs may stay nested.
- **A docstring when the name can't say it all:** a function whose name does not fully state its intent has a docstring, private ones too, since Ruff skips them. Any function that does real work needs one too: a function with several steps, a loop, a retry or process handling, and no docstring, is a finding. The docstring opens with the result, as the rule above requires.
- **Screenshots from the script:** before/after screenshots come from `scripts/compare`, documented in `docs/agents/screenshots.md`. Run it; extend it when a page it doesn't cover changes. Write no one-off screenshot script.
- **A record is a dataclass, not a dict or tuple:** a value with named parts is a dataclass (or a pydantic model where it validates input), not a tuple read by index or a `dict[str, ...]` with fixed keys. A plain dict stays for keys that come from data, such as labels. A function returning or taking a fixed-key dict is a finding. So is a hint that nests containers more than one level deep (`dict[K, dict[str, tuple[str, set[str]]]]`) or returns a tuple of unlike things: name the parts as a dataclass, so the code reads `item.evidence`, not `item[1]`. A short-lived local tuple, such as a `for key, value in ...` pair, stays a tuple. Turn a record into a dict only at the edge that serialises it (`asdict`).
- **Optional parameters are keyword-only:** a parameter with a default, and any flag or `None`-able option, comes after a bare `*`: `def _trim(text, *, start_at=None, end_after=None)`, called as `_trim(text, start_at=a)`. The leading parameters the function can't do without stay positional. A call that passes an option by position (`_trim(text, a, b)`) is a finding.
- **Tests conform to the code:** never add complexity to code just so a test can reach it: no constructor parameter, protocol or indirection that only a test uses (dependency injection for testing). The test conforms to the code, and not the other way around (e.g. by using `monkeypatch` to patch the real dependency: `monkeypatch.setattr(module, "HttpSource", FakeSource)`). An injection point that production code also uses stays. A parameter or abstraction whose only caller outside the definition is a test is a finding.
