"""SQLite persistence for runs, samples and metrics.

One file-backed database keeps the MVP self-contained while still providing
queryable history and A/B comparison.  The repository API is intentionally
narrow so it can be swapped for PostgreSQL/ClickHouse later.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..domain import (
    EvalSample,
    MetricResult,
    RunRecord,
    RunSummary,
    SampleResult,
    TargetResult,
)
from ..errors import StoreError
from .schema import SCHEMA


class SQLiteStore:
    def __init__(self, path: str | Path = ".xie-eval/eval.db") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open database {self.path}: {exc}") from exc

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SQLiteStore:  # noqa: PYI034
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @staticmethod
    def _dump(model: Any) -> str:
        return model.model_dump_json()

    def upsert_run(self, run: RunRecord) -> None:
        summary = self._dump(run.summary) if run.summary is not None else None
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs
                        (id, task_name, target_name, status, started_at, finished_at,
                         config_json, summary_json, error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        status=excluded.status,
                        finished_at=excluded.finished_at,
                        summary_json=excluded.summary_json,
                        error=excluded.error
                    """,
                    (
                        run.id,
                        run.task_name,
                        run.target_name,
                        run.status,
                        run.started_at,
                        run.finished_at,
                        json.dumps(run.config, ensure_ascii=False),
                        summary,
                        run.error,
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"failed to save run {run.id}: {exc}") from exc

    def save_run(self, run: RunRecord, samples: Iterable[SampleResult]) -> None:
        sample_list = list(samples)
        summary = self._dump(run.summary) if run.summary is not None else None
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs
                        (id, task_name, target_name, status, started_at, finished_at,
                         config_json, summary_json, error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        task_name=excluded.task_name,
                        target_name=excluded.target_name,
                        status=excluded.status,
                        finished_at=excluded.finished_at,
                        config_json=excluded.config_json,
                        summary_json=excluded.summary_json,
                        error=excluded.error
                    """,
                    (
                        run.id,
                        run.task_name,
                        run.target_name,
                        run.status,
                        run.started_at,
                        run.finished_at,
                        json.dumps(run.config, ensure_ascii=False),
                        summary,
                        run.error,
                    ),
                )
                self._conn.execute(
                    "DELETE FROM sample_metrics WHERE run_id = ?", (run.id,)
                )
                self._conn.execute("DELETE FROM samples WHERE run_id = ?", (run.id,))

                for position, sample_result in enumerate(sample_list):
                    target = sample_result.target
                    self._conn.execute(
                        """
                        INSERT INTO samples
                            (run_id, sample_id, position, status, passed, sample_json,
                             target_json, latency_ms, tokens, cost_usd, error)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run.id,
                            sample_result.sample.id,
                            position,
                            target.status,
                            1 if sample_result.passed else 0,
                            self._dump(sample_result.sample),
                            self._dump(target),
                            target.latency_ms,
                            target.total_tokens,
                            target.cost_usd,
                            target.error,
                        ),
                    )
                    for metric_position, metric in enumerate(sample_result.metrics):
                        self._conn.execute(
                            """
                            INSERT INTO sample_metrics
                                (run_id, sample_id, position, evaluator, metric,
                                 score, passed, reason, details_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                run.id,
                                sample_result.sample.id,
                                metric_position,
                                metric.evaluator,
                                metric.metric,
                                metric.score,
                                1 if metric.passed else 0,
                                metric.reason,
                                json.dumps(
                                    metric.details, ensure_ascii=False, default=str
                                ),
                            ),
                        )
        except sqlite3.Error as exc:
            raise StoreError(f"failed to save run {run.id}: {exc}") from exc

    def get_run(self, run_id: str) -> RunRecord | None:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM runs WHERE id = ?", (run_id,)
                ).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to load run {run_id}: {exc}") from exc
        if row is None:
            return None
        return self._row_to_run(row)

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to list runs: {exc}") from exc
        return [self._row_to_run(row) for row in rows]

    def get_sample_results(self, run_id: str) -> list[SampleResult]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM samples WHERE run_id = ? ORDER BY position",
                    (run_id,),
                ).fetchall()
                metric_rows = self._conn.execute(
                    "SELECT * FROM sample_metrics WHERE run_id = ? ORDER BY sample_id, position",
                    (run_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to load samples for {run_id}: {exc}") from exc

        metrics_by_sample: dict[str, list[MetricResult]] = {}
        for row in metric_rows:
            metrics_by_sample.setdefault(row["sample_id"], []).append(
                MetricResult(
                    evaluator=row["evaluator"],
                    metric=row["metric"],
                    score=row["score"],
                    passed=bool(row["passed"]),
                    reason=row["reason"],
                    details=json.loads(row["details_json"] or "{}"),
                )
            )

        results: list[SampleResult] = []
        for row in rows:
            results.append(
                SampleResult(
                    sample=EvalSample.model_validate_json(row["sample_json"]),
                    target=TargetResult.model_validate_json(row["target_json"]),
                    metrics=metrics_by_sample.get(row["sample_id"], []),
                    passed=bool(row["passed"]),
                )
            )
        return results

    def delete_run(self, run_id: str) -> bool:
        try:
            with self._lock, self._conn:
                cursor = self._conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            raise StoreError(f"failed to delete run {run_id}: {exc}") from exc

    def count_runs(self) -> int:
        try:
            with self._lock:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()
            return int(row["n"])
        except sqlite3.Error as exc:
            raise StoreError(f"failed to count runs: {exc}") from exc

    # ------------------------------------------------------------------
    # OTLP trace storage (received spans are the source of truth for
    # OtelTarget collector mode and for trace inspection).
    # ------------------------------------------------------------------

    def save_otel_spans(
        self, spans: Iterable[dict[str, Any]], *, received_at: float | None = None
    ) -> dict[str, int]:
        """Persist normalised OTLP spans grouped by trace id.

        The same trace can arrive in several OTLP batches, so spans are
        upserted and trace-level aggregates are recomputed from the database.
        """

        now = time.time() if received_at is None else float(received_at)
        by_trace: dict[str, list[dict[str, Any]]] = {}
        for span in spans:
            trace_id = str(span.get("trace_id") or "").strip()
            if not trace_id:
                continue
            by_trace.setdefault(trace_id, []).append(span)
        if not by_trace:
            return {}

        counts: dict[str, int] = {}
        try:
            with self._lock, self._conn:
                for trace_id, trace_spans in by_trace.items():
                    counts[trace_id] = 0
                    for position, span in enumerate(trace_spans):
                        span_id = str(span.get("span_id") or f"span-{position}")
                        start_ns = int(span.get("start_time_unix_nano") or 0)
                        end_ns = int(span.get("end_time_unix_nano") or start_ns)
                        status = span.get("status") or {}
                        self._conn.execute(
                            """
                            INSERT INTO otel_spans
                                (trace_id, span_id, parent_span_id, name, kind,
                                 start_time_unix_nano, end_time_unix_nano, duration_ms,
                                 status_code, status_message, attributes_json,
                                 resource_json, events_json, received_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(trace_id, span_id) DO UPDATE SET
                                parent_span_id=excluded.parent_span_id,
                                name=excluded.name,
                                kind=excluded.kind,
                                start_time_unix_nano=excluded.start_time_unix_nano,
                                end_time_unix_nano=excluded.end_time_unix_nano,
                                duration_ms=excluded.duration_ms,
                                status_code=excluded.status_code,
                                status_message=excluded.status_message,
                                attributes_json=excluded.attributes_json,
                                resource_json=excluded.resource_json,
                                events_json=excluded.events_json,
                                received_at=excluded.received_at
                            """,
                            (
                                trace_id,
                                span_id,
                                span.get("parent_span_id") or None,
                                str(span.get("name") or ""),
                                span.get("kind"),
                                start_ns,
                                end_ns,
                                (end_ns - start_ns) / 1e6 if end_ns >= start_ns else 0.0,
                                status.get("code"),
                                status.get("message") or None,
                                json.dumps(
                                    span.get("attributes") or {},
                                    ensure_ascii=False,
                                    default=str,
                                ),
                                json.dumps(
                                    span.get("resource") or {},
                                    ensure_ascii=False,
                                    default=str,
                                ),
                                json.dumps(
                                    span.get("events") or [],
                                    ensure_ascii=False,
                                    default=str,
                                ),
                                now,
                            ),
                        )
                        counts[trace_id] += 1
                    self._refresh_otel_trace(trace_id, now)
        except sqlite3.Error as exc:
            raise StoreError(f"failed to save OTLP spans: {exc}") from exc
        return counts

    def _refresh_otel_trace(self, trace_id: str, received_at: float) -> None:
        rows = self._conn.execute(
            "SELECT * FROM otel_spans WHERE trace_id = ? ORDER BY start_time_unix_nano, rowid",
            (trace_id,),
        ).fetchall()
        if not rows:
            return
        starts = [int(row["start_time_unix_nano"]) for row in rows]
        ends = [int(row["end_time_unix_nano"]) for row in rows]
        start_ns = min(starts)
        end_ns = max(ends)
        roots = [row for row in rows if not row["parent_span_id"]]
        root = roots[0] if roots else rows[0]
        resource = json.loads(rows[0]["resource_json"] or "{}")
        status = "ok"
        for row in rows:
            if row["status_code"] == 2 or row["status_message"]:
                status = "error"
                break
        service_name = (
            resource.get("service.name")
            or resource.get("service_name")
            or resource.get("serviceName")
        )
        self._conn.execute(
            """
            INSERT INTO otel_traces
                (trace_id, service_name, root_span_name, start_time_unix_nano,
                 end_time_unix_nano, duration_ms, span_count, status,
                 resource_json, attributes_json, received_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trace_id) DO UPDATE SET
                service_name=excluded.service_name,
                root_span_name=excluded.root_span_name,
                start_time_unix_nano=excluded.start_time_unix_nano,
                end_time_unix_nano=excluded.end_time_unix_nano,
                duration_ms=excluded.duration_ms,
                span_count=excluded.span_count,
                status=excluded.status,
                resource_json=excluded.resource_json,
                attributes_json=excluded.attributes_json,
                received_at=excluded.received_at
            """,
            (
                trace_id,
                str(service_name) if service_name is not None else None,
                root["name"],
                start_ns,
                end_ns,
                (end_ns - start_ns) / 1e6 if end_ns >= start_ns else 0.0,
                len(rows),
                status,
                json.dumps(resource, ensure_ascii=False, default=str),
                root["attributes_json"] or "{}",
                received_at,
            ),
        )

    def get_otel_trace(self, trace_id: str) -> dict[str, Any] | None:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM otel_traces WHERE trace_id = ?", (trace_id,)
                ).fetchone()
                if row is None:
                    return None
                span_rows = self._conn.execute(
                    "SELECT * FROM otel_spans WHERE trace_id = ? "
                    "ORDER BY start_time_unix_nano, rowid",
                    (trace_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to load OTLP trace {trace_id}: {exc}") from exc

        return {
            "trace_id": row["trace_id"],
            "service_name": row["service_name"],
            "root_span_name": row["root_span_name"],
            "start_time_unix_nano": row["start_time_unix_nano"],
            "end_time_unix_nano": row["end_time_unix_nano"],
            "duration_ms": row["duration_ms"],
            "span_count": row["span_count"],
            "status": row["status"],
            "resource": json.loads(row["resource_json"] or "{}"),
            "attributes": json.loads(row["attributes_json"] or "{}"),
            "claimed_by_run": row["claimed_by_run"],
            "claimed_sample_id": row["claimed_sample_id"],
            "received_at": row["received_at"],
            "spans": [self._row_to_otel_span(span_row) for span_row in span_rows],
        }

    @staticmethod
    def _row_to_otel_span(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "trace_id": row["trace_id"],
            "span_id": row["span_id"],
            "parent_span_id": row["parent_span_id"],
            "name": row["name"],
            "kind": row["kind"],
            "start_time_unix_nano": row["start_time_unix_nano"],
            "end_time_unix_nano": row["end_time_unix_nano"],
            "duration_ms": row["duration_ms"],
            "status": {
                "code": row["status_code"],
                "message": row["status_message"] or "",
            },
            "attributes": json.loads(row["attributes_json"] or "{}"),
            "resource": json.loads(row["resource_json"] or "{}"),
            "events": json.loads(row["events_json"] or "[]"),
        }

    def list_otel_traces(
        self,
        limit: int = 50,
        *,
        service_name: str | None = None,
        since: float | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if service_name:
            clauses.append("service_name = ?")
            params.append(service_name)
        if since is not None:
            clauses.append("received_at >= ?")
            params.append(float(since))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM otel_traces" + where + " ORDER BY received_at DESC LIMIT ?",
                    (*params, max(1, limit)),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to list OTLP traces: {exc}") from exc
        return [
            {
                "trace_id": row["trace_id"],
                "service_name": row["service_name"],
                "root_span_name": row["root_span_name"],
                "duration_ms": row["duration_ms"],
                "span_count": row["span_count"],
                "status": row["status"],
                "claimed_by_run": row["claimed_by_run"],
                "claimed_sample_id": row["claimed_sample_id"],
                "received_at": row["received_at"],
            }
            for row in rows
        ]

    def find_otel_trace(
        self,
        candidates: dict[str, str],
        *,
        service_name: str | None = None,
        run_id: str | None = None,
        sample_id: str | None = None,
        scan_limit: int = 2000,
    ) -> dict[str, Any] | None:
        """Find the most recent trace whose span/resource attributes match.

        ``candidates`` maps attribute keys to expected string values.
        Traces already claimed by another run are ignored.
        """

        if not candidates:
            return None
        clauses = [
            "(t.claimed_by_run IS NULL OR t.claimed_by_run = ?)",
        ]
        params: list[Any] = [run_id or ""]
        if service_name:
            clauses.append("t.service_name = ?")
            params.append(service_name)
        where = " AND ".join(clauses)
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT s.trace_id, s.attributes_json, s.resource_json, "
                    "t.attributes_json AS trace_attributes_json, t.resource_json AS trace_resource_json "
                    "FROM otel_spans s JOIN otel_traces t ON t.trace_id = s.trace_id "
                    f"WHERE {where} ORDER BY t.received_at DESC, s.start_time_unix_nano LIMIT ?",
                    (*params, max(1, scan_limit)),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to search OTLP traces: {exc}") from exc

        for row in rows:
            attrs: dict[str, Any] = {}
            for raw in (
                row["attributes_json"],
                row["resource_json"],
                row["trace_attributes_json"],
                row["trace_resource_json"],
            ):
                try:
                    data = json.loads(raw or "{}")
                except json.JSONDecodeError:
                    data = {}
                if isinstance(data, dict):
                    attrs.update(data)
            for key, expected in candidates.items():
                actual = attrs.get(key)
                if actual is not None and str(actual) == str(expected):
                    return self.get_otel_trace(row["trace_id"])
        return None

    def claim_otel_trace(
        self,
        trace_id: str,
        *,
        run_id: str,
        sample_id: str,
    ) -> bool:
        try:
            with self._lock, self._conn:
                cursor = self._conn.execute(
                    """
                    UPDATE otel_traces
                    SET claimed_by_run = ?, claimed_sample_id = ?
                    WHERE trace_id = ?
                      AND (claimed_by_run IS NULL OR claimed_by_run = ?)
                    """,
                    (run_id, sample_id, trace_id, run_id),
                )
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            raise StoreError(f"failed to claim OTLP trace {trace_id}: {exc}") from exc

    def claim_next_otel_trace(
        self,
        *,
        run_id: str,
        sample_id: str,
        service_name: str | None = None,
        since: float | None = None,
    ) -> dict[str, Any] | None:
        clauses = ["claimed_by_run IS NULL"]
        params: list[Any] = []
        if service_name:
            clauses.append("service_name = ?")
            params.append(service_name)
        if since is not None:
            clauses.append("received_at >= ?")
            params.append(float(since))
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT trace_id FROM otel_traces WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY received_at ASC LIMIT 1",
                    params,
                ).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to claim next OTLP trace: {exc}") from exc
        if row is None:
            return None
        if not self.claim_otel_trace(row["trace_id"], run_id=run_id, sample_id=sample_id):
            return None
        return self.get_otel_trace(row["trace_id"])

    def count_otel_traces(self) -> int:
        try:
            with self._lock:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM otel_traces").fetchone()
            return int(row["n"])
        except sqlite3.Error as exc:
            raise StoreError(f"failed to count OTLP traces: {exc}") from exc

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> RunRecord:
        return RunRecord(
            id=row["id"],
            task_name=row["task_name"],
            target_name=row["target_name"],
            status=row["status"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            config=json.loads(row["config_json"] or "{}"),
            summary=(
                RunSummary.model_validate_json(row["summary_json"])
                if row["summary_json"]
                else None
            ),
            error=row["error"],
        )
