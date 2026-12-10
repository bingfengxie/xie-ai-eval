"""PostgreSQL schema for runs, samples, metrics and received OTLP traces.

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

CREATE TABLE IF NOT EXISTS samples (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    passed BOOLEAN NOT NULL,
    sample_json TEXT NOT NULL,
    target_json TEXT NOT NULL,
    latency_ms DOUBLE PRECISION NOT NULL,
    tokens INTEGER NOT NULL,
    cost_usd DOUBLE PRECISION NOT NULL,
    error TEXT,
    PRIMARY KEY (run_id, sample_id),
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sample_metrics (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    evaluator TEXT NOT NULL,
    metric TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    passed BOOLEAN NOT NULL,
    reason TEXT NOT NULL,
    details_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sample_id, metric),
    FOREIGN KEY (run_id, sample_id) REFERENCES samples(run_id, sample_id)
        ON DELETE CASCADE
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
    claimed_sample_id TEXT,
    received_at DOUBLE PRECISION NOT NULL
);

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
CREATE INDEX IF NOT EXISTS idx_metrics_metric ON sample_metrics(run_id, metric);
CREATE INDEX IF NOT EXISTS idx_samples_passed ON samples(run_id, passed);
CREATE INDEX IF NOT EXISTS idx_otel_traces_received ON otel_traces(received_at DESC);
CREATE INDEX IF NOT EXISTS idx_otel_traces_service ON otel_traces(service_name);
CREATE INDEX IF NOT EXISTS idx_otel_spans_trace ON otel_spans(trace_id);
"""
