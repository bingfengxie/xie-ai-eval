"""Resolved-suite seam: one suite config paired with its loaded Tasks.

``run_task``, ``validate_suite`` and HITL ``reconcile`` all consume a
``ResolvedSuite`` instead of independently loading Tasks, computing
fingerprints or deriving metric metadata.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..config import EvaluationSuiteConfig
from ..domain import EvaluationRun, Task, TrialResult
from ..errors import EvalError
from ..reporting import MetricMeta, metric_metas_from_tasks
from ..tasks import load_tasks, tasks_fingerprint


@dataclass(frozen=True)
class ResolvedSuite:
    """A validated suite configuration together with its kind-filtered Tasks."""

    config: EvaluationSuiteConfig
    tasks: tuple[Task, ...]

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def kind(self) -> str:
        return self.config.kind

    @property
    def fingerprint(self) -> str:
        return tasks_fingerprint(list(self.tasks))

    @property
    def metric_metas(self) -> list[MetricMeta]:
        return metric_metas_from_tasks(self.tasks)


def resolve_suite(config: EvaluationSuiteConfig) -> ResolvedSuite:
    """Load and kind-filter the Tasks referenced by ``config``."""

    tasks = load_tasks(config.tasks, kind=config.kind)
    return ResolvedSuite(config=config, tasks=tuple(tasks))


def suite_config_from_run(run: EvaluationRun) -> EvaluationSuiteConfig:
    """Reload the suite config snapshot persisted on a stored run."""

    payload = {
        key: value
        for key, value in run.config.items()
        if not str(key).startswith("_")
    }
    try:
        return EvaluationSuiteConfig.model_validate(payload)
    except Exception as exc:
        raise EvalError(
            f"stored config for run {run.id} cannot be reloaded: {exc}"
        ) from exc


def resolve_suite_from_run(
    run: EvaluationRun, results: Sequence[TrialResult]
) -> ResolvedSuite:
    """Resolve a stored run without re-reading task files.

    Reconcile must evaluate against the Tasks captured in the run's persisted
    trial results, not whatever the task file happens to contain today.
    """

    config = suite_config_from_run(run)
    seen: set[str] = set()
    tasks: list[Task] = []
    for result in results:
        if result.task.id in seen:
            continue
        seen.add(result.task.id)
        tasks.append(result.task)
    return ResolvedSuite(config=config, tasks=tuple(tasks))
