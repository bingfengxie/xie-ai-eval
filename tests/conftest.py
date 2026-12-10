from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from com.ai.eval.storage import PostgresStore, init_postgres_database
from tests.support import write_jsonl

TEST_DSN = (
    os.environ.get("XIE_EVAL_TEST_DATABASE_URL")
    or os.environ.get("XIE_EVAL_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or "postgresql://act:act@127.0.0.1:5432/xie_eval"
)


@pytest.fixture(scope="session")
def pg_dsn() -> str:
    try:
        init_postgres_database(TEST_DSN)
    except Exception as exc:  # noqa: BLE001 - PostgreSQL is optional in CI
        pytest.skip(f"PostgreSQL database unavailable: {exc}")
    return TEST_DSN


@pytest.fixture
def store(pg_dsn: str) -> Iterator[PostgresStore]:
    # Tests share the xie_eval database with normal runs.  Each test uses
    # unique ids and removes only the rows it created, so no table-wide reset
    # is performed here.
    instance = PostgresStore(pg_dsn)
    try:
        yield instance
    finally:
        instance.close()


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
