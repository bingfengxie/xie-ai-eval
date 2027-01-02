from __future__ import annotations

import json
from pathlib import Path

from com.ai.eval.core.task_models import GRADER_TYPES, validate_task

DEMO_DIR = Path(__file__).resolve().parents[2] / "docs" / "task-demo"


def _demo_files() -> dict[str, str]:
    files: dict[str, str] = {}
    for path in DEMO_DIR.rglob("*"):
        if not path.is_file() or path.name == "README.md" or path.suffix == ".json":
            continue
        files[path.relative_to(DEMO_DIR).as_posix()] = path.read_text(encoding="utf-8")
    return files


def test_task_demo_validates_and_covers_all_six_graders():
    raw_tasks = json.loads((DEMO_DIR / "tasks.json").read_text(encoding="utf-8"))
    assert isinstance(raw_tasks, list) and raw_tasks
    files = _demo_files()
    assert "prompts/final_answer_quality.md" in files
    assert "tests/test_demo_answer.py" in files

    types: set[str] = set()
    for raw in raw_tasks:
        task = validate_task(raw, files=files)
        types.update(item["type"] for item in task["graders"]["items"])
    assert types == set(GRADER_TYPES)
