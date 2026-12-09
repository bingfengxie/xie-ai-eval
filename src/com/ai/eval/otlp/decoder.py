"""Decode standard OTLP/HTTP trace payloads (protobuf or JSON) to span dicts.

The output is deliberately close to the OTel collector JSON wire shape used by
:meth:`TargetTrace.from_otel_spans`, but timestamps are ints and attributes are
plain Python values.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

PROTOBUF_CONTENT_TYPES = {
    "application/x-protobuf",
    "application/protobuf",
    "application/octet-stream",
}
JSON_CONTENT_TYPES = {"application/json", "text/json"}


class OtlpDecodeError(ValueError):
    """Raised when an OTLP request body cannot be decoded."""


def decode_otlp(body: bytes, content_type: str | None) -> list[dict[str, Any]]:
    """Return a flat list of normalised spans from an OTLP traces request."""

    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type in JSON_CONTENT_TYPES:
        return _decode_json(body)
    if media_type in PROTOBUF_CONTENT_TYPES or not media_type:
        # Prefer protobuf (the OTLP default); fall back to JSON when the body
        # clearly looks like JSON and protobuf parsing fails.
        try:
            return _decode_protobuf(body)
        except Exception as exc:  # noqa: BLE001 - fallback below
            try:
                return _decode_json(body)
            except Exception:  # noqa: BLE001
                raise OtlpDecodeError(f"invalid OTLP protobuf payload: {exc}") from exc
    raise OtlpDecodeError(
        f"unsupported Content-Type {media_type!r}; expected application/x-protobuf or application/json"
    )


def encode_otlp_response(*, json_response: bool, partial_message: str | None = None) -> bytes:
    """Build an ExportTraceServiceResponse matching the request encoding."""

    if json_response:
        payload: dict[str, Any] = {}
        if partial_message:
            payload["partialSuccess"] = {"errorMessage": partial_message}
        return json.dumps(payload).encode("utf-8")

    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
        ExportTraceServiceResponse,
    )

    response = ExportTraceServiceResponse()
    if partial_message:
        response.partial_success.error_message = partial_message
    return response.SerializeToString()


# ---------------------------------------------------------------------------
# Protobuf
# ---------------------------------------------------------------------------


def _decode_protobuf(body: bytes) -> list[dict[str, Any]]:
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
        ExportTraceServiceRequest,
    )

    request = ExportTraceServiceRequest()
    request.ParseFromString(body)
    spans: list[dict[str, Any]] = []
    for resource_spans in request.resource_spans:
        resource = _attrs_to_dict(resource_spans.resource.attributes)
        for scope_spans in resource_spans.scope_spans:
            for span in scope_spans.spans:
                spans.append(
                    {
                        "trace_id": span.trace_id.hex(),
                        "span_id": span.span_id.hex(),
                        "parent_span_id": span.parent_span_id.hex() or None,
                        "name": span.name,
                        "start_time_unix_nano": int(span.start_time_unix_nano or 0),
                        "end_time_unix_nano": int(span.end_time_unix_nano or 0),
                        "attributes": _attrs_to_dict(span.attributes),
                        "resource": resource,
                        "status": {
                            "code": int(span.status.code),
                            "message": span.status.message or "",
                        },
                        "events": [
                            {
                                "name": event.name,
                                "time_unix_nano": int(event.time_unix_nano or 0),
                                "attributes": _attrs_to_dict(event.attributes),
                            }
                            for event in span.events
                        ],
                    }
                )
    return spans


def _any_value(value: Any) -> Any:
    which = value.WhichOneof("value")
    if which is None:
        return None
    if which == "string_value":
        return value.string_value
    if which == "bool_value":
        return value.bool_value
    if which == "int_value":
        return int(value.int_value)
    if which == "double_value":
        return float(value.double_value)
    if which == "array_value":
        return [_any_value(item) for item in value.array_value.values]
    if which == "kvlist_value":
        return {item.key: _any_value(item.value) for item in value.kvlist_value.values}
    if which == "bytes_value":
        return bytes(value.bytes_value)
    return None


def _attrs_to_dict(attributes: Any) -> dict[str, Any]:
    return {item.key: _any_value(item.value) for item in attributes}


# ---------------------------------------------------------------------------
# OTLP JSON
# ---------------------------------------------------------------------------


def _pick(data: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in data:
            return data[name]
    return None


def _decode_json(body: bytes) -> list[dict[str, Any]]:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OtlpDecodeError(f"invalid OTLP JSON payload: {exc}") from exc
    if not isinstance(payload, dict):
        raise OtlpDecodeError("OTLP JSON payload must be an object")

    resource_spans = _pick(payload, "resourceSpans", "resource_spans") or []
    spans: list[dict[str, Any]] = []
    for resource_block in resource_spans:
        resource = _json_attrs(
            (_pick(resource_block, "resource") or {}).get("attributes") or []
        )
        for scope_block in _pick(resource_block, "scopeSpans", "scope_spans") or []:
            for span in _pick(scope_block, "spans") or []:
                status = _pick(span, "status") or {}
                code = status.get("code", 0)
                if isinstance(code, str):
                    code = 2 if "ERROR" in code.upper() else (1 if "OK" in code.upper() else 0)
                spans.append(
                    {
                        "trace_id": _normalise_id(
                            _pick(span, "traceId", "trace_id"), 32
                        ),
                        "span_id": _normalise_id(
                            _pick(span, "spanId", "span_id"), 16
                        ),
                        "parent_span_id": _normalise_id(
                            _pick(span, "parentSpanId", "parent_span_id"), 16
                        )
                        or None,
                        "name": str(_pick(span, "name") or ""),
                        "start_time_unix_nano": int(
                            _pick(span, "startTimeUnixNano", "start_time_unix_nano") or 0
                        ),
                        "end_time_unix_nano": int(
                            _pick(span, "endTimeUnixNano", "end_time_unix_nano") or 0
                        ),
                        "attributes": _json_attrs(_pick(span, "attributes") or []),
                        "resource": resource,
                        "status": {
                            "code": int(code or 0),
                            "message": str(status.get("message") or ""),
                        },
                        "events": [
                            {
                                "name": str(_pick(event, "name") or ""),
                                "time_unix_nano": int(
                                    _pick(event, "timeUnixNano", "time_unix_nano") or 0
                                ),
                                "attributes": _json_attrs(
                                    _pick(event, "attributes") or []
                                ),
                            }
                            for event in _pick(span, "events") or []
                        ],
                    }
                )
    return spans


def _json_attrs(items: Any) -> dict[str, Any]:
    if isinstance(items, dict):
        return {str(key): _json_any(value) for key, value in items.items()}
    result: dict[str, Any] = {}
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        if key is None:
            continue
        result[str(key)] = _json_any(item.get("value"))
    return result


def _json_any(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    if "stringValue" in value:
        return value["stringValue"]
    if "string_value" in value:
        return value["string_value"]
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "bool_value" in value:
        return bool(value["bool_value"])
    if "intValue" in value:
        return int(value["intValue"])
    if "int_value" in value:
        return int(value["int_value"])
    if "doubleValue" in value:
        return float(value["doubleValue"])
    if "double_value" in value:
        return float(value["double_value"])
    if "bytesValue" in value or "bytes_value" in value:
        raw = value.get("bytesValue", value.get("bytes_value"))
        try:
            return base64.b64decode(raw)
        except (binascii.Error, ValueError):
            return raw
    array = value.get("arrayValue", value.get("array_value"))
    if isinstance(array, dict):
        return [_json_any(item) for item in array.get("values") or []]
    kvlist = value.get("kvlistValue", value.get("kvlist_value"))
    if isinstance(kvlist, dict):
        return {
            str(item.get("key")): _json_any(item.get("value"))
            for item in kvlist.get("values") or []
            if isinstance(item, dict) and item.get("key") is not None
        }
    return value


def _normalise_id(raw: Any, expected_hex_len: int) -> str:
    if not isinstance(raw, str):
        return ""
    value = raw.strip()
    if not value:
        return ""
    if len(value) == expected_hex_len:
        try:
            int(value, 16)
            return value.lower()
        except ValueError:
            pass
    try:
        return base64.b64decode(value).hex()
    except (binascii.Error, ValueError):
        return value.lower()
