"""``list-runs`` and ``show-run`` commands."""

from __future__ import annotations

import argparse
import json

from ...errors import EvalError
from ..console import format_time, pct
from ..context import platform_from_args


def cmd_list_runs(args: argparse.Namespace) -> int:
    platform = platform_from_args(args)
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
    print(
        f"{'RUN ID':<48} {'TASK':<26} {'AGENT HARNESS':<18} {'STATUS':<10} {'PASS':>8} STARTED"
    )
    for run in runs:
        pass_rate = pct(run.summary.pass_rate) if run.summary else "-"
        print(
            f"{run.id:<48} {run.task_name[:25]:<26} {run.target_name[:17]:<18} "
            f"{run.status:<10} {pass_rate:>8} {format_time(run.started_at)}"
        )
    return 0


def cmd_show_run(args: argparse.Namespace) -> int:
    platform = platform_from_args(args)
    try:
        run = platform.get_run(args.run_id)
        if run is None:
            raise EvalError(f"run not found: {args.run_id}")
        results = platform.get_trials(args.run_id)
    finally:
        platform.close()
    if args.json:
        payload = run.model_dump(mode="json")
        payload["trials"] = [trial.model_dump(mode="json") for trial in results]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"Run:      {run.id}")
    print(f"Task:     {run.task_name}")
    print(f"Agent harness: {run.target_name}")
    print(f"Status:   {run.status}")
    print(f"Started:  {format_time(run.started_at)}")
    print(f"Duration: {run.duration_s:.2f}s")
    if run.error:
        print(f"Error:    {run.error}")
    if run.summary:
        summary = run.summary
        print(f"Passed:   {summary.passed}/{summary.total} ({pct(summary.pass_rate)})")
        print(f"Score:    {summary.overall_score:.4f}")
        print("Metrics:")
        for metric in summary.metrics:
            print(
                f"  - {metric.metric}: pass {pct(metric.pass_rate)} "
                f"({metric.passed}/{metric.count}), mean {metric.mean_score:.4f}"
            )
        for alert in summary.alerts:
            print(f"ALERT: {alert.message}")
    failures = [trial for trial in results if not trial.passed]
    print(f"Failed trials: {len(failures)}")
    for trial in failures[:10]:
        print(f"  - {trial.task.id}: {trial.agent_harness.error or 'metric failure'}")
    return 0
