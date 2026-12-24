"""Console formatting and progress output."""

from __future__ import annotations

import sys
from datetime import datetime

from ..application import RunOutcome, SuiteValidationOutcome
from ..domain import TrialResult


def format_time(timestamp: float | None) -> str:
    if timestamp is None:
        return "-"
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def progress_printer(task_name: str):
    def callback(completed: int, total: int, result: TrialResult) -> None:
        trial_status = result.agent_harness.status
        if trial_status == "hitl_pending":
            status = "HITL"
        elif trial_status == "hitl_expired":
            status = "EXPIRED"
        elif trial_status == "hitl_cancelled":
            status = "HITL_CANCEL"
        elif result.passed:
            status = "PASS"
        elif trial_status == "skipped":
            status = "SKIP"
        else:
            status = "FAIL"
        metrics = " ".join(
            f"{metric.metric}={metric.score:.2f}" for metric in result.metrics
        )
        detail = result.agent_harness.error or ""
        hitl = result.agent_harness.hitl
        hitl_suffix = ""
        if hitl is not None:
            tool_names = ",".join(
                str(call.get("name"))
                for call in hitl.tool_calls
                if call.get("name")
            )
            hitl_suffix = f" hitl={hitl.state}"
            if tool_names:
                hitl_suffix += f" tools={tool_names}"
            chain_size = len(result.agent_harness.hitl_chain)
            if chain_size > 1:
                hitl_suffix += f" rounds={chain_size}"
            if hitl.reason:
                hitl_suffix += f" reason={hitl.reason}"
        if not detail and not result.passed:
            detail = "; ".join(
                metric.reason
                for metric in result.metrics
                if not metric.passed and metric.reason
            )
        suffix = hitl_suffix + (
            f" error={detail[:300]}" if detail else ""
        )
        print(
            f"[{task_name}] {completed}/{total} {result.trial_id} "
            f"{status} {metrics}{suffix}".rstrip(),
            flush=True,
        )

    return callback


def print_outcome(outcome: RunOutcome) -> None:
    summary = outcome.run.summary
    print()
    print(f"Run:       {outcome.run.id}")
    print(f"Suite:     {outcome.run.task_name}")
    print(f"Agent harness: {outcome.run.target_name}")
    print(f"Status:    {outcome.run.status}")
    if summary is not None:
        print(
            f"Trials:   {summary.passed}/{summary.total} passed "
            f"({pct(summary.pass_rate)})"
        )
        if summary.pending:
            print(f"Pending:   {summary.pending} HITL trial(s)")
        print(f"Score:     {summary.overall_score:.4f}")
        print(
            f"Latency:   avg {summary.avg_latency_ms:.1f} ms, "
            f"p95 {summary.p95_latency_ms:.1f} ms"
        )
        print(
            f"Cost:      {summary.total_tokens} tokens, ${summary.total_cost_usd:.6f}"
        )
        for alert in summary.alerts:
            print(f"ALERT:     {alert.message}", file=sys.stderr)
    for name, path in outcome.artifacts.items():
        print(f"{name}: {path}")


def print_validation_outcome(outcome: SuiteValidationOutcome) -> None:
    print(f"Suite:     {outcome.suite}")
    for task in outcome.tasks:
        if task.status == "skipped":
            print(f"Task {task.task_id}: SKIPPED ({task.error})")
            continue
        print(f"Task {task.task_id}: {task.status.upper()}")
        if task.error:
            print(f"  Error: {task.error}")
        for metric in task.metrics:
            verdict = "PASS" if metric.passed else "FAIL"
            print(
                f"  Grader {metric.metric} ({metric.grader}): {verdict} "
                f"score={metric.score:.4f} reason={metric.reason}"
            )
            for assertion in metric.assertions:
                assertion_verdict = "PASS" if assertion.passed else "FAIL"
                print(
                    f"    {assertion_verdict} {assertion.name} "
                    f"score={assertion.score:.4f} reason={assertion.reason}"
                )
    if outcome.missing_required:
        print(
            f"Validation failed: {outcome.skipped_count} task(s) missing "
            "reference_solution (--require-all)"
        )
    print(
        f"Summary: {outcome.passed_count} passed, {outcome.failed_count} failed, "
        f"{outcome.skipped_count} skipped"
    )
