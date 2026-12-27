from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _REPO_ROOT / "scenarios" / "json_tools.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        capture_output=True,
        text=True,
    )


def _tasks() -> list[dict]:
    return [
        {"id": "a", "input": "中秋节16", "kinds": ["capability"], "graders": []},
        {"id": "b", "input": "q2", "kinds": ["capability"], "graders": []},
    ]


def test_to_json_and_back_explicit_flags(tmp_path: Path) -> None:
    source_jsonl = tmp_path / "tasks.jsonl"
    source_jsonl.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in _tasks()) + "\n",
        encoding="utf-8",
    )
    target_json = tmp_path / "out.json"
    result = _run("toJson", "-s", str(source_jsonl), "-t", str(target_json))
    assert result.returncode == 0, result.stderr
    assert json.loads(target_json.read_text(encoding="utf-8")) == _tasks()

    roundtrip = tmp_path / "roundtrip.jsonl"
    result = _run("toJsonl", "-s", str(target_json), "-t", str(roundtrip))
    assert result.returncode == 0, result.stderr
    lines = roundtrip.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == _tasks()
    assert "中秋节16" in lines[0]


def test_shorthand_derives_target_extension(tmp_path: Path) -> None:
    source_jsonl = tmp_path / "tasks.jsonl"
    source_jsonl.write_text(
        json.dumps(_tasks()[0], ensure_ascii=False) + "\n", encoding="utf-8"
    )
    assert _run("toJson", str(source_jsonl)).returncode == 0
    derived_json = tmp_path / "tasks.json"
    assert json.loads(derived_json.read_text(encoding="utf-8")) == [_tasks()[0]]

    assert _run("toJsonl", str(derived_json)).returncode == 0
    assert json.loads(source_jsonl.read_text(encoding="utf-8")) == _tasks()[0]


def test_to_jsonl_requires_array(tmp_path: Path) -> None:
    source = tmp_path / "bad.json"
    source.write_text('{"id": "a"}', encoding="utf-8")
    result = _run("toJsonl", str(source))
    assert result.returncode != 0
    assert "array" in result.stderr


def test_rejects_wrong_source_extension(tmp_path: Path) -> None:
    source = tmp_path / "tasks.json"
    source.write_text("[]", encoding="utf-8")
    result = _run("toJson", str(source))
    assert result.returncode == 2
    assert ".jsonl" in result.stderr
