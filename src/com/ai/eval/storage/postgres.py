"""PostgreSQL persistence for runs, trials, graders and received OTLP traces.

This backend implements the full :class:`~com.ai.eval.storage.contract.RunStore`
surface plus OTLP trace storage, so the application and OTLP receiver are
independent of the concrete database driver.

A single connection is shared behind a re-entrant lock because the OTLP
receiver runs in HTTP worker threads while evaluation runs in the asyncio
thread.  Writes use explicit transactions so a run/trial/grader batch is
atomic; reads run in autocommit mode to avoid long-lived snapshots.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Iterable
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from ..domain import (
    AgentRunResult,
    AssertionResult,
    EvaluationRun,
    GraderResult,
    HitlInfo,
    RunSummary,
    Task,
    TrialResult,
)
from ..errors import StoreError
from ..hitl import aggregate_hitl_state
from ..redaction import redact_otel_span
from .schema import SCHEMA

logger = logging.getLogger(__name__)

DEFAULT_POSTGRES_DSN = "postgresql://act:act@127.0.0.1:5432/xie_eval"


def _safe_dsn(dsn: str) -> str:
    return re.sub(r"(://[^:/@]+:)[^@]+@", r"\1***@", dsn)


def init_postgres_database(dsn: str = DEFAULT_POSTGRES_DSN) -> str:
    """Create the target database (if missing) and all tables/indexes.

    Returns the database name.  The connection DSN is left untouched; an
    administrative connection to the ``postgres`` database is derived only for
    the ``CREATE DATABASE`` statement.
    """

    params = conninfo_to_dict(dsn)
    dbname = params.get("dbname") or "xie_eval"
    admin = make_conninfo(**{**params, "dbname": "postgres"})
    try:
        with psycopg.connect(admin, autocommit=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
            ).fetchone()
            if not exists:
                conn.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname))
                )
                logger.info("created PostgreSQL database %s", dbname)
    except psycopg.Error as exc:
        raise StoreError(
            f"cannot create PostgreSQL database {dbname!r} via "
            f"{_safe_dsn(admin)}: {exc}"
        ) from exc

    # Opening the store applies the schema.
    with PostgresStore(dsn):
        pass
    logger.info("PostgreSQL schema ready in database %s", dbname)
    return dbname


class PostgresStore:
    backend = "postgres"

    def __init__(self, dsn: str = DEFAULT_POSTGRES_DSN) -> None:
        self.dsn = dsn
        self.label = _safe_dsn(dsn)
        self._lock = threading.RLock()
        try:
            self._conn = psycopg.connect(
                dsn,
                row_factory=dict_row,
                autocommit=True,
                application_name="xie-ai-eval",
            )
            self._conn.execute(SCHEMA)
        except psycopg.Error as exc:
            raise StoreError(
                f"cannot open PostgreSQL database {self.label}: {exc}"
            ) from exc
        logger.info("connected to PostgreSQL %s", self.label)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> PostgresStore:  # noqa: PYI034
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @staticmethod
    def _dump(model: Any) -> str:
        return model.model_dump_json()

    def upsert_run(self, run: EvaluationRun) -> None:
        summary = self._dump(run.summary) if run.summary is not None else None
        try:
            with self._lock, self._conn.transaction():
                self._conn.execute(
                    """
                    INSERT INTO runs
                        (id, task_name, target_name, status, started_at, finished_at,
                         config_json, summary_json, error, suite_version)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        status = EXCLUDED.status,
                        finished_at = EXCLUDED.finished_at,
                        summary_json = EXCLUDED.summary_json,
                        error = EXCLUDED.error,
                        suite_version = EXCLUDED.suite_version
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
                        run.suite_version,
                    ),
                )
        except psycopg.Error as exc:
            raise StoreError(f"failed to save run {run.id}: {exc}") from exc

    def save_run(self, run: EvaluationRun, trials: Iterable[TrialResult]) -> None:
        trial_list = list(trials)
        summary = self._dump(run.summary) if run.summary is not None else None
        try:
            with self._lock, self._conn.transaction():
                self._conn.execute(
                    """
                    INSERT INTO runs
                        (id, task_name, target_name, status, started_at, finished_at,
                         config_json, summary_json, error, suite_version)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        task_name = EXCLUDED.task_name,
                        target_name = EXCLUDED.target_name,
                        status = EXCLUDED.status,
                        finished_at = EXCLUDED.finished_at,
                        config_json = EXCLUDED.config_json,
                        summary_json = EXCLUDED.summary_json,
                        error = EXCLUDED.error,
                        suite_version = EXCLUDED.suite_version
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
                        run.suite_version,
                    ),
                )
                self._conn.execute(
                    "DELETE FROM trial_graders WHERE run_id = %s", (run.id,)
                )
                self._conn.execute(
                    "DELETE FROM trial_hitl WHERE run_id = %s", (run.id,)
                )
                self._conn.execute("DELETE FROM trials WHERE run_id = %s", (run.id,))

                for position, trial_result in enumerate(trial_list):
                    agent_run = trial_result.agent_harness
                    chain = list(agent_run.hitl_chain or [])
                    if not chain and agent_run.hitl is not None:
                        chain = [agent_run.hitl]
                    self._conn.execute(
                        """
                        INSERT INTO trials
                            (run_id, task_id, trial_index, trial_id, position,
                             status, passed, score, task_json, agent_run_json,
                             outcome_json, latency_ms, tokens, cost_usd, error,
                             hitl_state, hitl_json, preview_trace_id,
                             final_trace_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            run.id,
                            trial_result.task_id,
                            trial_result.trial_index,
                            trial_result.trial_id,
                            position,
                            agent_run.status,
                            trial_result.passed,
                            trial_result.score,
                            self._dump(trial_result.task),
                            self._dump(agent_run),
                            json.dumps(trial_result.outcome, ensure_ascii=False),
                            agent_run.latency_ms,
                            agent_run.total_tokens,
                            agent_run.cost_usd,
                            agent_run.error,
                            aggregate_hitl_state(chain),
                            (
                                json.dumps(
                                    [
                                        interaction.model_dump(mode="json")
                                        for interaction in chain
                                    ],
                                    ensure_ascii=False,
                                )
                                if chain
                                else None
                            ),
                            chain[0].preview_trace_id if chain else None,
                            chain[-1].final_trace_id if chain else None,
                        ),
                    )
                    for interaction in chain:
                        self._conn.execute(
                            """
                            INSERT INTO trial_hitl
                                (run_id, task_id, trial_index, seq, state, action,
                                 tool_calls_json, confirm_prompt,
                                 previous_trace_id, preview_trace_id,
                                 final_trace_id, interrupt_ids_json,
                                 requested_at, decided_at, reason, inferred)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                    %s, %s, %s, %s, %s)
                            """,
                            (
                                run.id,
                                trial_result.task_id,
                                trial_result.trial_index,
                                interaction.seq,
                                interaction.state,
                                interaction.action,
                                json.dumps(
                                    interaction.tool_calls,
                                    ensure_ascii=False,
                                    default=str,
                                ),
                                interaction.confirm_prompt,
                                interaction.previous_trace_id,
                                interaction.preview_trace_id,
                                interaction.final_trace_id,
                                json.dumps(
                                    interaction.interrupt_ids,
                                    ensure_ascii=False,
                                ),
                                interaction.received_at,
                                interaction.decided_at,
                                interaction.reason,
                                interaction.inferred,
                            ),
                        )
                    for metric_position, metric in enumerate(trial_result.metrics):
                        self._conn.execute(
                            """
                            INSERT INTO trial_graders
                                (run_id, task_id, trial_index, position, grader,
                                 metric, score, passed, reason, assertions_json,
                                 details_json)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                run.id,
                                trial_result.task_id,
                                trial_result.trial_index,
                                metric_position,
                                metric.grader,
                                metric.metric,
                                metric.score,
                                metric.passed,
                                metric.reason,
                                json.dumps(
                                    [
                                        assertion.model_dump(mode="json")
                                        for assertion in metric.assertions
                                    ],
                                    ensure_ascii=False,
                                    default=str,
                                ),
                                json.dumps(
                                    metric.details, ensure_ascii=False, default=str
                                ),
                            ),
                        )
        except psycopg.Error as exc:
            raise StoreError(f"failed to save run {run.id}: {exc}") from exc

    def get_run(self, run_id: str) -> EvaluationRun | None:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM runs WHERE id = %s", (run_id,)
                ).fetchone()
        except psycopg.Error as exc:
            raise StoreError(f"failed to load run {run_id}: {exc}") from exc
        if row is None:
            return None
        return self._row_to_run(row)

    def list_runs(self, limit: int = 50) -> list[EvaluationRun]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM runs ORDER BY started_at DESC LIMIT %s",
                    (max(1, limit),),
                ).fetchall()
        except psycopg.Error as exc:
            raise StoreError(f"failed to list runs: {exc}") from exc
        return [self._row_to_run(row) for row in rows]

    def get_trial_results(self, run_id: str) -> list[TrialResult]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM trials WHERE run_id = %s ORDER BY position",
                    (run_id,),
                ).fetchall()
                metric_rows = self._conn.execute(
                    "SELECT * FROM trial_graders WHERE run_id = %s "
                    "ORDER BY task_id, trial_index, position",
                    (run_id,),
                ).fetchall()
                hitl_rows = self._conn.execute(
                    "SELECT * FROM trial_hitl WHERE run_id = %s "
                    "ORDER BY task_id, trial_index, seq",
                    (run_id,),
                ).fetchall()
        except psycopg.Error as exc:
            raise StoreError(f"failed to load trials for {run_id}: {exc}") from exc

        graders_by_trial: dict[tuple[str, int], list[GraderResult]] = {}
        for row in metric_rows:
            key = (row["task_id"], int(row["trial_index"]))
            graders_by_trial.setdefault(key, []).append(
                GraderResult(
                    grader=row["grader"],
                    metric=row["metric"],
                    score=row["score"],
                    passed=bool(row["passed"]),
                    reason=row["reason"],
                    assertions=[
                        AssertionResult.model_validate(item)
                        for item in json.loads(row.get("assertions_json") or "[]")
                    ],
                    details=json.loads(row["details_json"] or "{}"),
                )
            )

        hitl_by_trial: dict[tuple[str, int], list[HitlInfo]] = {}
        for row in hitl_rows:
            key = (row["task_id"], int(row["trial_index"]))
            hitl_by_trial.setdefault(key, []).append(
                HitlInfo(
                    seq=row["seq"],
                    state=row["state"],
                    action=row["action"],
                    tool_calls=json.loads(row["tool_calls_json"] or "[]"),
                    confirm_prompt=row["confirm_prompt"],
                    previous_trace_id=row["previous_trace_id"],
                    preview_trace_id=row["preview_trace_id"],
                    final_trace_id=row["final_trace_id"],
                    interrupt_ids=json.loads(row["interrupt_ids_json"] or "[]"),
                    received_at=row["requested_at"],
                    decided_at=row["decided_at"],
                    reason=row["reason"],
                    inferred=bool(row["inferred"]),
                )
            )

        results: list[TrialResult] = []
        for row in rows:
            key = (row["task_id"], int(row["trial_index"]))
            agent_run = AgentRunResult.model_validate_json(row["agent_run_json"])
            chain = hitl_by_trial.get(key)
            if chain:
                agent_run.hitl_chain = chain
                agent_run.hitl = chain[-1]
            results.append(
                TrialResult(
                    task=Task.model_validate_json(row["task_json"]),
                    task_id=row["task_id"],
                    trial_index=int(row["trial_index"]),
                    trial_id=row["trial_id"],
                    agent_harness=agent_run,
                    metrics=graders_by_trial.get(key, []),
                    passed=bool(row["passed"]),
                    score=float(row.get("score") or 0.0),
                    outcome=json.loads(row.get("outcome_json") or "{}"),
                )
            )
        return results

    def delete_run(self, run_id: str) -> bool:
        try:
            with self._lock, self._conn.transaction():
                cursor = self._conn.execute(
                    "DELETE FROM runs WHERE id = %s", (run_id,)
                )
            return cursor.rowcount > 0
        except psycopg.Error as exc:
            raise StoreError(f"failed to delete run {run_id}: {exc}") from exc

    def count_runs(self) -> int:
        try:
            with self._lock:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()
            return int(row["n"])
        except psycopg.Error as exc:
            raise StoreError(f"failed to count runs: {exc}") from exc

    # ------------------------------------------------------------------
    # OTLP trace storage
    # ------------------------------------------------------------------

    def save_otel_spans(
        self, spans: Iterable[dict[str, Any]], *, received_at: float | None = None
    ) -> dict[str, int]:
        now = time.time() if received_at is None else float(received_at)
        by_trace: dict[str, list[dict[str, Any]]] = {}
        for span in spans:
            trace_id = str(span.get("trace_id") or "").strip()
            if not trace_id:
                continue
            by_trace.setdefault(trace_id, []).append(redact_otel_span(span))
        if not by_trace:
            return {}

        counts: dict[str, int] = {}
        try:
            with self._lock, self._conn.transaction():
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
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (trace_id, span_id) DO UPDATE SET
                                parent_span_id = EXCLUDED.parent_span_id,
                                name = EXCLUDED.name,
                                kind = EXCLUDED.kind,
                                start_time_unix_nano = EXCLUDED.start_time_unix_nano,
                                end_time_unix_nano = EXCLUDED.end_time_unix_nano,
                                duration_ms = EXCLUDED.duration_ms,
                                status_code = EXCLUDED.status_code,
                                status_message = EXCLUDED.status_message,
                                attributes_json = EXCLUDED.attributes_json,
                                resource_json = EXCLUDED.resource_json,
                                events_json = EXCLUDED.events_json,
                                received_at = EXCLUDED.received_at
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
        except psycopg.Error as exc:
            raise StoreError(f"failed to save OTLP spans: {exc}") from exc
        return counts

    def _refresh_otel_trace(self, trace_id: str, received_at: float) -> None:
        rows = self._conn.execute(
            "SELECT * FROM otel_spans WHERE trace_id = %s "
            "ORDER BY start_time_unix_nano, span_id",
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
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (trace_id) DO UPDATE SET
                service_name = EXCLUDED.service_name,
                root_span_name = EXCLUDED.root_span_name,
                start_time_unix_nano = EXCLUDED.start_time_unix_nano,
                end_time_unix_nano = EXCLUDED.end_time_unix_nano,
                duration_ms = EXCLUDED.duration_ms,
                span_count = EXCLUDED.span_count,
                status = EXCLUDED.status,
                resource_json = EXCLUDED.resource_json,
                attributes_json = EXCLUDED.attributes_json,
                received_at = EXCLUDED.received_at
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
                    "SELECT * FROM otel_traces WHERE trace_id = %s", (trace_id,)
                ).fetchone()
                if row is None:
                    return None
                span_rows = self._conn.execute(
                    "SELECT * FROM otel_spans WHERE trace_id = %s "
                    "ORDER BY start_time_unix_nano, span_id",
                    (trace_id,),
                ).fetchall()
        except psycopg.Error as exc:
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
            "claimed_trial_id": row["claimed_trial_id"],
            "received_at": row["received_at"],
            "spans": [self._row_to_otel_span(span_row) for span_row in span_rows],
        }

    @staticmethod
    def _row_to_otel_span(row: dict[str, Any]) -> dict[str, Any]:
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
            clauses.append("service_name = %s")
            params.append(service_name)
        if since is not None:
            clauses.append("received_at >= %s")
            params.append(float(since))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM otel_traces"
                    + where
                    + " ORDER BY received_at DESC LIMIT %s",
                    (*params, max(1, limit)),
                ).fetchall()
        except psycopg.Error as exc:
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
                "claimed_trial_id": row["claimed_trial_id"],
                "received_at": row["received_at"],
            }
            for row in rows
        ]

    def list_otel_traces_for_trial(
        self,
        trial_id: str,
        *,
        trial_attr: str = "xie_eval.trial_id",
        fallback: dict[str, str] | None = None,
        service_name: str | None = None,
        run_id: str | None = None,
        since: float | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Return every trace belonging to one Trial's business flow.

        Matches the primary trial attribute plus optional session/thread
        fallbacks (a real user's ``/resume`` has no trial-id header).
        """

        clauses = ["(t.claimed_by_run IS NULL OR t.claimed_by_run = %s)"]
        params: list[Any] = [run_id or ""]
        if service_name:
            clauses.append("t.service_name = %s")
            params.append(service_name)
        if since is not None:
            clauses.append("t.received_at >= %s")
            params.append(float(since))
        matches = ["(s.attributes_json::jsonb ->> %s) = %s"]
        params.extend([trial_attr, trial_id])
        for key, value in (fallback or {}).items():
            matches.append("(s.attributes_json::jsonb ->> %s) = %s")
            params.extend([str(key), str(value)])
        clauses.append("(" + " OR ".join(matches) + ")")
        sql = (
            "SELECT t.trace_id FROM otel_traces t "
            "JOIN otel_spans s ON s.trace_id = t.trace_id WHERE "
            + " AND ".join(clauses)
            + " GROUP BY t.trace_id, t.start_time_unix_nano "
            "ORDER BY t.start_time_unix_nano ASC LIMIT %s"
        )
        params.append(max(1, limit))
        try:
            with self._lock:
                rows = self._conn.execute(sql, params).fetchall()
        except psycopg.Error as exc:
            raise StoreError(
                f"failed to list OTLP traces for trial {trial_id}: {exc}"
            ) from exc
        traces: list[dict[str, Any]] = []
        for row in rows:
            trace = self.get_otel_trace(row["trace_id"])
            if trace is not None:
                traces.append(trace)
        return traces

    def find_otel_trace(
        self,
        candidates: dict[str, str],
        *,
        service_name: str | None = None,
        run_id: str | None = None,
        trial_id: str | None = None,
        status: str | None = None,
        since: float | None = None,
        root_span_name_like: str | None = None,
        exclude_trace_id: str | None = None,
        scan_limit: int = 2000,
    ) -> dict[str, Any] | None:
        if not candidates:
            return None
        clauses = ["(t.claimed_by_run IS NULL OR t.claimed_by_run = %s)"]
        params: list[Any] = [run_id or ""]
        if service_name:
            clauses.append("t.service_name = %s")
            params.append(service_name)
        if status:
            clauses.append("t.status = %s")
            params.append(status)
        if since is not None:
            clauses.append("t.received_at >= %s")
            params.append(float(since))
        if root_span_name_like:
            clauses.append("t.root_span_name LIKE %s")
            params.append(root_span_name_like)
        if exclude_trace_id:
            clauses.append("t.trace_id <> %s")
            params.append(exclude_trace_id)
        where = " AND ".join(clauses)
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT s.trace_id, s.attributes_json, s.resource_json, "
                    "t.attributes_json AS trace_attributes_json, "
                    "t.resource_json AS trace_resource_json "
                    "FROM otel_spans s JOIN otel_traces t ON t.trace_id = s.trace_id "
                    f"WHERE {where} "
                    "ORDER BY CASE WHEN t.status = 'ok' THEN 0 ELSE 1 END, "
                    "t.received_at DESC, t.end_time_unix_nano DESC, "
                    "s.start_time_unix_nano DESC LIMIT %s",
                    (*params, max(1, scan_limit)),
                ).fetchall()
        except psycopg.Error as exc:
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
        trial_id: str,
    ) -> bool:
        try:
            with self._lock, self._conn.transaction():
                cursor = self._conn.execute(
                    """
                    UPDATE otel_traces
                    SET claimed_by_run = %s, claimed_trial_id = %s
                    WHERE trace_id = %s
                      AND (claimed_by_run IS NULL OR claimed_by_run = %s)
                    """,
                    (run_id, trial_id, trace_id, run_id),
                )
            return cursor.rowcount > 0
        except psycopg.Error as exc:
            raise StoreError(
                f"failed to claim OTLP trace {trace_id}: {exc}"
            ) from exc

    def claim_next_otel_trace(
        self,
        *,
        run_id: str,
        trial_id: str,
        service_name: str | None = None,
        since: float | None = None,
    ) -> dict[str, Any] | None:
        clauses = ["claimed_by_run IS NULL"]
        params: list[Any] = []
        if service_name:
            clauses.append("service_name = %s")
            params.append(service_name)
        if since is not None:
            clauses.append("received_at >= %s")
            params.append(float(since))
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT trace_id FROM otel_traces WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY received_at ASC LIMIT 1",
                    params,
                ).fetchone()
        except psycopg.Error as exc:
            raise StoreError(f"failed to claim next OTLP trace: {exc}") from exc
        if row is None:
            return None
        if not self.claim_otel_trace(
            row["trace_id"], run_id=run_id, trial_id=trial_id
        ):
            return None
        return self.get_otel_trace(row["trace_id"])

    def count_otel_traces(self) -> int:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM otel_traces"
                ).fetchone()
            return int(row["n"])
        except psycopg.Error as exc:
            raise StoreError(f"failed to count OTLP traces: {exc}") from exc

    @staticmethod
    def _row_to_run(row: dict[str, Any]) -> EvaluationRun:
        return EvaluationRun(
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
            suite_version=row.get("suite_version"),
        )
