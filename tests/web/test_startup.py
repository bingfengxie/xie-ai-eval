from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from com.ai.eval.core.db import Database, init_database, now_ms
from com.ai.eval.core.schema import drop_tables_sql
from com.ai.eval.core.settings import Settings
from com.ai.eval.errors import StoreError
from com.ai.eval.web.app import create_app
from tests.conftest import TEST_DSN


def _clean_db(db: Database) -> None:
    # Leave the shared test database initialized for subsequent tests.
    if not db.is_initialized():
        init_database(TEST_DSN)


def test_first_start_requires_user_switch(db: Database, settings: Settings):
    try:
        db.execute(drop_tables_sql())
        assert not db.is_initialized()
        app = create_app(dataclasses.replace(settings, db_init_enabled=False))
        with pytest.raises(StoreError, match="XIE_EVAL_DB_INIT_ENABLED"):
            with TestClient(app):
                pass
        assert not db.is_initialized()
    finally:
        _clean_db(db)


def test_first_start_inits_once_and_later_restarts_keep_data(
    db: Database, settings: Settings
):
    try:
        db.execute(drop_tables_sql())
        assert not db.is_initialized()

        # First start with the user switch on: tables are created.
        app = create_app(dataclasses.replace(settings, db_init_enabled=True))
        with TestClient(app) as client:
            assert client.get("/healthz").status_code == 200
        assert db.is_initialized()

        ts = now_ms()
        db.execute(
            """
            INSERT INTO target_system
                (code, description, state, base_url, tenant, username, password,
                 timeout_s, created_at, updated_at)
            VALUES ('keep', 'd', 'enabled', 'http://x', 't', 'u', 'p', 30, %s, %s)
            """,
            (ts, ts),
        )

        # Subsequent starts (switch on or off) skip DDL and never drop data.
        for enabled in (True, False):
            app = create_app(dataclasses.replace(settings, db_init_enabled=enabled))
            with TestClient(app) as client:
                assert client.get("/healthz").status_code == 200
            assert db.fetchone("SELECT COUNT(*) AS n FROM target_system")["n"] == 1
    finally:
        _clean_db(db)


def test_ensure_initialized_returns_false_when_schema_exists(db: Database):
    assert db.is_initialized()
    assert db.ensure_initialized(allow_init=True) is False
    assert db.ensure_initialized(allow_init=False) is False


def test_settings_db_init_switch_defaults_off(monkeypatch):
    monkeypatch.delenv("XIE_EVAL_DB_INIT_ENABLED", raising=False)
    assert Settings.from_env().db_init_enabled is False
    monkeypatch.setenv("XIE_EVAL_DB_INIT_ENABLED", "1")
    assert Settings.from_env().db_init_enabled is True
    monkeypatch.setenv("XIE_EVAL_DB_INIT_ENABLED", "off")
    assert Settings.from_env().db_init_enabled is False
