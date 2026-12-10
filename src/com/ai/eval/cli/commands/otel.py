"""``otlp-server`` / ``traces`` / ``show-trace`` commands."""

from __future__ import annotations

import argparse
import json

from ...domain import TargetTrace
from ...otlp import OtlpReceiver
from ..console import format_time
from ..context import store_from_args


def cmd_otlp_server(args: argparse.Namespace) -> int:
    store = store_from_args(args)
    receiver = OtlpReceiver(
        store,
        host=args.host,
        port=args.port,
        paths=args.paths,
        auth_token=args.auth_token,
        auth_header=args.auth_header,
        auth_scheme=args.auth_scheme,
        verbose=not args.quiet,
    )
    print(f"OTLP/HTTP receiver listening on {receiver.base_url}")
    print(f"  paths:       {', '.join(receiver.paths)}")
    print(f"  database:    {getattr(store, 'label', 'postgres')}")
    print(f"  auth:        {'enabled (' + args.auth_header + ')' if args.auth_token else 'disabled'}")
    print("  query:       GET /api/traces, GET /api/traces/{trace_id}, GET /healthz")
    try:
        receiver.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping receiver")
    finally:
        store.close()
    return 0


def cmd_traces(args: argparse.Namespace) -> int:
    store = store_from_args(args)
    try:
        traces = store.list_otel_traces(limit=args.limit, service_name=args.service)
    finally:
        store.close()

    if args.json:
        print(json.dumps(traces, ensure_ascii=False, indent=2))
        return 0
    if not traces:
        print("no OTLP traces stored")
        return 0
    print(
        f"{'TRACE ID':34} {'SERVICE':18} {'SPANS':>5} {'DURATION':>10} "
        f"{'STATUS':8} {'RECEIVED':19} CLAIMED BY"
    )
    for trace in traces:
        print(
            f"{trace['trace_id']:34} {trace['service_name'] or '-'!s:18} "
            f"{trace['span_count']:>5} {trace['duration_ms']:>9.1f}ms "
            f"{trace['status']:8} {format_time(trace['received_at']):19} "
            f"{trace['claimed_sample_id'] or '-'}"
        )
    return 0


def cmd_show_trace(args: argparse.Namespace) -> int:
    store = store_from_args(args)
    try:
        trace = store.get_otel_trace(args.trace_id)
    finally:
        store.close()
    if trace is None:
        from ...errors import EvalError

        raise EvalError(f"OTLP trace not found: {args.trace_id}")

    converted = TargetTrace.from_otel_spans(
        trace["trace_id"], trace.get("spans") or []
    )
    if args.json:
        payload = {
            **trace,
            "converted": converted.model_dump(mode="json"),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0

    print(f"Trace:     {trace['trace_id']}")
    print(f"Service:   {trace['service_name'] or '-'}")
    print(f"Status:    {trace['status']}")
    print(f"Spans:     {trace['span_count']}")
    print(f"Duration:  {trace['duration_ms']:.1f} ms")
    print(f"Received:  {format_time(trace['received_at'])}")
    print(f"Final:     {converted.final_answer or '-'}")
    print()
    print(f"{'SPAN ID':18} {'KIND':10} {'NAME':32} {'DURATION':>10} {'TOKENS':>8} ERROR")
    for step in converted.steps:
        print(
            f"{step.step_id[:18]:18} {step.kind:10} {step.name[:32]:32} "
            f"{step.duration_ms:>9.1f}ms {step.total_tokens:>8} {step.error or ''}"
        )
    return 0
