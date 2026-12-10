"""``report`` and ``badcases`` commands."""

from __future__ import annotations

import argparse
from pathlib import Path

from ...errors import EvalError
from ..context import platform_from_args


def cmd_report(args: argparse.Namespace) -> int:
    formats = tuple(item.strip() for item in args.formats.split(",") if item.strip())
    unknown = set(formats) - {"md", "html", "csv"}
    if unknown:
        raise EvalError(f"unknown report formats: {', '.join(sorted(unknown))}")
    platform = platform_from_args(args)
    try:
        artifacts = platform.write_reports(
            args.run_id, output_dir=args.out_dir, formats=formats
        )
    finally:
        platform.close()
    for name, path in artifacts.items():
        print(f"{name}: {path}")
    return 0


def cmd_badcases(args: argparse.Namespace) -> int:
    platform = platform_from_args(args)
    try:
        content = platform.export_badcases(
            args.run_id,
            output=args.output,
            include_passed=args.include_passed,
            limit=args.limit,
        )
    finally:
        platform.close()
    if args.output:
        exported = Path(content)
        count = sum(
            1
            for line in exported.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
        print(f"exported {count} sample(s) to {content}")
    else:
        print(content, end="")
    return 0
