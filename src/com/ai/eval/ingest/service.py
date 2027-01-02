"""OTLP ingest routing and natural trace services (design doc section 7)."""

from __future__ import annotations

import base64
import gzip
import logging
from typing import Any

from ..core.db import Database, jsonb, now_ms
from ..domain.trace import _detect_kind
from ..errors import NotFoundError
from ..evaluation.transcript import (
    build_transcript,
    extract_first_user_input,
)
from ..logging_setup import trace_log_context
from ..otlp.decoder import OtlpDecodeError, decode_otlp
from ..redaction import redact_otel_span

logger = logging.getLogger(__name__)

TRIAL_ID_ATTRIBUTE = "xie_eval.trial_id"

_SUITE_TABLES = ("ingest_suite_trace", "ingest_suite_span")
_NATURAL_TABLES = ("ingest_natural_trace", "ingest_natural_span")


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


class IngestService:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # OTLP request decoding
    # ------------------------------------------------------------------

    def decode_body(
        self, body: bytes, content_type: str | None, content_encoding: str | None
    ) -> list[dict[str, Any]]:
        encoding = (content_encoding or "").strip().lower()
        if encoding in {"gzip", "x-gzip"}:
            try:
                body = gzip.decompress(body)
            except OSError as exc:
                raise OtlpDecodeError(f"invalid gzip body: {exc}") from exc
        elif encoding not in {"", "identity"}:
            raise OtlpDecodeError(f"unsupported Content-Encoding {encoding!r}")
        return decode_otlp(body, content_type)

    def ingest_spans(self, spans: list[dict[str, Any]]) -> dict[str, Any]:
        by_trace: dict[str, list[dict[str, Any]]] = {}
        for span in spans:
            trace_id = str(span.get("trace_id") or "").strip()
            if not trace_id:
                continue
            by_trace.setdefault(trace_id, []).append(redact_otel_span(span))

        summary: dict[str, Any] = {
            "suite": [],
            "natural": [],
            "discarded": [],
            "span_count": len(spans),
        }
        for trace_id, trace_spans in by_trace.items():
            with trace_log_context(trace_id):
                route = self._route_trace(trace_spans)
                if route is None:
                    logger.warning("otlp trace discarded: trace_id=%s (no route)", trace_id)
                    summary["discarded"].append(trace_id)
                    continue
                kind, system_code, trial_id = route
                if kind == "suite":
                    self._store_trace(
                        trace_spans,
                        trace_tables=_SUITE_TABLES,
                        system_code=system_code,
                        trial_id=trial_id,
                    )
                    summary["suite"].append(trace_id)
                else:
                    self._store_trace(
                        trace_spans,
                        trace_tables=_NATURAL_TABLES,
                        system_code=system_code,
                        trial_id=None,
                    )
                    summary["natural"].append(trace_id)
                logger.info(
                    "otlp trace stored route=%s trace_id=%s system_code=%s trial_id=%s spans=%d",
                    kind,
                    trace_id,
                    system_code,
                    trial_id,
                    len(trace_spans),
                )
        return summary

    def _route_trace(
        self, trace_spans: list[dict[str, Any]]
    ) -> tuple[str, str, int | None] | None:
        trial_raw: Any = None
        for span in trace_spans:
            attrs = span.get("attributes") or {}
            value = attrs.get(TRIAL_ID_ATTRIBUTE)
            if value is not None and str(value).strip() != "":
                trial_raw = value
                break
        if trial_raw is not None:
            try:
                trial_id = int(str(trial_raw).strip())
            except (TypeError, ValueError):
                logger.warning(
                    "otlp trace discarded: invalid %s=%r",
                    TRIAL_ID_ATTRIBUTE,
                    trial_raw,
                )
                return None
            row = self.db.fetchone(
                "SELECT id, system_code FROM run_trials WHERE id = %s", (trial_id,)
            )
            if row is None:
                logger.warning(
                    "otlp trace discarded: %s=%s not found in run_trials",
                    TRIAL_ID_ATTRIBUTE,
                    trial_id,
                )
                return None
            return "suite", str(row["system_code"]), int(row["id"])

        service_name = None
        for span in trace_spans:
            resource = span.get("resource") or {}
            service_name = (
                resource.get("service.name")
                or resource.get("service_name")
                or resource.get("serviceName")
            )
            if service_name:
                break
        if not service_name:
            return None
        system = self.db.fetchone(
            "SELECT code FROM target_system WHERE code = %s", (str(service_name),)
        )
        if system is None:
            return None
        return "natural", str(system["code"]), None

    def _store_trace(
        self,
        trace_spans: list[dict[str, Any]],
        *,
        trace_tables: tuple[str, str],
        system_code: str,
        trial_id: int | None,
    ) -> None:
        trace_table, span_table = trace_tables
        trace_id = str(trace_spans[0]["trace_id"])
        ts = now_ms()
        with self.db.transaction() as conn:
            for position, span in enumerate(trace_spans):
                span_id = str(span.get("span_id") or f"span-{position}")
                start_ns = int(span.get("start_time_unix_nano") or 0)
                end_ns = int(span.get("end_time_unix_nano") or start_ns)
                attrs = _json_safe(span.get("attributes") or {})
                resource = _json_safe(span.get("resource") or {})
                events = _json_safe(span.get("events") or [])
                status = span.get("status") or {}
                kind = _detect_kind(attrs)
                conn.execute(
                    f"""
                    INSERT INTO {span_table}
                        (system_code, trace_id, span_id, parent_span_id, name, kind,
                         start_time_unix_nano, end_time_unix_nano, duration_ms,
                         status_code, status_message, attributes, resource, events,
                         created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (trace_id, span_id) DO UPDATE SET
                        system_code = EXCLUDED.system_code,
                        parent_span_id = EXCLUDED.parent_span_id,
                        name = EXCLUDED.name,
                        kind = EXCLUDED.kind,
                        start_time_unix_nano = EXCLUDED.start_time_unix_nano,
                        end_time_unix_nano = EXCLUDED.end_time_unix_nano,
                        duration_ms = EXCLUDED.duration_ms,
                        status_code = EXCLUDED.status_code,
                        status_message = EXCLUDED.status_message,
                        attributes = EXCLUDED.attributes,
                        resource = EXCLUDED.resource,
                        events = EXCLUDED.events
                    """,
                    (
                        system_code,
                        trace_id,
                        span_id,
                        span.get("parent_span_id") or None,
                        str(span.get("name") or ""),
                        kind,
                        start_ns,
                        end_ns,
                        (end_ns - start_ns) / 1e6 if end_ns >= start_ns else 0.0,
                        status.get("code"),
                        status.get("message") or None,
                        jsonb(attrs),
                        jsonb(resource),
                        jsonb(events),
                        ts,
                        ts,
                    ),
                )
            self._refresh_trace(
                conn,
                trace_id,
                trace_table=trace_table,
                span_table=span_table,
                system_code=system_code,
                trial_id=trial_id,
                ts=ts,
            )

    def _refresh_trace(
        self,
        conn: Any,
        trace_id: str,
        *,
        trace_table: str,
        span_table: str,
        system_code: str,
        trial_id: int | None,
        ts: int,
    ) -> None:
        rows = conn.execute(
            f"SELECT * FROM {span_table} WHERE trace_id = %s "
            "ORDER BY start_time_unix_nano, span_id",
            (trace_id,),
        ).fetchall()
        if not rows:
            return
        starts = [int(row["start_time_unix_nano"] or 0) for row in rows]
        ends = [int(row["end_time_unix_nano"] or 0) for row in rows]
        start_ns = min(starts)
        end_ns = max(ends)
        roots = [row for row in rows if not row["parent_span_id"]]
        root = roots[0] if roots else rows[0]
        resource = rows[0]["resource"] or {}
        service_name = (
            resource.get("service.name")
            or resource.get("service_name")
            or resource.get("serviceName")
        )
        status = "ok"
        for row in rows:
            if row["status_code"] == 2 or row["status_message"]:
                status = "error"
                break
        duration_ms = (end_ns - start_ns) / 1e6 if end_ns >= start_ns else 0.0
        if trace_table == "ingest_suite_trace":
            conn.execute(
                f"""
                INSERT INTO {trace_table}
                    (system_code, trace_id, service_name, root_span_name,
                     start_time_unix_nano, end_time_unix_nano, duration_ms, span_count,
                     status, resource, attributes, trial_id, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (trace_id) DO UPDATE SET
                    system_code = EXCLUDED.system_code,
                    service_name = EXCLUDED.service_name,
                    root_span_name = EXCLUDED.root_span_name,
                    start_time_unix_nano = EXCLUDED.start_time_unix_nano,
                    end_time_unix_nano = EXCLUDED.end_time_unix_nano,
                    duration_ms = EXCLUDED.duration_ms,
                    span_count = EXCLUDED.span_count,
                    status = EXCLUDED.status,
                    resource = EXCLUDED.resource,
                    attributes = EXCLUDED.attributes,
                    trial_id = EXCLUDED.trial_id
                """,
                (
                    system_code, trace_id, str(service_name) if service_name else None,
                    root["name"], start_ns, end_ns, duration_ms, len(rows), status,
                    jsonb(_json_safe(resource)), jsonb(_json_safe(root["attributes"] or {})),
                    trial_id, ts, ts,
                ),
            )
        else:
            conn.execute(
                f"""
                INSERT INTO {trace_table}
                    (system_code, trace_id, service_name, root_span_name,
                     start_time_unix_nano, end_time_unix_nano, duration_ms, span_count,
                     status, resource, attributes, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (trace_id) DO UPDATE SET
                    system_code = EXCLUDED.system_code,
                    service_name = EXCLUDED.service_name,
                    root_span_name = EXCLUDED.root_span_name,
                    start_time_unix_nano = EXCLUDED.start_time_unix_nano,
                    end_time_unix_nano = EXCLUDED.end_time_unix_nano,
                    duration_ms = EXCLUDED.duration_ms,
                    span_count = EXCLUDED.span_count,
                    status = EXCLUDED.status,
                    resource = EXCLUDED.resource,
                    attributes = EXCLUDED.attributes
                """,
                (
                    system_code, trace_id, str(service_name) if service_name else None,
                    root["name"], start_ns, end_ns, duration_ms, len(rows), status,
                    jsonb(_json_safe(resource)), jsonb(_json_safe(root["attributes"] or {})),
                    ts, ts,
                ),
            )

    # ------------------------------------------------------------------
    # Natural traces (read + task prefill)
    # ------------------------------------------------------------------

    def list_natural_traces(
        self, system_code: str | None = None, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        if system_code:
            return self.db.fetchall(
                "SELECT * FROM ingest_natural_trace WHERE system_code = %s "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                (system_code, int(limit)),
            )
        return self.db.fetchall(
            "SELECT * FROM ingest_natural_trace "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (int(limit),),
        )

    def get_natural_trace(self, trace_db_id: int) -> dict[str, Any]:
        row = self.db.fetchone(
            "SELECT * FROM ingest_natural_trace WHERE id = %s", (trace_db_id,)
        )
        if row is None:
            raise NotFoundError(f"natural trace {trace_db_id} not found")
        spans = self.db.fetchall(
            "SELECT * FROM ingest_natural_span WHERE trace_id = %s "
            "ORDER BY start_time_unix_nano ASC, span_id ASC",
            (row["trace_id"],),
        )
        return {**row, "spans": spans}

    def natural_trace_prefill(self, trace_db_id: int) -> dict[str, Any]:
        trace = self.get_natural_trace(trace_db_id)
        transcript = build_transcript(
            trace["spans"], trial_id="", agent_name=trace.get("service_name") or ""
        )
        return {
            "trace_id": trace["trace_id"],
            "system_code": trace["system_code"],
            "input": extract_first_user_input(transcript),
            "final_answer": transcript.final_answer or "",
        }
