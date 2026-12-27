"""PostgreSQL schema for runs, Trials, Grader results and received OTLP traces.

Table names, columns and indexes are shared by the storage implementation in
:mod:`com.ai.eval.storage.postgres`.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    task_name TEXT NOT NULL,
    target_name TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at DOUBLE PRECISION NOT NULL,
    finished_at DOUBLE PRECISION,
    config_json TEXT NOT NULL,
    summary_json TEXT,
    error TEXT
);

-- Suite version recorded per run (additive/idempotent for existing tables).
ALTER TABLE runs ADD COLUMN IF NOT EXISTS suite_version TEXT;

-- Legacy pre-Trial tables (samples/sample_metrics/sample_hitl) are removed to
-- recreate the Trial-based schema (approved migration strategy).
DROP TABLE IF EXISTS sample_metrics CASCADE;
DROP TABLE IF EXISTS sample_hitl CASCADE;
DROP TABLE IF EXISTS samples CASCADE;

CREATE TABLE IF NOT EXISTS trials (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    trial_index INTEGER NOT NULL,
    trial_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    passed BOOLEAN NOT NULL,
    score DOUBLE PRECISION NOT NULL DEFAULT 0,
    task_json TEXT NOT NULL,
    agent_run_json TEXT NOT NULL,
    outcome_json TEXT NOT NULL DEFAULT '{}',
    latency_ms DOUBLE PRECISION NOT NULL,
    tokens INTEGER NOT NULL,
    cost_usd DOUBLE PRECISION NOT NULL,
    error TEXT,
    hitl_state TEXT,
    hitl_json TEXT,
    preview_trace_id TEXT,
    final_trace_id TEXT,
    PRIMARY KEY (run_id, task_id, trial_index),
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

ALTER TABLE trials ADD COLUMN IF NOT EXISTS score DOUBLE PRECISION NOT NULL DEFAULT 0;
ALTER TABLE trials ADD COLUMN IF NOT EXISTS outcome_json TEXT NOT NULL DEFAULT '{}';

CREATE TABLE IF NOT EXISTS trial_hitl (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    trial_index INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    state TEXT NOT NULL,
    action TEXT,
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    confirm_prompt TEXT,
    previous_trace_id TEXT,
    preview_trace_id TEXT,
    final_trace_id TEXT,
    interrupt_ids_json TEXT NOT NULL DEFAULT '[]',
    requested_at DOUBLE PRECISION NOT NULL,
    decided_at DOUBLE PRECISION,
    reason TEXT,
    inferred BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (run_id, task_id, trial_index, seq),
    FOREIGN KEY (run_id, task_id, trial_index)
        REFERENCES trials(run_id, task_id, trial_index) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS trial_graders (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    trial_index INTEGER NOT NULL,
    position INTEGER NOT NULL,
    grader TEXT NOT NULL,
    metric TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    passed BOOLEAN NOT NULL,
    reason TEXT NOT NULL,
    assertions_json TEXT NOT NULL DEFAULT '[]',
    details_json TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id, trial_index, metric),
    FOREIGN KEY (run_id, task_id, trial_index)
        REFERENCES trials(run_id, task_id, trial_index) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS otel_traces (
    trace_id TEXT PRIMARY KEY,
    service_name TEXT,
    root_span_name TEXT,
    start_time_unix_nano BIGINT NOT NULL DEFAULT 0,
    end_time_unix_nano BIGINT NOT NULL DEFAULT 0,
    duration_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    span_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok',
    resource_json TEXT NOT NULL DEFAULT '{}',
    attributes_json TEXT NOT NULL DEFAULT '{}',
    claimed_by_run TEXT,
    claimed_trial_id TEXT,
    received_at DOUBLE PRECISION NOT NULL
);

ALTER TABLE otel_traces ADD COLUMN IF NOT EXISTS claimed_trial_id TEXT;
-- Legacy correlation column removed when migrating to claimed_trial_id.
ALTER TABLE otel_traces DROP COLUMN IF EXISTS claimed_sample_id;

CREATE TABLE IF NOT EXISTS otel_spans (
    trace_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    parent_span_id TEXT,
    name TEXT NOT NULL,
    kind TEXT,
    start_time_unix_nano BIGINT NOT NULL DEFAULT 0,
    end_time_unix_nano BIGINT NOT NULL DEFAULT 0,
    duration_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    status_code INTEGER,
    status_message TEXT,
    attributes_json TEXT NOT NULL DEFAULT '{}',
    resource_json TEXT NOT NULL DEFAULT '{}',
    events_json TEXT NOT NULL DEFAULT '[]',
    received_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);

CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_trials_run_position ON trials(run_id, position);
CREATE INDEX IF NOT EXISTS idx_trials_trial_id ON trials(run_id, trial_id);
CREATE INDEX IF NOT EXISTS idx_trials_passed ON trials(run_id, passed);
CREATE INDEX IF NOT EXISTS idx_trials_hitl_state ON trials(hitl_state);
CREATE INDEX IF NOT EXISTS idx_trial_graders_metric ON trial_graders(run_id, metric);
CREATE INDEX IF NOT EXISTS idx_trial_hitl_preview ON trial_hitl(preview_trace_id);
CREATE INDEX IF NOT EXISTS idx_trial_hitl_state ON trial_hitl(state);
CREATE INDEX IF NOT EXISTS idx_otel_traces_received ON otel_traces(received_at DESC);
CREATE INDEX IF NOT EXISTS idx_otel_traces_service ON otel_traces(service_name);
CREATE INDEX IF NOT EXISTS idx_otel_spans_trace ON otel_spans(trace_id);
"""
