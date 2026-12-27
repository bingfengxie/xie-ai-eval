#!/usr/bin/env python3
"""Convert evaluation task files between JSON (array) and JSONL (one per line).

Usage:
    python scenarios/json_tools.py toJson  -s tasks.jsonl -t tasks.json
    python scenarios/json_tools.py toJsonl -s tasks.json  -t tasks.jsonl

Shorthand (target derives from the source extension):
    python scenarios/json_tools.py toJson  tasks.jsonl
    python scenarios/json_tools.py toJsonl tasks.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_TARGET_SUFFIX = {"toJson": ".json", "toJsonl": ".jsonl"}


def read_jsonl(path: Path) -> list[Any]:
    rows: list[Any] = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSONL row: {exc}") from exc
    return rows


def read_json(path: Path) -> list[Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ValueError(
            f"{path}: JSON content must be an array of tasks, got {type(data).__name__}"
        )
    return data


def write_jsonl(path: Path, rows: list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: Path, rows: list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _resolve_source(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Path:
    if args.source and args.source_pos and args.source != args.source_pos:
        parser.error("source given both positionally and via -s/--source")
    raw = args.source or args.source_pos
    if not raw:
        parser.error("source file is required (positional or -s/--source)")
    return Path(raw)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert task data between JSON array and JSONL."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("toJson", "convert JSONL to a JSON array"),
        ("toJsonl", "convert a JSON array to JSONL"),
    ):
        sub = subparsers.add_parser(command, help=help_text)
        sub.add_argument("source_pos", nargs="?", metavar="SOURCE")
        sub.add_argument("-s", "--source", metavar="PATH")
        sub.add_argument("-t", "--target", metavar="PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    source = _resolve_source(args, parser)

    expected_suffix = ".jsonl" if args.command == "toJson" else ".json"
    if source.suffix.lower() != expected_suffix:
        parser.error(
            f"{args.command} expects a {expected_suffix} source, got {source}"
        )
    if not source.is_file():
        print(f"error: source file not found: {source}", file=sys.stderr)
        return 1

    target = (
        Path(args.target)
        if args.target
        else source.with_suffix(_TARGET_SUFFIX[args.command])
    )
    if target.resolve() == source.resolve():
        parser.error("target must differ from source")

    try:
        rows = read_jsonl(source) if args.command == "toJson" else read_json(source)
        if args.command == "toJson":
            write_json(target, rows)
        else:
            write_jsonl(target, rows)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"{source} -> {target} ({len(rows)} task(s))")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
