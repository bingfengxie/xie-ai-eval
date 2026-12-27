"""Standard-format task file loading (JSONL only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import TasksConfig
from ..domain import Task
from ..domain.status import SuiteKind
from ..errors import TasksError

_STANDARD_TASK_FIELDS = {
    "id",
    "kinds",
    "input",
    "expected",
    "context",
    "graders",
    "reference_solution",
    "metadata",
}

_VALID_KINDS = {"capability", "regression"}


def _read_jsonl_rows(path: Path) -> list[Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TasksError(f"cannot read task file {path}: {exc}") from exc

    rows: list[Any] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise TasksError(f"{path}:{line_no}: invalid JSONL row: {exc}") from exc
    return rows


def _to_task(row: Any, index: int, path: Path) -> Task:
    line_no = index + 1
    if not isinstance(row, dict):
        raise TasksError(f"{path}: row {line_no} is not an object")

    unknown = sorted(set(row) - _STANDARD_TASK_FIELDS)
    if unknown:
        raise TasksError(
            f"{path}: row {line_no} has unknown field(s): {', '.join(unknown)}"
        )

    task_id = row.get("id")
    if task_id is None or str(task_id).strip() == "":
        raise TasksError(f"{path}: row {line_no} missing id")

    input_value = row.get("input")
    if input_value is None:
        raise TasksError(f"{path}: row {line_no} missing input field 'input'")

    kinds = row.get("kinds")
    if not isinstance(kinds, list) or not kinds:
        raise TasksError(
            f"{path}: row {line_no} kinds must be a non-empty list"
        )
    for kind in kinds:
        if kind not in _VALID_KINDS:
            raise TasksError(
                f"{path}: row {line_no} kinds has invalid value {kind!r}; "
                "allowed: capability, regression"
            )
    if len(set(kinds)) != len(kinds):
        raise TasksError(f"{path}: row {line_no} kinds must not contain duplicates")

    metadata = row.get("metadata", {})
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise TasksError(
            f"{path}: row {line_no} metadata must be an object, "
            f"got {type(metadata).__name__}"
        )

    reference_solution = row.get("reference_solution")
    if reference_solution is not None and not isinstance(reference_solution, dict):
        raise TasksError(
            f"{path}: row {line_no} reference_solution must be an object, "
            f"got {type(reference_solution).__name__}"
        )

    return Task(
        id=str(task_id),
        kinds=kinds,
        input=str(input_value),
        expected=row.get("expected"),
        context=row.get("context"),
        graders=row.get("graders"),
        reference_solution=reference_solution,
        metadata=metadata,
    )


def load_tasks(configs: list[TasksConfig], *, kind: SuiteKind) -> list[Task]:
    """Load every Task from the referenced ``tasks.jsonl`` files.

    - Only standard ``.jsonl`` files are accepted.
    - Task rows are validated against the standard top-level field set.
    - Duplicate Task ids across files fail with the conflicting id and sources.
    - Tasks are filtered by ``suite.kind in task.kinds``; an empty filtered
      result fails with an explicit kind-filtering message.
    """

    if not configs:
        raise TasksError("suite must reference at least one task file")

    tasks: list[Task] = []
    seen: dict[str, str] = {}
    for config in configs:
        path = Path(config.path).expanduser()
        if not path.exists():
            raise TasksError(f"task file not found: {path}")
        if path.suffix.lower() != ".jsonl":
            raise TasksError(f"task file must be a standard .jsonl file: {path}")

        rows = _read_jsonl_rows(path)
        if not rows:
            raise TasksError(f"task file {path} contains no tasks")

        for index, row in enumerate(rows):
            task = _to_task(row, index, path)
            if task.id in seen:
                raise TasksError(
                    f"duplicate task id {task.id!r} in {path} and {seen[task.id]}"
                )
            seen[task.id] = str(path)
            tasks.append(task)

    filtered = [task for task in tasks if kind in task.kinds]
    if not filtered:
        raise TasksError(
            f"no tasks match suite kind {kind!r} after kind filtering"
        )
    return filtered
