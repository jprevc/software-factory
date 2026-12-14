"""The Before/After Markdown table for a PR's Evidence."""
from pathlib import Path

from .compare import ShotsError


def publish(out: Path, prefix: str, shots: list[str]) -> str:
    prefix = prefix.rstrip("/")
    rows = ["| Shot | Before | After |", "| --- | --- | --- |"]
    for shot in shots:
        if not (out / "after" / shot).is_file():
            raise ShotsError(f"no after shot {shot}")
        before = f"![before {shot}]({prefix}/before/{shot})" if (out / "before" / shot).is_file() else "new"
        rows.append(f"| {shot.removesuffix('.png')} | {before} | ![after {shot}]({prefix}/after/{shot}) |")
    return "\n".join(rows)
