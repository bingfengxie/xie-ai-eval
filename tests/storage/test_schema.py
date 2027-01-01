from __future__ import annotations

from com.ai.eval.core.db import Database, now_ms
from com.ai.eval.core.schema import TABLES
from com.ai.eval.errors import ServiceError
from tests.helpers import make_system


def test_all_tables_have_id_and_timestamps_last(db: Database):
    rows = db.fetchall(
        "SELECT table_name, column_name, ordinal_position "
        "FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = ANY(%s) "
        "ORDER BY table_name, ordinal_position",
        (list(TABLES),),
    )
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["table_name"], []).append(row["column_name"])
    assert set(grouped) == set(TABLES)
    for table, columns in grouped.items():
        assert columns[0] == "id", table
        assert columns[-2:] == ["created_at", "updated_at"], table
        for column in columns:
            assert not column.endswith("_json"), (table, column)


def test_updated_at_trigger_updates_on_update(db: Database):
    ts = 1000
    row = db.fetchone(
        """
        INSERT INTO target_system
            (code, description, state, base_url, tenant, username, password,
             timeout_s, created_at, updated_at)
        VALUES ('trig', 'd', 'enabled', 'http://x', 't', 'u', 'p', 30, %s, %s)
        RETURNING *
        """,
        (ts, ts),
    )
    assert row["created_at"] == ts and row["updated_at"] == ts
    updated = db.fetchone(
        "UPDATE target_system SET description = 'new' WHERE id = %s RETURNING *",
        (row["id"],),
    )
    assert updated["created_at"] == ts
    assert updated["updated_at"] > ts
    assert updated["updated_at"] >= now_ms() - 5000


def test_unique_constraints_and_cascade(db: Database):
    system = make_system(db, "uniq")
    try:
        make_system(db, "uniq")
    except ServiceError:
        pass
    else:  # pragma: no cover
        raise AssertionError("duplicate code should fail")

    # (system_code, task_id) unique
    ts = now_ms()
    db.execute(
        """
        INSERT INTO suite_tasks (system_code, task_id, kinds, input, confirmation, graders, created_at, updated_at)
        VALUES (%s, 't1', '["capability"]'::jsonb, 'i', NULL, '{}'::jsonb, %s, %s)
        """,
        (system["code"], ts, ts),
    )
    import psycopg

    try:
        db.execute(
            """
            INSERT INTO suite_tasks (system_code, task_id, kinds, input, confirmation, graders, created_at, updated_at)
            VALUES (%s, 't1', '["capability"]'::jsonb, 'i', NULL, '{}'::jsonb, %s, %s)
            """,
            (system["code"], ts, ts),
        )
    except psycopg.errors.UniqueViolation:
        pass
    else:  # pragma: no cover
        raise AssertionError("duplicate task should fail")

    # suite_config_task cascade on suite delete
    suite = db.fetchone(
        """
        INSERT INTO suite_config
            (system_code, name, description, version, kind, pass_k, n_minutes, m_minutes, created_at, updated_at)
        VALUES (%s, 's', 'd', '1', 'capability', 1, 3, 60, %s, %s)
        RETURNING id
        """,
        (system["code"], ts, ts),
    )
    task = db.fetchone(
        "SELECT id FROM suite_tasks WHERE system_code = %s AND task_id = 't1'",
        (system["code"],),
    )
    db.execute(
        """
        INSERT INTO suite_config_task (system_code, suite_id, suite_task_id, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (system["code"], suite["id"], task["id"], ts, ts),
    )
    db.execute("DELETE FROM suite_config WHERE id = %s", (suite["id"],))
    assert db.fetchone("SELECT COUNT(*) AS n FROM suite_config_task")["n"] == 0
