"""Command line: factory-shots compare | publish."""
import argparse
import sys
from pathlib import Path

from .compare import ShotsError, compare
from .publish import publish


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="factory-shots", description="Take before/after screenshots of the dashboard for a PR, and turn them into the Markdown table for its Evidence.")
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser(
        "compare",
        help="before/after shots of this worktree against the default branch",
        description="Take each page from .factory/shots.toml on the default branch (before) and on this worktree (after), and write the shots to out_dir.",
    )
    c.add_argument("n", help="issue or PR number, for the log")
    c.add_argument("out_dir", type=Path, help="directory the shots are written to, as before/ and after/ subdirectories of PNG files")
    c.add_argument("pages", nargs="*", help="page names from .factory/shots.toml (default: all)")
    c.add_argument("--state", metavar="SCRIPT", help="run SCRIPT <side> <base-url> <out-dir> against each live server")
    p = sub.add_parser(
        "publish",
        help="print the Before/After Markdown table",
        description="Print a Markdown table of Before and After image links for the given shots, to paste into a PR's Evidence.",
    )
    p.add_argument("out_dir", type=Path, help="directory `compare` wrote the shots to; each shot must exist in its after/ subdirectory")
    p.add_argument("url_prefix", help="URL the shots are published at; the table links to <url_prefix>/before/<shot> and <url_prefix>/after/<shot>")
    p.add_argument("shots", nargs="+", help="shot file names (for example home.png) to put in the table; at least one")
    args = ap.parse_args(argv)
    try:
        if args.command == "compare":
            compare(args.n, args.out_dir, args.pages, state=args.state)
        else:
            print(publish(args.out_dir, args.url_prefix, args.shots))
    except ShotsError as e:
        print(f"factory-shots: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
