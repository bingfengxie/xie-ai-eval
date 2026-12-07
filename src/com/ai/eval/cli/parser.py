"""Argument parser for the ``xie-eval`` CLI."""

from __future__ import annotations

import argparse

from .commands.compare import cmd_compare
from .commands.demo import cmd_demo
from .commands.inspect import cmd_list_runs, cmd_show_run
from .commands.reports import cmd_badcases, cmd_report
from .commands.run import cmd_run

DEFAULT_DB = ".xie-eval/eval.db"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xie-eval",
        description="xie-ai-eval: a lightweight enterprise AI evaluation platform.",
    )
    parser.add_argument(
        "--db", default=DEFAULT_DB, help=f"SQLite database path (default: {DEFAULT_DB})"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run one or more evaluation tasks")
    run.add_argument(
        "-c",
        "--config",
        action="append",
        required=True,
        help="task config path (repeatable)",
    )
    run.add_argument("--run-id", help="explicit run id (single config only)")
    run.add_argument("--output-dir", help="override artifact output directory")
    run.add_argument(
        "--workers",
        type=int,
        default=1,
        help="parallel tasks when multiple configs are given",
    )
    run.add_argument("--no-report", action="store_true", help="skip report files")
    run.add_argument(
        "--fail-on-alert",
        action="store_true",
        help="exit 3 if any alert threshold is breached",
    )
    run.add_argument(
        "--quiet", action="store_true", help="disable per-sample progress output"
    )
    run.add_argument("--json", action="store_true", help="print machine-readable JSON")
    run.set_defaults(func=cmd_run)

    compare = subparsers.add_parser(
        "compare", help="compare a baseline and a candidate run"
    )
    compare.add_argument("baseline", help="baseline run id")
    compare.add_argument("candidate", help="candidate run id")
    compare.add_argument(
        "--out-dir", default="comparisons", help="comparison output directory"
    )
    compare.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="exit 3 when the candidate regresses",
    )
    compare.add_argument(
        "--json", action="store_true", help="print machine-readable JSON"
    )
    compare.set_defaults(func=cmd_compare)

    report = subparsers.add_parser("report", help="regenerate reports for a stored run")
    report.add_argument("run_id")
    report.add_argument("--out-dir", help="output directory")
    report.add_argument(
        "--formats", default="md,html,csv", help="comma-separated formats: md,html,csv"
    )
    report.set_defaults(func=cmd_report)

    badcases = subparsers.add_parser(
        "badcases", help="export failing samples as a regression JSONL"
    )
    badcases.add_argument("run_id")
    badcases.add_argument("-o", "--output", help="output JSONL path (default: stdout)")
    badcases.add_argument(
        "--include-passed", action="store_true", help="export all samples"
    )
    badcases.add_argument(
        "--limit", type=int, default=None, help="maximum number of samples"
    )
    badcases.set_defaults(func=cmd_badcases)

    list_runs = subparsers.add_parser("list-runs", help="list stored runs")
    list_runs.add_argument("--limit", type=int, default=50)
    list_runs.add_argument("--json", action="store_true")
    list_runs.set_defaults(func=cmd_list_runs)

    show = subparsers.add_parser("show-run", help="show one stored run")
    show.add_argument("run_id")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=cmd_show_run)

    demo = subparsers.add_parser(
        "demo", help="run the offline demo (baseline, candidate and RAG)"
    )
    demo.add_argument("--workdir", default="demo-output", help="demo working directory")
    demo.set_defaults(func=cmd_demo)

    return parser
