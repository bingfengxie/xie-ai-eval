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


def _clear(store: PostgresStore) -> None:
    # Tests share the xie_eval database with normal runs.  Reset the tables
    # before and after every test so cases cannot observe each other's rows.
    with store._lock, store._conn.transaction():
        store._conn.execute("DELETE FROM sample_metrics")
        store._conn.execute("DELETE FROM samples")
        store._conn.execute("DELETE FROM runs")
        store._conn.execute("DELETE FROM otel_spans")
        store._conn.execute("DELETE FROM otel_traces")


@pytest.fixture
def store(pg_dsn: str) -> Iterator[PostgresStore]:
    instance = PostgresStore(pg_dsn)
    _clear(instance)
    try:
        yield instance
    finally:
        _clear(instance)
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
