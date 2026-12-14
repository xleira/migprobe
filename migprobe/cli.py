"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .report import render_json, render_text
from .rules import RULES
from .runner import MigrationError, check


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="migprobe",
        description=(
            "Apply SQLite migrations to a throwaway database and report what broke: "
            "data loss, lost indexes and triggers, failed statements, orphaned rows."
        ),
    )
    parser.add_argument("--version", action="version", version=f"migprobe {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    check_parser = subparsers.add_parser(
        "check",
        help="apply migrations and report problems",
        description="Apply migrations to a throwaway copy of your database and report problems.",
    )
    check_parser.add_argument(
        "paths",
        nargs="*",
        help="migration files or directories of .sql files, applied in order (default: migrations/)",
    )
    check_parser.add_argument(
        "--db",
        metavar="FILE",
        help="SQLite database to start from; a copy is used and the original is never modified",
    )
    check_parser.add_argument(
        "--schema",
        metavar="FILE",
        help="SQL file describing the schema before these migrations (alternative to --db)",
    )
    check_parser.add_argument(
        "--seed",
        action="store_true",
        help="fill empty tables with synthetic rows so the data-loss checks have data",
    )
    check_parser.add_argument(
        "--rows",
        type=int,
        default=3,
        metavar="N",
        help="rows per empty table when seeding (default 3)",
    )
    check_parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    check_parser.add_argument(
        "--verbose", "-v", action="store_true", help="also show notes"
    )
    check_parser.add_argument(
        "--fail-on",
        choices=["error", "warning", "never"],
        default="error",
        help="which severity makes the command exit 1 (default: error)",
    )
    check_parser.add_argument(
        "--no-color", action="store_true", help="disable colour output"
    )

    subparsers.add_parser("rules", help="list the rules and what they mean")

    return parser


def _resolve_paths(raw: List[str]) -> List[Path]:
    if raw:
        return [Path(item) for item in raw]
    default = Path("migrations")
    if default.is_dir():
        return [default]
    raise MigrationError(
        "no migration paths given and no migrations/ directory here; "
        "pass files or a directory, for example: migprobe check db/migrations"
    )


def _exit_code(result, fail_on: str) -> int:
    if fail_on == "never":
        return 0
    if fail_on == "warning":
        return 1 if result.count("error") or result.count("warning") else 0
    return 1 if result.count("error") else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "rules":
        width = max(len(rule.code) for rule in RULES)
        for rule in RULES:
            print(f"{rule.code:<{width}}  {rule.severity:<8} {rule.title}")
            print(f"{'':<{width}}  {rule.detail}")
            print()
        return 0

    if args.command != "check":
        parser.print_help()
        return 2

    try:
        paths = _resolve_paths(args.paths)
        result = check(
            paths,
            base_db=args.db,
            schema_sql=args.schema,
            seed_rows=args.rows if args.seed else 0,
        )
    except MigrationError as exc:
        print(f"migprobe: {exc}", file=sys.stderr)
        return 2

    if args.json:
        render_json(result)
    else:
        color = sys.stdout.isatty() and not args.no_color
        render_text(result, verbose=args.verbose, color=color)

    return _exit_code(result, args.fail_on)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
