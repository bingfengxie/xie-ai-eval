"""A small, dependency-free OTLP/HTTP traces receiver.

Standard OTLP/HTTP exporters POST protobuf (or JSON) to ``/v1/traces``.  This
receiver accepts that wire format, persists spans through the evaluation
store, and exposes a read-only query API so traces can be inspected and later
consumed by an evaluation target.

Auth, port and accepted paths are all configurable; when no token is configured
the receiver is intentionally open (convenient for localhost demos).
"""

from __future__ import annotations

import gzip
import hmac
import json
import logging
import socketserver
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..logging_setup import reset_trace_id, set_trace_id
from .decoder import OtlpDecodeError, decode_otlp, encode_otlp_response

logger = logging.getLogger(__name__)

DEFAULT_PATHS = ("/v1/traces", "/otel/v1/traces")


class _OtlpHTTPServer(ThreadingHTTPServer):
    # OTLP exporters keep HTTP/1.1 connections alive.  With
    # ``block_on_close=True`` a handler blocked reading the next request would
    # make ``server_close()``/evaluation shutdown hang forever.  Handler
    # threads are daemons and in-flight requests are drained explicitly.
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def server_bind(self) -> None:
        # HTTPServer.server_bind() calls socket.getfqdn(0.0.0.0), which can
        # block for many seconds when DNS/reverse lookup is unavailable.
        # Keep the literal bind host instead.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


class OtlpReceiver:
    """Threaded OTLP/HTTP server bound to a trace store."""

    def __init__(
        self,
        store: Any,
        *,
        host: str = "127.0.0.1",
        port: int = 4318,
        paths: list[str] | tuple[str, ...] | None = None,
        auth_token: str | None = None,
        auth_header: str = "authorization",
        auth_scheme: str = "Bearer",
        max_body_bytes: int = 32 * 1024 * 1024,
        verbose: bool = False,
    ) -> None:
        self.store = store
        self.host = host
        self._requested_port = int(port)
        self.paths = tuple(_normalise_path(path) for path in (paths or DEFAULT_PATHS))
        self.auth_token = auth_token or ""
        self.auth_header = auth_header.strip().lower()
        self.auth_scheme = auth_scheme.strip()
        self.max_body_bytes = max_body_bytes
        self.verbose = verbose
        self._server: _OtlpHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._request_condition = threading.Condition()
        self._active_requests = 0
        self._stopping = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def port(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])
        return self._requested_port

    @property
    def base_url(self) -> str:
        host = "127.0.0.1" if self.host in {"0.0.0.0", "::"} else self.host
        return f"http://{host}:{self.port}"

    def start(self) -> OtlpReceiver:
        if self._server is not None:
            return self
        with self._request_condition:
            self._stopping = False
        server = _OtlpHTTPServer((self.host, self._requested_port), _OtlpHandler)
        server.receiver = self  # type: ignore[attr-defined]
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="xie-eval-otlp-receiver",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "OTLP/HTTP receiver listening on %s (%s)",
            self.base_url,
            ", ".join(self.paths),
        )
        return self

    def serve_forever(self) -> None:
        if self._server is None:
            server = _OtlpHTTPServer((self.host, self._requested_port), _OtlpHandler)
            server.receiver = self  # type: ignore[attr-defined]
            self._server = server
        try:
            self._server.serve_forever()
        finally:
            self._server.server_close()

    def stop(self) -> None:
        server = self._server
        if server is None:
            return
        with self._request_condition:
            self._stopping = True
        server.shutdown()
        server.server_close()
        # Wait for in-flight requests so callers may safely close the store
        # afterwards.  Idle keep-alive connections are not counted and their
        # handler threads are daemons.
        deadline = time.monotonic() + 5.0
        with self._request_condition:
            while self._active_requests:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning(
                        "OTLP receiver stopped with %d request(s) still in flight",
                        self._active_requests,
                    )
                    break
                self._request_condition.wait(remaining)
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None

    def _begin_request(self) -> bool:
        with self._request_condition:
            if self._stopping:
                return False
            self._active_requests += 1
            return True

    def _end_request(self) -> None:
        with self._request_condition:
            self._active_requests = max(0, self._active_requests - 1)
            self._request_condition.notify_all()

    # ------------------------------------------------------------------
    # Request handling
    # ------------------------------------------------------------------

    def handle_post(self, handler: BaseHTTPRequestHandler) -> None:
        path = _normalise_path(urlsplit(handler.path).path)
        logger.info(
            "otlp request received path=%s remote=%s content_type=%s "
            "content_encoding=%s content_length=%s",
            path,
            handler.address_string(),
            handler.headers.get("Content-Type"),
            handler.headers.get("Content-Encoding"),
            handler.headers.get("Content-Length"),
        )
        if path not in self.paths:
            logger.warning("otlp request rejected: unknown path %s", path)
            _send_json(
                handler,
                HTTPStatus.NOT_FOUND,
                {"error": f"unknown OTLP path {path!r}; accepted: {list(self.paths)}"},
            )
            return
        if not self._authorized(handler):
            logger.warning(
                "otlp request rejected: unauthorized path=%s remote=%s",
                path,
                handler.address_string(),
            )
            _send_json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return

        raw_length = handler.headers.get("Content-Length")
        if raw_length is None:
            _send_json(handler, HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length required"})
            return
        try:
            length = int(raw_length)
        except ValueError:
            _send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
            return
        if length < 0 or length > self.max_body_bytes:
            _send_json(handler, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"})
            return

        body = handler.rfile.read(length) if length else b""
        encoding = (handler.headers.get("Content-Encoding") or "").strip().lower()
        try:
            if encoding in {"gzip", "x-gzip"}:
                body = gzip.decompress(body)
            elif encoding not in {"", "identity"}:
                _send_json(
                    handler,
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    {"error": f"unsupported Content-Encoding {encoding!r}"},
                )
                return
        except OSError as exc:
            _send_json(handler, HTTPStatus.BAD_REQUEST, {"error": f"invalid gzip body: {exc}"})
            return

        content_type = handler.headers.get("Content-Type")
        try:
            spans = decode_otlp(body, content_type)
        except OtlpDecodeError as exc:
            logger.warning("otlp decode failed path=%s error=%s", path, exc)
            _send_json(handler, HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        trace_ids = {
            str(span.get("trace_id"))
            for span in spans
            if span.get("trace_id")
        }
        # A batch usually carries exactly one trace; bind it so every log line
        # for the persist path shows the trace id.
        trace_token = set_trace_id(
            next(iter(trace_ids)) if len(trace_ids) == 1 else None
        )
        try:
            logger.info(
                "otlp batch decoded path=%s spans=%d traces=%d",
                path,
                len(spans),
                len(trace_ids),
            )

            counts = self.store.save_otel_spans(spans)
            logger.info(
                "otlp batch persisted path=%s spans=%d traces=%d trace_ids=%s",
                path,
                len(spans),
                len(counts),
                ", ".join(counts) or "-",
            )
        finally:
            reset_trace_id(trace_token)
        media_type = (content_type or "").split(";", 1)[0].strip().lower()
        is_json = media_type in {"application/json", "text/json"}
        response = encode_otlp_response(json_response=is_json)
        _send_bytes(
            handler,
            HTTPStatus.OK,
            response,
            "application/json" if is_json else "application/x-protobuf",
        )
        if self.verbose or spans:
            logger.debug(
                "otlp response sent spans=%d traces=%d",
                len(spans),
                len(counts),
            )

    def handle_get(self, handler: BaseHTTPRequestHandler) -> None:
        parsed = urlsplit(handler.path)
        path = _normalise_path(parsed.path)
        if path in {"/health", "/healthz", "/"}:
            _send_json(
                handler,
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "service": "xie-eval-otlp",
                    "paths": list(self.paths),
                    "traces": self._safe_count(),
                },
            )
            return
        if not self._authorized(handler):
            _send_json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return

        query = parse_qs(parsed.query)
        if path == "/api/traces":
            limit = _int_param(query, "limit", 50)
            service = (query.get("service") or [None])[0]
            traces = self.store.list_otel_traces(limit=limit, service_name=service)
            _send_json(handler, HTTPStatus.OK, {"traces": traces, "count": len(traces)})
            return
        if path.startswith("/api/traces/"):
            trace_id = path.rsplit("/", 1)[-1]
            trace = self.store.get_otel_trace(trace_id)
            if trace is None:
                _send_json(handler, HTTPStatus.NOT_FOUND, {"error": f"trace not found: {trace_id}"})
                return
            _send_json(handler, HTTPStatus.OK, trace)
            return
        _send_json(handler, HTTPStatus.NOT_FOUND, {"error": f"unknown path {path!r}"})

    def _authorized(self, handler: BaseHTTPRequestHandler) -> bool:
        if not self.auth_token:
            return True
        candidates: list[str] = []
        raw = handler.headers.get(self.auth_header)
        if raw:
            value = raw.strip()
            if self.auth_scheme and value.lower().startswith(self.auth_scheme.lower() + " "):
                value = value[len(self.auth_scheme) + 1 :].strip()
            candidates.append(value)
        # LangSmith's OTLP exporter (and many OTel SDKs) use x-api-key.
        api_key = handler.headers.get("x-api-key")
        if api_key:
            candidates.append(api_key.strip())
        return any(hmac.compare_digest(value, self.auth_token) for value in candidates)

    def _safe_count(self) -> int:
        try:
            return int(self.store.count_otel_traces())
        except Exception:  # noqa: BLE001 - health must never fail
            return -1


class _OtlpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "xie-eval-otlp/0.1"
    # Bound idle keep-alive reads so handler threads eventually exit even if
    # an exporter leaves a pooled connection open.
    timeout = 30

    @property
    def _receiver(self) -> OtlpReceiver:
        return self.server.receiver  # type: ignore[attr-defined]

    def do_POST(self) -> None:
        receiver = self._receiver
        if not receiver._begin_request():
            _send_json(self, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "shutting down"})
            return
        try:
            receiver.handle_post(self)
        finally:
            receiver._end_request()

    def do_GET(self) -> None:
        receiver = self._receiver
        if not receiver._begin_request():
            _send_json(self, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "shutting down"})
            return
        try:
            receiver.handle_get(self)
        finally:
            receiver._end_request()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        if self._receiver.verbose:
            logger.info("%s - %s", self.address_string(), format % args)

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, x-api-key")


def _normalise_path(path: str) -> str:
    normalised = "/" + (path or "").strip("/")
    return normalised if normalised != "" else "/"


def _send_json(
    handler: BaseHTTPRequestHandler,
    status: HTTPStatus,
    payload: Any,
) -> None:
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    _send_bytes(handler, status, body, "application/json")


def _send_bytes(
    handler: BaseHTTPRequestHandler,
    status: HTTPStatus,
    body: bytes,
    content_type: str,
) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler._cors_headers() if isinstance(handler, _OtlpHandler) else None
    handler.end_headers()
    if body:
        handler.wfile.write(body)


def _int_param(query: dict[str, list[str]], name: str, default: int) -> int:
    raw = (query.get(name) or [None])[0]
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(1, min(value, 10_000))
