"""``run`` command."""

from __future__ import annotations

import argparse
import asyncio
import json

from ...application import EvalPlatform, RunOutcome
from ...config import EvaluationSuiteConfig, load_suite_config
from ...errors import EvalError
from ..console import print_outcome, progress_printer
from ..context import platform_from_args


def run_config(
    platform: EvalPlatform,
    config: EvaluationSuiteConfig,
    *,
    run_id: str | None,
    output_dir: str | None,
    quiet: bool,
    write_reports: bool,
) -> RunOutcome:
    progress = None if quiet else progress_printer(config.name)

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
    configs = [load_suite_config(path) for path in args.config]
    if args.run_id and len(configs) > 1:
        raise EvalError("--run-id can only be used with a single --config")
    if args.workers < 1:
        raise EvalError("--workers must be >= 1")

    platform = platform_from_args(args)
    outcomes: list[RunOutcome] = []
    try:
        if len(configs) == 1:
            outcomes.append(
                run_config(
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
            print_outcome(outcome)

    trigger_alerts = args.fail_on_alert or any(
        config.alerting.fail_on_alert for config in configs
    )
    if trigger_alerts and any(outcome.alerts for outcome in outcomes):
        return 3
    return 0
