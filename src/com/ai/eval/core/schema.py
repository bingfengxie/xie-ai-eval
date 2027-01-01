"""PostgreSQL schema (12 tables) for the service architecture.

Conventions:
- every table has ``id BIGSERIAL PRIMARY KEY``;
- every table ends with ``created_at`` / ``updated_at`` epoch milliseconds;
- ``updated_at`` is maintained by a shared trigger function;
- JSONB columns have no ``_json`` suffix;
- every business table carries ``system_code`` referencing ``target_system.code``.
"""

from __future__ import annotations

TABLES = (
    "target_system",
    "suite_config",
    "suite_tasks",
    "suite_task_file",
    "suite_config_task",
    "run_record",
    "run_trials",
    "run_trial_grader",
    "ingest_suite_trace",
    "ingest_suite_span",
    "ingest_natural_trace",
    "ingest_natural_span",
)

TRIGGER_FUNCTION = """
CREATE OR REPLACE FUNCTION xie_set_updated_at() RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = (extract(epoch from clock_timestamp()) * 1000)::bigint;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

SCHEMA = """
CREATE OR REPLACE FUNCTION xie_set_updated_at() RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = (extract(epoch from clock_timestamp()) * 1000)::bigint;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS target_system (
    id BIGSERIAL PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    description TEXT,
    state TEXT NOT NULL DEFAULT 'enabled',
    base_url TEXT NOT NULL,
    tenant TEXT NOT NULL,
    username TEXT NOT NULL,
    password TEXT NOT NULL,
    timeout_s DOUBLE PRECISION NOT NULL DEFAULT 300,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS suite_config (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL REFERENCES target_system(code),
    name TEXT NOT NULL,
    description TEXT,
    version TEXT NOT NULL,
    kind TEXT NOT NULL,
    pass_k INTEGER NOT NULL,
    n_minutes INTEGER NOT NULL,
    m_minutes INTEGER NOT NULL,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (system_code, name, version)
);

CREATE TABLE IF NOT EXISTS suite_tasks (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL REFERENCES target_system(code),
    task_id TEXT NOT NULL,
    kinds JSONB NOT NULL,
    input TEXT NOT NULL,
    confirmation JSONB,
    graders JSONB NOT NULL,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (system_code, task_id)
);

CREATE TABLE IF NOT EXISTS suite_task_file (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    task_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (system_code, task_id, filename),
    FOREIGN KEY (system_code, task_id)
        REFERENCES suite_tasks(system_code, task_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS suite_config_task (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    suite_id BIGINT NOT NULL REFERENCES suite_config(id) ON DELETE CASCADE,
    suite_task_id BIGINT NOT NULL REFERENCES suite_tasks(id) ON DELETE CASCADE,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (suite_id, suite_task_id)
);

CREATE TABLE IF NOT EXISTS run_record (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL REFERENCES target_system(code),
    suite_id BIGINT REFERENCES suite_config(id) ON DELETE SET NULL,
    state TEXT NOT NULL DEFAULT 'init',
    snapshot JSONB NOT NULL,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_trials (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    run_id BIGINT NOT NULL REFERENCES run_record(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    trial_index INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'init',
    task_snapshot JSONB NOT NULL,
    invoke_status TEXT NOT NULL DEFAULT 'pending',
    output TEXT,
    error TEXT,
    hitl JSONB,
    passed BOOLEAN NOT NULL DEFAULT FALSE,
    score DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (run_id, task_id, trial_index)
);

CREATE TABLE IF NOT EXISTS run_trial_grader (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    run_id BIGINT NOT NULL,
    trial_id BIGINT NOT NULL REFERENCES run_trials(id) ON DELETE CASCADE,
    grader TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    passed BOOLEAN NOT NULL,
    reason TEXT NOT NULL,
    assertions JSONB NOT NULL,
    details JSONB NOT NULL,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (trial_id, grader)
);

CREATE TABLE IF NOT EXISTS ingest_suite_trace (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    trace_id TEXT UNIQUE NOT NULL,
    service_name TEXT,
    root_span_name TEXT,
    start_time_unix_nano BIGINT,
    end_time_unix_nano BIGINT,
    duration_ms DOUBLE PRECISION,
    span_count INTEGER,
    status TEXT,
    resource JSONB,
    attributes JSONB,
    trial_id BIGINT,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_suite_span (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    parent_span_id TEXT,
    name TEXT,
    kind TEXT,
    start_time_unix_nano BIGINT,
    end_time_unix_nano BIGINT,
    duration_ms DOUBLE PRECISION,
    status_code INTEGER,
    status_message TEXT,
    attributes JSONB,
    resource JSONB,
    events JSONB,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (trace_id, span_id)
);

CREATE TABLE IF NOT EXISTS ingest_natural_trace (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    trace_id TEXT UNIQUE NOT NULL,
    service_name TEXT,
    root_span_name TEXT,
    start_time_unix_nano BIGINT,
    end_time_unix_nano BIGINT,
    duration_ms DOUBLE PRECISION,
    span_count INTEGER,
    status TEXT,
    resource JSONB,
    attributes JSONB,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_natural_span (
    id BIGSERIAL PRIMARY KEY,
    system_code TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    parent_span_id TEXT,
    name TEXT,
    kind TEXT,
    start_time_unix_nano BIGINT,
    end_time_unix_nano BIGINT,
    duration_ms DOUBLE PRECISION,
    status_code INTEGER,
    status_message TEXT,
    attributes JSONB,
    resource JSONB,
    events JSONB,
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    UNIQUE (trace_id, span_id)
);

CREATE INDEX IF NOT EXISTS idx_suite_config_system ON suite_config(system_code);
CREATE INDEX IF NOT EXISTS idx_suite_tasks_system ON suite_tasks(system_code);
CREATE INDEX IF NOT EXISTS idx_suite_config_task_suite ON suite_config_task(suite_id);
CREATE INDEX IF NOT EXISTS idx_run_record_system ON run_record(system_code, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_run_record_state ON run_record(state);
CREATE INDEX IF NOT EXISTS idx_run_trials_run ON run_trials(run_id);
CREATE INDEX IF NOT EXISTS idx_run_trials_state ON run_trials(state);
CREATE INDEX IF NOT EXISTS idx_run_trial_grader_run ON run_trial_grader(run_id, grader);
CREATE INDEX IF NOT EXISTS idx_ingest_suite_trace_trial ON ingest_suite_trace(trial_id);
CREATE INDEX IF NOT EXISTS idx_ingest_suite_span_trace ON ingest_suite_span(trace_id, start_time_unix_nano);
CREATE INDEX IF NOT EXISTS idx_ingest_natural_trace_system ON ingest_natural_trace(system_code, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ingest_natural_span_trace ON ingest_natural_span(trace_id, start_time_unix_nano);
"""

# One BEFORE UPDATE trigger per table.
TRIGGERS = "\n".join(
    f"""
DROP TRIGGER IF EXISTS trg_{table}_updated_at ON {table};
CREATE TRIGGER trg_{table}_updated_at
    BEFORE UPDATE ON {table}
    FOR EACH ROW EXECUTE FUNCTION xie_set_updated_at();
"""
    for table in TABLES
)


def drop_tables_sql() -> str:
    names = ", ".join(TABLES)
    return f"DROP TABLE IF EXISTS {names} CASCADE;"


FULL_SCHEMA = SCHEMA + "\n" + TRIGGERS
