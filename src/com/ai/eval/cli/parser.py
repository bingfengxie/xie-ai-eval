"""Argument parser for the ``xie-eval`` CLI."""

from __future__ import annotations

import argparse

from .commands.compare import cmd_compare
from .commands.initdb import cmd_init_db
from .commands.inspect import cmd_list_runs, cmd_show_run
from .commands.otel import cmd_otlp_server, cmd_show_trace, cmd_traces
from .commands.reconcile import cmd_reconcile
from .commands.reports import cmd_badcases, cmd_report
from .commands.run import cmd_run
from .commands.validate import cmd_validate_suite


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xie-eval",
        description="xie-ai-eval: a lightweight enterprise AI evaluation platform.",
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help=(
            "PostgreSQL connection string (default: XIE_EVAL_DATABASE_URL or "
            "postgresql://act:act@127.0.0.1:5432/xie_eval)"
        ),
    )
    parser.add_argument(
        "--log-level",
        default=None,
        help="file log level (default: XIE_EVAL_LOG_LEVEL or INFO)",
    )
    parser.add_argument(
        "--log-dir",
        default=None,
        help="log directory (default: XIE_EVAL_LOG_DIR or <project>/logs)",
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
        "--quiet", action="store_true", help="disable per-trial progress output"
    )
    run.add_argument("--json", action="store_true", help="print machine-readable JSON")
    run.set_defaults(func=cmd_run)

    validate = subparsers.add_parser(
        "validate-suite",
        help="validate a suite against Task reference solutions without running an Agent",
    )
    validate.add_argument(
        "-c",
        "--config",
        required=True,
        help="suite config path",
    )
    validate.add_argument(
        "--require-all",
        action="store_true",
        help="exit 1 if any Task has no reference_solution",
    )
    validate.add_argument("--json", action="store_true", help="print machine-readable JSON")
    validate.set_defaults(func=cmd_validate_suite)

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

    reconcile = subparsers.add_parser(
        "reconcile",
        help="attach later /resume traces to pending HITL trials",
    )
    reconcile.add_argument("--run-id", required=True)
    reconcile.add_argument(
        "--watch",
        action="store_true",
        help="keep polling until no pending HITL trials remain",
    )
    reconcile.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="polling interval in seconds when --watch is used",
    )
    reconcile.add_argument(
        "--no-report", action="store_true", help="skip regenerating report files"
    )
    reconcile.set_defaults(func=cmd_reconcile)

    report = subparsers.add_parser("report", help="regenerate reports for a stored run")
    report.add_argument("run_id")
    report.add_argument("--out-dir", help="output directory")
    report.add_argument(
        "--formats", default="md,html,csv", help="comma-separated formats: md,html,csv"
    )
    report.set_defaults(func=cmd_report)

    badcases = subparsers.add_parser(
        "badcases", help="export failing trials as a regression JSONL"
    )
    badcases.add_argument("run_id")
    badcases.add_argument("-o", "--output", help="output JSONL path (default: stdout)")
    badcases.add_argument(
        "--include-passed", action="store_true", help="export all trials"
    )
    badcases.add_argument(
        "--limit", type=int, default=None, help="maximum number of trials"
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

    otlp = subparsers.add_parser(
        "otlp-server", help="receive standard OTLP/HTTP traces and persist them"
    )
    otlp.add_argument("--host", default="0.0.0.0", help="bind host (default: 0.0.0.0)")
    otlp.add_argument("--port", type=int, default=4318, help="bind port (default: 4318)")
    otlp.add_argument(
        "--path",
        action="append",
        dest="paths",
        help="accepted trace path (repeatable, default: /v1/traces and /otel/v1/traces)",
    )
    otlp.add_argument("--auth-token", help="require this token on ingest/query requests")
    otlp.add_argument("--auth-header", default="authorization")
    otlp.add_argument("--auth-scheme", default="Bearer", help="prefix stripped from the auth header")
    otlp.add_argument("--quiet", action="store_true", help="log only ingested batches")
    otlp.set_defaults(func=cmd_otlp_server)

    traces = subparsers.add_parser("traces", help="list received OTLP traces")
    traces.add_argument("--limit", type=int, default=50)
    traces.add_argument("--service", help="filter by service.name")
    traces.add_argument("--json", action="store_true")
    traces.set_defaults(func=cmd_traces)

    show_trace = subparsers.add_parser("show-trace", help="inspect one received OTLP trace")
    show_trace.add_argument("trace_id")
    show_trace.add_argument("--json", action="store_true")
    show_trace.set_defaults(func=cmd_show_trace)

    init_db = subparsers.add_parser(
        "init-db", help="create the configured database and schema if missing"
    )
    init_db.set_defaults(func=cmd_init_db)

    return parser
