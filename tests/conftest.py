from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from com.ai.eval.core.db import Database, init_database
from com.ai.eval.core.settings import DEFAULT_DATABASE_URL, Settings
from com.ai.eval.web.app import create_app


def _test_dsn() -> str:
    """Tests always use an isolated ``*_test`` database, never the business DB.

    ``init_database(rebuild=True)`` drops tables, so pointing tests at the
    default ``xie_eval`` database would wipe user-created data.
    """
    explicit = os.environ.get("XIE_EVAL_TEST_DATABASE_URL")
    if explicit:
        return explicit
    base = (
        os.environ.get("XIE_EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_DATABASE_URL
    )
    params = conninfo_to_dict(base)
    dbname = params.get("dbname") or "xie_eval"
    if not dbname.endswith("_test"):
        params["dbname"] = f"{dbname}_test"
    return make_conninfo(**params)


TEST_DSN = _test_dsn()


@pytest.fixture(scope="session", autouse=True)
def _test_env_without_llm_key() -> Iterator[None]:
    previous = os.environ.get("XIE_EVAL_LLM_API_KEY")
    os.environ["XIE_EVAL_LLM_API_KEY"] = ""
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("XIE_EVAL_LLM_API_KEY", None)
        else:
            os.environ["XIE_EVAL_LLM_API_KEY"] = previous


@pytest.fixture(scope="session")
def pg_dsn() -> str:
    try:
        init_database(TEST_DSN, rebuild=True)
    except Exception as exc:  # noqa: BLE001 - PostgreSQL is optional in CI
        pytest.skip(f"PostgreSQL database unavailable: {exc}")
    return TEST_DSN


@pytest.fixture
def db(pg_dsn: str) -> Iterator[Database]:
    init_database(TEST_DSN, rebuild=True)
    database = Database(TEST_DSN)
    try:
        yield database
    finally:
        pass


@pytest.fixture
def settings(pg_dsn: str) -> Settings:
    return Settings(
        database_url=TEST_DSN,
        scheduler_enabled=False,
        invoke_workers=2,
        deterministic_timeout_s=10.0,
    )


@pytest.fixture
def client(db: Database, settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client
