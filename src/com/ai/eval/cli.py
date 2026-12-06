"""Command line interface for xie-ai-eval."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import TaskConfig, load_task_config
from .errors import EvalError
from .models import RunRecord, SampleResult
from .service import EvalPlatform, RunOutcome

DEFAULT_DB = ".xie-eval/eval.db"


def _format_time(timestamp: float | None) -> str:
    if timestamp is None:
        return "-"
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _progress_printer(task_name: str):
    def callback(completed: int, total: int, result: SampleResult) -> None:
        status = "PASS" if result.passed else ("SKIP" if result.target.status == "skipped" else "FAIL")
        metrics = " ".join(
            f"{metric.metric}={metric.score:.2f}" for metric in result.metrics
        )
        print(
            f"[{task_name}] {completed}/{total} {result.sample.id} {status} {metrics}".rstrip(),
            flush=True,
        )

    return callback


def _print_outcome(outcome: RunOutcome) -> None:
    summary = outcome.run.summary
    print("")
    print(f"Run:       {outcome.run.id}")
    print(f"Task:      {outcome.run.task_name}")
    print(f"Target:    {outcome.run.target_name}")
    print(f"Status:    {outcome.run.status}")
    if summary is not None:
        print(f"Samples:   {summary.passed}/{summary.total} passed ({_pct(summary.pass_rate)})")
        print(f"Score:     {summary.overall_score:.4f}")
        print(
            f"Latency:   avg {summary.avg_latency_ms:.1f} ms, p95 {summary.p95_latency_ms:.1f} ms"
        )
        print(f"Cost:      {summary.total_tokens} tokens, ${summary.total_cost_usd:.6f}")
        for alert in summary.alerts:
            print(f"ALERT:     {alert.message}", file=sys.stderr)
    for name, path in outcome.artifacts.items():
        print(f"{name}: {path}")


def _run_config(
    platform: EvalPlatform,
    config: TaskConfig,
    *,
    run_id: str | None,
    output_dir: str | None,
    quiet: bool,
    write_reports: bool,
) -> RunOutcome:
    progress = None if quiet else _progress_printer(config.name)
    import asyncio

    return asyncio.run(
        platform.run_task(
            config,
            run_id=run_id,
            output_dir=output_dir,
            progress=progress,
            write_reports=write_reports,
        )
    )


def cmd_run(args: argparse.Namespace) -> int:
    configs = [load_task_config(path) for path in args.config]
    if args.run_id and len(configs) > 1:
        raise EvalError("--run-id can only be used with a single --config")
    if args.workers < 1:
        raise EvalError("--workers must be >= 1")

    platform = EvalPlatform(args.db)
    outcomes: list[RunOutcome] = []
    try:
        if len(configs) == 1:
            outcomes.append(
                _run_config(
                    platform,
                    configs[0],
                    run_id=args.run_id,
                    output_dir=args.output_dir,
                    quiet=args.quiet or args.json,
                    write_reports=not args.no_report,
                )
            )
        else:
            import asyncio

            outcomes = asyncio.run(
                platform.run_tasks(
                    configs,
                    workers=args.workers,
                    output_dir=args.output_dir,
                    write_reports=not args.no_report,
                )
            )
    finally:
        platform.close()

    if args.json:
        payload = [
            {
                "run_id": outcome.run.id,
                "task": outcome.run.task_name,
                "target": outcome.run.target_name,
                "status": outcome.run.status,
                "summary": (
                    outcome.run.summary.model_dump(mode="json")
                    if outcome.run.summary
                    else None
                ),
                "artifacts": outcome.artifacts,
            }
            for outcome in outcomes
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for outcome in outcomes:
            _print_outcome(outcome)

    trigger_alerts = args.fail_on_alert or any(
        config.alerting.fail_on_alert for config in configs
    )
    if trigger_alerts and any(outcome.alerts for outcome in outcomes):
        return 3
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    platform = EvalPlatform(args.db)
    try:
        comparison, artifacts = platform.compare(
            args.baseline, args.candidate, output_dir=args.out_dir
        )
    finally:
        platform.close()

    summary = comparison["summary"]
    if args.json:
        print(json.dumps(comparison, ensure_ascii=False, indent=2))
    else:
        base = comparison["baseline"]
        cand = comparison["candidate"]
        print(f"Baseline:  {base['run_id']}  pass={_pct(base['pass_rate'])}  score={base['overall_score']:.4f}")
        print(f"Candidate: {cand['run_id']}  pass={_pct(cand['pass_rate'])}  score={cand['overall_score']:.4f}")
        print(
            f"Delta:     pass={summary['pass_rate_delta']:+.2%}  "
            f"score={summary['overall_score_delta']:+.4f}  "
            f"verdict={summary['verdict']}"
        )
        print(
            f"Samples:   improved={summary['improved_count']}  "
            f"regressed={summary['regressed_count']}  "
            f"unchanged={summary['unchanged_count']}"
        )
        for name, path in artifacts.items():
            print(f"{name}: {path}")
    if args.fail_on_regression and summary["verdict"] == "regression":
        return 3
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    formats = tuple(item.strip() for item in args.formats.split(",") if item.strip())
    unknown = set(formats) - {"md", "html", "csv"}
    if unknown:
        raise EvalError(f"unknown report formats: {', '.join(sorted(unknown))}")
    platform = EvalPlatform(args.db)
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
    platform = EvalPlatform(args.db)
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
        count = sum(1 for line in exported.read_text(encoding="utf-8").splitlines() if line.strip())
        print(f"exported {count} sample(s) to {content}")
    else:
        print(content, end="")
    return 0


def cmd_list_runs(args: argparse.Namespace) -> int:
    platform = EvalPlatform(args.db)
    try:
        runs = platform.list_runs(limit=args.limit)
    finally:
        platform.close()
    if args.json:
        print(
            json.dumps(
                [run.model_dump(mode="json") for run in runs],
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if not runs:
        print("No runs found.")
        return 0
    print(f"{'RUN ID':<48} {'TASK':<26} {'TARGET':<18} {'STATUS':<10} {'PASS':>8} STARTED")
    for run in runs:
        pass_rate = _pct(run.summary.pass_rate) if run.summary else "-"
        print(
            f"{run.id:<48} {run.task_name[:25]:<26} {run.target_name[:17]:<18} "
            f"{run.status:<10} {pass_rate:>8} {_format_time(run.started_at)}"
        )
    return 0


def cmd_show_run(args: argparse.Namespace) -> int:
    platform = EvalPlatform(args.db)
    try:
        run = platform.get_run(args.run_id)
        if run is None:
            raise EvalError(f"run not found: {args.run_id}")
        results = platform.get_samples(args.run_id)
    finally:
        platform.close()
    if args.json:
        payload = run.model_dump(mode="json")
        payload["samples"] = [sample.model_dump(mode="json") for sample in results]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"Run:      {run.id}")
    print(f"Task:     {run.task_name}")
    print(f"Target:   {run.target_name}")
    print(f"Status:   {run.status}")
    print(f"Started:  {_format_time(run.started_at)}")
    print(f"Duration: {run.duration_s:.2f}s")
    if run.error:
        print(f"Error:    {run.error}")
    if run.summary:
        summary = run.summary
        print(f"Passed:   {summary.passed}/{summary.total} ({_pct(summary.pass_rate)})")
        print(f"Score:    {summary.overall_score:.4f}")
        print("Metrics:")
        for metric in summary.metrics:
            print(
                f"  - {metric.metric}: pass {_pct(metric.pass_rate)} "
                f"({metric.passed}/{metric.count}), mean {metric.mean_score:.4f}"
            )
        for alert in summary.alerts:
            print(f"ALERT: {alert.message}")
    failures = [sample for sample in results if not sample.passed]
    print(f"Failed samples: {len(failures)}")
    for sample in failures[:10]:
        print(f"  - {sample.sample.id}: {sample.target.error or 'metric failure'}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).expanduser().resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    examples = Path(__file__).resolve().parents[2] / "examples"
    config_dir = examples / "configs"
    required = [
        config_dir / "react_baseline.yaml",
        config_dir / "react_candidate.yaml",
        config_dir / "rag_baseline.yaml",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise EvalError(
            "demo configs not found (run from a source checkout): " + ", ".join(missing)
        )

    configs = [load_task_config(path) for path in required]
    for config in configs:
        config.output_dir = str(workdir / "runs")

    db_path = workdir / "eval.db"
    platform = EvalPlatform(db_path)
    outcomes: list[RunOutcome] = []
    try:
        import asyncio

        for config in configs[:2]:
            outcomes.append(
                asyncio.run(
                    platform.run_task(
                        config,
                        progress=_progress_printer(config.name),
                    )
                )
            )
        for outcome in outcomes:
            _print_outcome(outcome)
        comparison, artifacts = platform.compare(
            outcomes[0].run.id,
            outcomes[1].run.id,
            output_dir=workdir / "comparisons",
        )
        rag_outcome = asyncio.run(
            platform.run_task(
                configs[2],
                progress=_progress_printer(configs[2].name),
            )
        )
    finally:
        platform.close()

    _print_outcome(rag_outcome)
    print("")
    print("A/B comparison (baseline vs candidate):")
    summary = comparison["summary"]
    print(
        f"  verdict={summary['verdict']} improved={summary['improved_count']} "
        f"regressed={summary['regressed_count']} "
        f"pass_delta={summary['pass_rate_delta']:+.2%}"
    )
    for name, path in artifacts.items():
        print(f"{name}: {path}")
    print(f"Workdir: {workdir}")
    print(f"Database: {db_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xie-eval",
        description="xie-ai-eval: a lightweight enterprise AI evaluation platform.",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help=f"SQLite database path (default: {DEFAULT_DB})")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run one or more evaluation tasks")
    run.add_argument("-c", "--config", action="append", required=True, help="task config path (repeatable)")
    run.add_argument("--run-id", help="explicit run id (single config only)")
    run.add_argument("--output-dir", help="override artifact output directory")
    run.add_argument("--workers", type=int, default=1, help="parallel tasks when multiple configs are given")
    run.add_argument("--no-report", action="store_true", help="skip report files")
    run.add_argument("--fail-on-alert", action="store_true", help="exit 3 if any alert threshold is breached")
    run.add_argument("--quiet", action="store_true", help="disable per-sample progress output")
    run.add_argument("--json", action="store_true", help="print machine-readable JSON")
    run.set_defaults(func=cmd_run)

    compare = subparsers.add_parser("compare", help="compare a baseline and a candidate run")
    compare.add_argument("baseline", help="baseline run id")
    compare.add_argument("candidate", help="candidate run id")
    compare.add_argument("--out-dir", default="comparisons", help="comparison output directory")
    compare.add_argument("--fail-on-regression", action="store_true", help="exit 3 when the candidate regresses")
    compare.add_argument("--json", action="store_true", help="print machine-readable JSON")
    compare.set_defaults(func=cmd_compare)

    report = subparsers.add_parser("report", help="regenerate reports for a stored run")
    report.add_argument("run_id")
    report.add_argument("--out-dir", help="output directory")
    report.add_argument("--formats", default="md,html,csv", help="comma-separated formats: md,html,csv")
    report.set_defaults(func=cmd_report)

    badcases = subparsers.add_parser("badcases", help="export failing samples as a regression JSONL")
    badcases.add_argument("run_id")
    badcases.add_argument("-o", "--output", help="output JSONL path (default: stdout)")
    badcases.add_argument("--include-passed", action="store_true", help="export all samples")
    badcases.add_argument("--limit", type=int, default=None, help="maximum number of samples")
    badcases.set_defaults(func=cmd_badcases)

    list_runs = subparsers.add_parser("list-runs", help="list stored runs")
    list_runs.add_argument("--limit", type=int, default=50)
    list_runs.add_argument("--json", action="store_true")
    list_runs.set_defaults(func=cmd_list_runs)

    show = subparsers.add_parser("show-run", help="show one stored run")
    show.add_argument("run_id")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=cmd_show_run)

    demo = subparsers.add_parser("demo", help="run the offline demo (baseline, candidate and RAG)")
    demo.add_argument("--workdir", default="demo-output", help="demo working directory")
    demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except EvalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
