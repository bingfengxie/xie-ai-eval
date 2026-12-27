"""Validate a suite against Task reference solutions without running an Agent."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ValidationError

from ..config import EvaluationSuiteConfig
from ..domain import (
    AgentRunResult,
    GraderResult,
    Task,
    Transcript,
)
from ..errors import EvalError
from ..execution import evaluate_metrics
from ..graders import create_graders
from ..graders.resolution import graders_for_task
from ..graders.scoring import compute_weighted_score
from ..tasks import load_tasks

TaskValidationStatus = Literal["passed", "failed", "skipped"]


@dataclass
class TaskValidationResult:
    task_id: str
    status: TaskValidationStatus
    metrics: list[GraderResult] = field(default_factory=list)
    score: float = 0.0
    error: str | None = None
    validated: bool = True

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "validated": self.validated,
            "passed": self.passed,
            "score": self.score,
            "error": self.error,
            "metrics": [metric.model_dump(mode="json") for metric in self.metrics],
        }


@dataclass
class SuiteValidationOutcome:
    suite: str
    tasks: list[TaskValidationResult]
    require_all: bool = False

    @property
    def passed_count(self) -> int:
        return sum(1 for task in self.tasks if task.status == "passed")

    @property
    def failed_count(self) -> int:
        return sum(1 for task in self.tasks if task.status == "failed")

    @property
    def skipped_count(self) -> int:
        return sum(1 for task in self.tasks if task.status == "skipped")

    @property
    def missing_required(self) -> bool:
        return self.require_all and self.skipped_count > 0

    @property
    def passed(self) -> bool:
        return self.failed_count == 0 and not self.missing_required

    @property
    def exit_code(self) -> int:
        return 0 if self.passed else 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "require_all": self.require_all,
            "passed": self.passed,
            "exit_code": self.exit_code,
            "counts": {
                "passed": self.passed_count,
                "failed": self.failed_count,
                "skipped": self.skipped_count,
            },
            "tasks": [task.to_dict() for task in self.tasks],
        }


def _reference_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def build_reference_result(task: Task) -> tuple[AgentRunResult, dict[str, Any]]:
    """Turn ``task.reference_solution`` into Grader-consumable run data."""
    reference = task.reference_solution
    if reference is None:
        raise EvalError(f"task {task.id!r} has no reference_solution")
    if not isinstance(reference, dict):
        raise EvalError(
            f"invalid reference_solution for task {task.id!r}: must be an object"
        )

    raw_transcript = reference.get("transcript")
    if raw_transcript is None:
        transcript = Transcript()
    elif isinstance(raw_transcript, Transcript):
        transcript = raw_transcript.model_copy(deep=True)
    elif isinstance(raw_transcript, dict):
        try:
            transcript = Transcript.model_validate(raw_transcript)
        except ValidationError as exc:
            raise EvalError(
                f"invalid reference_solution for task {task.id!r}: "
                f"transcript is invalid: {exc}"
            ) from exc
    else:
        raise EvalError(
            f"invalid reference_solution for task {task.id!r}: "
            "transcript must be an object"
        )

    raw_output = reference.get("output")
    if raw_output is None:
        output = transcript.final_answer or ""
    else:
        # Explicit output is authoritative and kept in sync with the transcript.
        output = _reference_output(raw_output)
    if output:
        transcript.final_answer = output

    outcome = reference.get("outcome", {})
    if outcome is None:
        outcome = {}
    if not isinstance(outcome, dict):
        raise EvalError(
            f"invalid reference_solution for task {task.id!r}: "
            "outcome must be an object"
        )

    result = AgentRunResult(
        trial_id=f"{task.id}#reference",
        output=output,
        trace=transcript,
        status="success",
    )
    return result, outcome


async def validate_suite(
    config: EvaluationSuiteConfig,
    *,
    require_all: bool = False,
) -> SuiteValidationOutcome:
    """Run every Grader against each Task's reference solution.

    Never builds an AgentHarness or Environment. Any failed Assertion (or a
    failed/invalid Grader result) marks the Task failed; missing reference
    solutions are skipped unless ``require_all`` is set.
    """
    tasks = load_tasks(config.tasks, kind=config.kind)
    graders = create_graders(config.graders)
    results: list[TaskValidationResult] = []

    for task in tasks:
        if task.reference_solution is None:
            results.append(
                TaskValidationResult(
                    task_id=task.id,
                    status="skipped",
                    error="no reference_solution",
                    validated=False,
                )
            )
            continue
        try:
            agent_result, outcome = build_reference_result(task)
        except EvalError as exc:
            results.append(
                TaskValidationResult(
                    task_id=task.id,
                    status="failed",
                    error=str(exc),
                    validated=False,
                )
            )
            continue

        task_graders = graders_for_task(graders, task)
        metrics = await evaluate_metrics(
            task,
            agent_result,
            task_graders,
            outcome=outcome,
        )
        score = compute_weighted_score(
            metrics, [grader.config for grader in task_graders]
        )
        # validate-suite is deliberately stricter than normal scoring: any
        # failed Assertion fails the Task even with any/weighted modes.
        passed = all(metric.passed for metric in metrics) and all(
            assertion.passed
            for metric in metrics
            for assertion in metric.assertions
        )
        results.append(
            TaskValidationResult(
                task_id=task.id,
                status="passed" if passed else "failed",
                metrics=metrics,
                score=score,
                validated=True,
            )
        )

    return SuiteValidationOutcome(
        suite=config.name,
        tasks=results,
        require_all=require_all,
    )
