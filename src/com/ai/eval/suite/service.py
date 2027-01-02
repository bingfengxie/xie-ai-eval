"""Target system / task library / suite management services."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import psycopg

from ..core.db import Database, jsonb, now_ms
from ..core.task_models import task_to_snapshot, validate_filename, validate_task
from ..domain.status import VALID_KINDS
from ..errors import NotFoundError, ServiceError, TasksError
from ..redaction import REDACTED

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PASSWORD_MASK = REDACTED


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mask_system(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["password"] = _PASSWORD_MASK
    return item


def _require_text(data: dict[str, Any], field: str, *, allow_empty: bool = False) -> str:
    value = data.get(field)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ServiceError(f"{field} must be a non-empty string")
    return value.strip() if not allow_empty else value


def _int_field(data: dict[str, Any], field: str, *, minimum: int = 1) -> int:
    value = data.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ServiceError(f"{field} must be an integer >= {minimum}")
    return value


# ---------------------------------------------------------------------------
# Target systems
# ---------------------------------------------------------------------------


def list_target_systems(db: Database) -> list[dict[str, Any]]:
    rows = db.fetchall("SELECT * FROM target_system ORDER BY id")
    return [_mask_system(row) for row in rows]


def get_target_system(db: Database, system_id: int) -> dict[str, Any]:
    row = db.fetchone("SELECT * FROM target_system WHERE id = %s", (system_id,))
    if row is None:
        raise NotFoundError(f"target system {system_id} not found")
    return _mask_system(row)


def get_target_system_by_code(
    db: Database, code: str, *, raw: bool = False
) -> dict[str, Any]:
    row = db.fetchone("SELECT * FROM target_system WHERE code = %s", (code,))
    if row is None:
        raise NotFoundError(f"target system {code!r} not found")
    return row if raw else _mask_system(row)


def create_target_system(db: Database, data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ServiceError("request body must be an object")
    code = _require_text(data, "code")
    if not _CODE_RE.fullmatch(code):
        raise ServiceError("code may only contain letters, digits, '.', '_' and '-'")
    base_url = _require_text(data, "base_url").rstrip("/")
    tenant = _require_text(data, "tenant")
    username = _require_text(data, "username")
    password = data.get("password")
    if not isinstance(password, str) or not password:
        raise ServiceError("password must be a non-empty string")
    state = data.get("state", "enabled")
    if state not in {"enabled", "disabled"}:
        raise ServiceError("state must be enabled or disabled")
    timeout_s = data.get("timeout_s", 300)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise ServiceError("timeout_s must be a positive number")
    description = data.get("description")
    ts = now_ms()
    try:
        row = db.fetchone(
            """
            INSERT INTO target_system
                (code, description, state, base_url, tenant, username, password,
                 timeout_s, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (code, description, state, base_url, tenant, username, password,
             float(timeout_s), ts, ts),
        )
    except psycopg.errors.UniqueViolation as exc:
        raise ServiceError(f"target system code {code!r} already exists") from exc
    assert row is not None
    logger.info(
        "target system created system_id=%s code=%s state=%s base_url=%s timeout_s=%s",
        row["id"],
        code,
        state,
        base_url,
        float(timeout_s),
    )
    return _mask_system(row)


def update_target_system(
    db: Database, system_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ServiceError("request body must be an object")
    current = db.fetchone("SELECT * FROM target_system WHERE id = %s", (system_id,))
    if current is None:
        raise NotFoundError(f"target system {system_id} not found")
    if "code" in data and data["code"] != current["code"]:
        raise ServiceError("code is immutable after creation")

    updates: dict[str, Any] = {}
    if "description" in data:
        updates["description"] = data["description"]
    if "state" in data:
        if data["state"] not in {"enabled", "disabled"}:
            raise ServiceError("state must be enabled or disabled")
        updates["state"] = data["state"]
    for field in ("base_url", "tenant", "username"):
        if field in data:
            value = _require_text(data, field)
            updates[field] = value.rstrip("/") if field == "base_url" else value
    if "password" in data:
        value = data["password"]
        if value not in (None, "", _PASSWORD_MASK):
            if not isinstance(value, str):
                raise ServiceError("password must be a string")
            updates["password"] = value
    if "timeout_s" in data:
        value = data["timeout_s"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise ServiceError("timeout_s must be a positive number")
        updates["timeout_s"] = float(value)

    if not updates:
        return _mask_system(current)
    assignments = ", ".join(f"{key} = %s" for key in updates)
    params = [*updates.values(), system_id]
    row = db.fetchone(
        f"UPDATE target_system SET {assignments} WHERE id = %s RETURNING *", params
    )
    assert row is not None
    changed_fields = sorted(
        "password" if key == "password" else key for key in updates
    )
    logger.info(
        "target system updated system_id=%s code=%s fields=%s state=%s",
        system_id,
        current["code"],
        ",".join(changed_fields),
        row["state"],
    )
    return _mask_system(row)


# ---------------------------------------------------------------------------
# Task library
# ---------------------------------------------------------------------------


def _task_row_to_dict(row: dict[str, Any], files: dict[str, str]) -> dict[str, Any]:
    task: dict[str, Any] = {
        "id": row["task_id"],
        "kinds": row["kinds"],
        "input": row["input"],
        "graders": row["graders"],
    }
    if row.get("confirmation") is not None:
        task["confirmation"] = row["confirmation"]
    return {
        "db_id": row["id"],
        "system_code": row["system_code"],
        "task_id": row["task_id"],
        "task": task,
        "files": files,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _files_for_tasks(
    db: Database, system_code: str, task_ids: list[str] | None = None
) -> dict[str, dict[str, str]]:
    if task_ids is None:
        rows = db.fetchall(
            "SELECT task_id, filename, content FROM suite_task_file "
            "WHERE system_code = %s ORDER BY filename",
            (system_code,),
        )
    else:
        if not task_ids:
            return {}
        rows = db.fetchall(
            "SELECT task_id, filename, content FROM suite_task_file "
            "WHERE system_code = %s AND task_id = ANY(%s) ORDER BY filename",
            (system_code, task_ids),
        )
    grouped: dict[str, dict[str, str]] = {}
    for row in rows:
        grouped.setdefault(row["task_id"], {})[row["filename"]] = row["content"]
    return grouped


def list_tasks(db: Database, system_code: str | None = None) -> list[dict[str, Any]]:
    if system_code:
        rows = db.fetchall(
            "SELECT * FROM suite_tasks WHERE system_code = %s ORDER BY id", (system_code,)
        )
    else:
        rows = db.fetchall("SELECT * FROM suite_tasks ORDER BY id")
    by_system_task = _files_for_tasks(
        db, system_code, [row["task_id"] for row in rows]
    ) if system_code else {}
    if not system_code:
        all_files: dict[tuple[str, str], dict[str, str]] = {}
        file_rows = db.fetchall("SELECT system_code, task_id, filename, content FROM suite_task_file")
        for file_row in file_rows:
            all_files.setdefault((file_row["system_code"], file_row["task_id"]), {})[
                file_row["filename"]
            ] = file_row["content"]
    else:
        all_files = {}
    result = []
    for row in rows:
        if system_code:
            files = by_system_task.get(row["task_id"], {})
        else:
            files = all_files.get((row["system_code"], row["task_id"]), {})
        result.append(_task_row_to_dict(row, files))
    return result


def get_task(db: Database, system_code: str, task_id: str) -> dict[str, Any]:
    row = db.fetchone(
        "SELECT * FROM suite_tasks WHERE system_code = %s AND task_id = %s",
        (system_code, task_id),
    )
    if row is None:
        raise NotFoundError(f"task {task_id!r} not found for system {system_code!r}")
    files = _files_for_tasks(db, system_code, [task_id]).get(task_id, {})
    return _task_row_to_dict(row, files)


def task_snapshot_for(db: Database, system_code: str, task_id: str) -> dict[str, Any]:
    task = get_task(db, system_code, task_id)
    return task_to_snapshot(task["task"], task["files"])


def upload_tasks(
    db: Database,
    system_code: str,
    json_texts: list[str],
    attachments: dict[str, str],
) -> list[dict[str, Any]]:
    """Validate an entire batch and insert all tasks or none."""
    system = db.fetchone("SELECT * FROM target_system WHERE code = %s", (system_code,))
    if system is None:
        raise NotFoundError(f"target system {system_code!r} not found")
    if not json_texts:
        raise TasksError("no task JSON files provided")
    cleaned_attachments: dict[str, str] = {}
    for filename, content in attachments.items():
        name = validate_filename(filename)
        if name in cleaned_attachments:
            raise TasksError(f"duplicate attachment filename: {name}")
        cleaned_attachments[name] = content

    tasks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for text_index, text in enumerate(json_texts):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TasksError(f"task JSON file #{text_index + 1} is invalid JSON: {exc}") from exc
        if not isinstance(data, list) or not data:
            raise TasksError(
                f"task JSON file #{text_index + 1} must be a non-empty array of tasks"
            )
        for row in data:
            task = validate_task(row, files=cleaned_attachments)
            if task["id"] in seen:
                raise TasksError(f"duplicate task id in batch: {task['id']!r}")
            seen.add(task["id"])
            tasks.append(task)

    existing = db.fetchall(
        "SELECT task_id FROM suite_tasks WHERE system_code = %s AND task_id = ANY(%s)",
        (system_code, list(seen)),
    )
    if existing:
        dupes = ", ".join(sorted(row["task_id"] for row in existing))
        raise TasksError(f"task id(s) already exist: {dupes}")

    ts = now_ms()
    try:
        with db.transaction() as conn:
            for task in tasks:
                conn.execute(
                    """
                    INSERT INTO suite_tasks
                        (system_code, task_id, kinds, input, confirmation, graders,
                         created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        system_code,
                        task["id"],
                        jsonb(task["kinds"]),
                        task["input"],
                        jsonb(task["confirmation"]) if task["confirmation"] is not None else None,
                        jsonb(task["graders"]),
                        ts,
                        ts,
                    ),
                )
                for filename, content in cleaned_attachments.items():
                    conn.execute(
                        """
                        INSERT INTO suite_task_file
                            (system_code, task_id, filename, content, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (system_code, task["id"], filename, content, ts, ts),
                    )
    except psycopg.errors.UniqueViolation as exc:
        raise TasksError("task id(s) already exist") from exc
    logger.info(
        "tasks uploaded system_code=%s count=%d task_ids=%s attachments=%d",
        system_code,
        len(tasks),
        ",".join(task["id"] for task in tasks),
        len(cleaned_attachments),
    )
    return [get_task(db, system_code, task["id"]) for task in tasks]


def update_task(
    db: Database,
    system_code: str,
    task_id: str,
    raw: Any,
    *,
    files: dict[str, str] | None = None,
) -> dict[str, Any]:
    current = db.fetchone(
        "SELECT * FROM suite_tasks WHERE system_code = %s AND task_id = %s",
        (system_code, task_id),
    )
    if current is None:
        raise NotFoundError(f"task {task_id!r} not found for system {system_code!r}")
    if not isinstance(raw, dict):
        raise TasksError("task must be a JSON object")
    if raw.get("id") not in (None, task_id):
        raise TasksError("task.id is immutable; edit the existing task instead")
    existing_files = _files_for_tasks(db, system_code, [task_id]).get(task_id, {})
    if files is not None:
        cleaned = {validate_filename(name): content for name, content in files.items()}
        task = validate_task({**raw, "id": task_id}, files=cleaned)
        files_to_save = cleaned
    else:
        task = validate_task({**raw, "id": task_id}, files=existing_files)
        files_to_save = None
    ts = now_ms()
    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE suite_tasks
            SET kinds = %s, input = %s, confirmation = %s, graders = %s
            WHERE system_code = %s AND task_id = %s
            """,
            (
                jsonb(task["kinds"]),
                task["input"],
                jsonb(task["confirmation"]) if task["confirmation"] is not None else None,
                jsonb(task["graders"]),
                system_code,
                task_id,
            ),
        )
        if files_to_save is not None:
            conn.execute(
                "DELETE FROM suite_task_file WHERE system_code = %s AND task_id = %s",
                (system_code, task_id),
            )
            for filename, content in files_to_save.items():
                conn.execute(
                    """
                    INSERT INTO suite_task_file
                        (system_code, task_id, filename, content, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (system_code, task_id, filename, content, ts, ts),
                )
    logger.info(
        "task updated system_code=%s task_id=%s files_updated=%s kinds=%s graders=%d",
        system_code,
        task_id,
        files is not None,
        ",".join(task["kinds"]),
        len((task.get("graders") or {}).get("items") or []),
    )
    return get_task(db, system_code, task_id)


def delete_task(db: Database, system_code: str, task_id: str) -> None:
    task = db.fetchone(
        "SELECT * FROM suite_tasks WHERE system_code = %s AND task_id = %s",
        (system_code, task_id),
    )
    if task is None:
        raise NotFoundError(f"task {task_id!r} not found for system {system_code!r}")
    db.execute(
        "DELETE FROM suite_tasks WHERE system_code = %s AND task_id = %s",
        (system_code, task_id),
    )
    logger.info("task deleted system_code=%s task_id=%s", system_code, task_id)


def export_tasks(
    db: Database, system_code: str, task_ids: list[str] | None = None
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Return (task JSON array, merged attachments map) for upload-format export."""
    rows = list_tasks(db, system_code)
    if task_ids:
        wanted = set(task_ids)
        rows = [row for row in rows if row["task_id"] in wanted]
    tasks: list[dict[str, Any]] = []
    attachments: dict[str, str] = {}
    for row in rows:
        task = dict(row["task"])
        tasks.append(task)
        for filename, content in row["files"].items():
            attachments[filename] = content
    logger.info(
        "tasks exported system_code=%s count=%d attachments=%d",
        system_code,
        len(tasks),
        len(attachments),
    )
    return tasks, attachments


# ---------------------------------------------------------------------------
# Suites
# ---------------------------------------------------------------------------


def _suite_row(db: Database, row: dict[str, Any]) -> dict[str, Any]:
    task_rows = db.fetchall(
        "SELECT t.task_id FROM suite_config_task ct "
        "JOIN suite_tasks t ON t.id = ct.suite_task_id "
        "WHERE ct.suite_id = %s ORDER BY t.id",
        (row["id"],),
    )
    item = dict(row)
    item["task_ids"] = [r["task_id"] for r in task_rows]
    return item


def list_suites(db: Database, system_code: str | None = None) -> list[dict[str, Any]]:
    if system_code:
        rows = db.fetchall(
            "SELECT * FROM suite_config WHERE system_code = %s ORDER BY id", (system_code,)
        )
    else:
        rows = db.fetchall("SELECT * FROM suite_config ORDER BY id")
    return [_suite_row(db, row) for row in rows]


def get_suite(db: Database, suite_id: int) -> dict[str, Any]:
    row = db.fetchone("SELECT * FROM suite_config WHERE id = %s", (suite_id,))
    if row is None:
        raise NotFoundError(f"suite {suite_id} not found")
    return _suite_row(db, row)


def _validate_suite_payload(
    db: Database, data: dict[str, Any], *, fixed_system: str | None = None
) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        raise ServiceError("request body must be an object")
    system_code = fixed_system or _require_text(data, "system_code")
    if fixed_system is not None and data.get("system_code") not in (None, fixed_system):
        raise ServiceError("system_code is immutable")
    system = db.fetchone("SELECT code FROM target_system WHERE code = %s", (system_code,))
    if system is None:
        raise NotFoundError(f"target system {system_code!r} not found")
    name = _require_text(data, "name")
    version = _require_text(data, "version")
    kind = data.get("kind")
    if kind not in VALID_KINDS:
        raise ServiceError("kind must be capability or regression")
    pass_k = _int_field(data, "pass_k", minimum=1)
    n_minutes = _int_field(data, "n_minutes", minimum=1)
    m_minutes = _int_field(data, "m_minutes", minimum=1)
    if m_minutes <= n_minutes:
        raise ServiceError("m_minutes must be greater than n_minutes")
    description = data.get("description")
    raw_task_ids = data.get("task_ids")
    if not isinstance(raw_task_ids, list) or not raw_task_ids:
        raise ServiceError("task_ids must be a non-empty list")
    task_ids: list[str] = []
    for item in raw_task_ids:
        if not isinstance(item, str) or not item.strip():
            raise ServiceError("task_ids must contain non-empty strings")
        if item in task_ids:
            raise ServiceError(f"duplicate task id in suite: {item!r}")
        task_ids.append(item)
    found = db.fetchall(
        "SELECT task_id FROM suite_tasks WHERE system_code = %s AND task_id = ANY(%s)",
        (system_code, task_ids),
    )
    found_ids = {row["task_id"] for row in found}
    missing = [tid for tid in task_ids if tid not in found_ids]
    if missing:
        raise ServiceError(f"tasks not found for system {system_code!r}: {', '.join(missing)}")
    return (
        {
            "system_code": system_code,
            "name": name,
            "description": description,
            "version": version,
            "kind": kind,
            "pass_k": pass_k,
            "n_minutes": n_minutes,
            "m_minutes": m_minutes,
        },
        task_ids,
    )


def _resolve_task_db_ids(db: Database, system_code: str, task_ids: list[str]) -> list[tuple[int, str]]:
    rows = db.fetchall(
        "SELECT id, task_id FROM suite_tasks WHERE system_code = %s AND task_id = ANY(%s)",
        (system_code, task_ids),
    )
    by_id = {row["task_id"]: row["id"] for row in rows}
    return [(by_id[tid], tid) for tid in task_ids]


def create_suite(db: Database, data: dict[str, Any]) -> dict[str, Any]:
    fields, task_ids = _validate_suite_payload(db, data)
    links = _resolve_task_db_ids(db, fields["system_code"], task_ids)
    ts = now_ms()
    try:
        with db.transaction() as conn:
            row = conn.execute(
                """
                INSERT INTO suite_config
                    (system_code, name, description, version, kind, pass_k,
                     n_minutes, m_minutes, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    fields["system_code"], fields["name"], fields["description"],
                    fields["version"], fields["kind"], fields["pass_k"],
                    fields["n_minutes"], fields["m_minutes"], ts, ts,
                ),
            ).fetchone()
            suite_id = row["id"]
            for suite_task_id, _ in links:
                conn.execute(
                    """
                    INSERT INTO suite_config_task
                        (system_code, suite_id, suite_task_id, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (fields["system_code"], suite_id, suite_task_id, ts, ts),
                )
    except psycopg.errors.UniqueViolation as exc:
        raise ServiceError(
            f"suite (system_code={fields['system_code']!r}, name={fields['name']!r}, "
            f"version={fields['version']!r}) already exists"
        ) from exc
    logger.info(
        "suite created suite_id=%s system_code=%s name=%s version=%s kind=%s "
        "pass_k=%s n_minutes=%s m_minutes=%s task_count=%d",
        suite_id,
        fields["system_code"],
        fields["name"],
        fields["version"],
        fields["kind"],
        fields["pass_k"],
        fields["n_minutes"],
        fields["m_minutes"],
        len(links),
    )
    return get_suite(db, suite_id)


def update_suite(db: Database, suite_id: int, data: dict[str, Any]) -> dict[str, Any]:
    current = db.fetchone("SELECT * FROM suite_config WHERE id = %s", (suite_id,))
    if current is None:
        raise NotFoundError(f"suite {suite_id} not found")
    current_task_ids = [
        row["task_id"]
        for row in db.fetchall(
            "SELECT t.task_id FROM suite_config_task ct "
            "JOIN suite_tasks t ON t.id = ct.suite_task_id "
            "WHERE ct.suite_id = %s ORDER BY t.id",
            (suite_id,),
        )
    ]
    merged = {**dict(current), "task_ids": current_task_ids}
    merged.update(data if isinstance(data, dict) else {})
    fields, task_ids = _validate_suite_payload(
        db, merged, fixed_system=current["system_code"]
    )
    links = _resolve_task_db_ids(db, fields["system_code"], task_ids)
    ts = now_ms()
    try:
        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE suite_config
                SET name = %s, description = %s, version = %s, kind = %s,
                    pass_k = %s, n_minutes = %s, m_minutes = %s
                WHERE id = %s
                """,
                (
                    fields["name"], fields["description"], fields["version"],
                    fields["kind"], fields["pass_k"], fields["n_minutes"],
                    fields["m_minutes"], suite_id,
                ),
            )
            conn.execute(
                "DELETE FROM suite_config_task WHERE suite_id = %s", (suite_id,)
            )
            for suite_task_id, _ in links:
                conn.execute(
                    """
                    INSERT INTO suite_config_task
                        (system_code, suite_id, suite_task_id, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (fields["system_code"], suite_id, suite_task_id, ts, ts),
                )
    except psycopg.errors.UniqueViolation as exc:
        raise ServiceError(
            f"suite (system_code={fields['system_code']!r}, name={fields['name']!r}, "
            f"version={fields['version']!r}) already exists"
        ) from exc
    logger.info(
        "suite updated suite_id=%s system_code=%s name=%s version=%s kind=%s "
        "pass_k=%s task_count=%d",
        suite_id,
        fields["system_code"],
        fields["name"],
        fields["version"],
        fields["kind"],
        fields["pass_k"],
        len(links),
    )
    return get_suite(db, suite_id)


def delete_suite(db: Database, suite_id: int) -> dict[str, Any]:
    suite = db.fetchone("SELECT * FROM suite_config WHERE id = %s", (suite_id,))
    if suite is None:
        raise NotFoundError(f"suite {suite_id} not found")
    run_count = db.fetchone(
        "SELECT COUNT(*) AS n FROM run_record WHERE suite_id = %s", (suite_id,)
    )
    db.execute("DELETE FROM suite_config WHERE id = %s", (suite_id,))
    affected_runs = int(run_count["n"]) if run_count else 0
    logger.info(
        "suite deleted suite_id=%s system_code=%s name=%s version=%s affected_runs=%d",
        suite_id,
        suite["system_code"],
        suite["name"],
        suite["version"],
        affected_runs,
    )
    return {"deleted": True, "suite_id": suite_id, "affected_runs": affected_runs}
