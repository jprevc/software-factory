"""CODING_STANDARDS.md: optional parameters are keyword-only. No check enforced it until this one."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP = {"tests", "migrations", ".venv", "templatetags"}  # Django template filters take their arguments by position


def positional_defaults(tree: ast.AST) -> list[tuple[int, str, str]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            args = node.args
            positional = [*args.posonlyargs, *args.args]
            for arg in positional[len(positional) - len(args.defaults):] if args.defaults else []:
                found.append((node.lineno, node.name, arg.arg))
    return found


def test_no_positional_defaults_in_dashboard() -> None:
    bad = []
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP & set(path.relative_to(ROOT).parts):
            continue
        for line, func, arg in positional_defaults(ast.parse(path.read_text())):
            bad.append(f"{path.relative_to(ROOT)}:{line} {func}({arg}=...) needs a bare * before it")
    assert not bad, "\n".join(bad)


def test_the_check_catches_a_positional_default() -> None:
    assert positional_defaults(ast.parse("def f(a, b=1): ...")) == [(1, "f", "b")]
    assert positional_defaults(ast.parse("def f(a, *, b=1): ...")) == []
