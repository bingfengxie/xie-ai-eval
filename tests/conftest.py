from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import write_jsonl


@pytest.fixture
def kb_path(tmp_path: Path) -> Path:
    path = tmp_path / "kb.jsonl"
    return write_jsonl(
        path,
        [
            {
                "id": "doc-paris",
                "title": "France capital",
                "text": "Paris is the capital of France.",
            },
            {
                "id": "doc-founder",
                "title": "Acme founder",
                "text": "Acme Corp was founded by Jane Doe.",
            },
            {
                "id": "doc-hq",
                "title": "Acme HQ",
                "text": "Acme Corp is headquartered in Berlin.",
            },
        ],
    )


@pytest.fixture
def dataset_path(tmp_path: Path) -> Path:
    path = tmp_path / "dataset.jsonl"
    return write_jsonl(
        path,
        [
            {"id": "s1", "input": "What is 2 + 2?", "expected": "4"},
            {"id": "s2", "input": "Capital of France?", "expected": "Paris"},
            {"id": "s3", "input": "Founder of Acme?", "expected": "Jane Doe"},
        ],
    )
