"""Command line: factory-shots compare | publish."""
import argparse
import sys
from pathlib import Path

from .compare import ShotsError, compare
from .publish import publish


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="factory-shots")
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("compare", help="before/after shots of this worktree against the default branch")
    c.add_argument("n", help="issue or PR number, for the log")
    c.add_argument("out_dir", type=Path)
    c.add_argument("pages", nargs="*", help="page names from .factory/shots.toml (default: all)")
    c.add_argument("--state", metavar="SCRIPT", help="run SCRIPT <side> <base-url> <out-dir> against each live server")
    p = sub.add_parser("publish", help="print the Before/After Markdown table")
    p.add_argument("out_dir", type=Path)
    p.add_argument("url_prefix")
    p.add_argument("shots", nargs="+")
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
