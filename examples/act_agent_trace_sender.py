"""Emit one standard OTLP/HTTP trace for the act-agent activity-creation case.

This is a deterministic stand-in for an OTel-instrumented agent: it builds a
real ``ExportTraceServiceRequest`` protobuf and POSTs it to the receiver using
the standard OTLP/HTTP wire format.  It is used by the example target config as
``agent_command`` so the full pipeline (trace export -> receive -> persist ->
evaluate) runs offline.

Environment supplied by OtelAgentHarness:
    XIE_EVAL_SAMPLE_ID, XIE_EVAL_SAMPLE_INPUT, XIE_EVAL_SAMPLE_METADATA
    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT (default http://127.0.0.1:4318/v1/traces)
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import httpx
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.resource.v1.resource_pb2 import Resource
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status


def _any_value(value: Any) -> AnyValue:
    if isinstance(value, bool):
        return AnyValue(bool_value=value)
    if isinstance(value, int):
        return AnyValue(int_value=value)
    if isinstance(value, float):
        return AnyValue(double_value=value)
    if isinstance(value, (list, tuple)):
        return AnyValue(array_value={"values": [_any_value(item) for item in value]})
    if isinstance(value, dict):
        return AnyValue(
            kvlist_value={
                "values": [_kv(str(key), item) for key, item in value.items()]
            }
        )
    return AnyValue(string_value=str(value))


def _kv(key: str, value: Any) -> KeyValue:
    return KeyValue(key=key, value=_any_value(value))


def _attributes(span: Span, attributes: dict[str, Any]) -> None:
    for key, value in attributes.items():
        span.attributes.add().CopyFrom(_kv(key, value))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def main() -> int:
    sample_id = os.environ.get("XIE_EVAL_SAMPLE_ID", "act-create-001")
    metadata = json.loads(os.environ.get("XIE_EVAL_SAMPLE_METADATA") or "{}")
    endpoint = os.environ.get(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:4318/v1/traces"
    )

    expected_args = (
        (metadata.get("expected_arguments") or {}).get(
            "create_big_activity_with_products"
        )
        or {}
    )
    activity = metadata.get("expected_activity") or {}
    products = list(activity.get("products") or expected_args.get("productActivitiesJson") or [])

    # Match the act-mcp contract: nested payloads are JSON strings.
    tool_args = dict(expected_args)
    if isinstance(tool_args.get("productActivitiesJson"), list):
        serialised_products = []
        for product in tool_args["productActivitiesJson"]:
            item = dict(product)
            if isinstance(item.get("productDiscountJson"), dict):
                item["productDiscountJson"] = _json(item["productDiscountJson"])
            serialised_products.append(item)
        tool_args["productActivitiesJson"] = _json(serialised_products)
    tool_args.setdefault("collectionDiscountJson", "{}")
    tool_args.setdefault("operator", "mcp-agent")

    product_rows = "\n".join(
        "| {} | {} | {} | `{}` |".format(
            product.get("poiId", ""),
            product.get("skuId", ""),
            product.get("upc", ""),
            _json(product.get("productDiscountJson") or {"price": 0.7}),
        )
        for product in products
    )
    final_answer = f"""**大活动**

| 字段 | 值 |
| --- | --- |
| ID | 16 |
| 名称 | 中秋节16 |
| 活动类型 | 2（折扣） |
| 时间 | 2027-01-01 12:00:00 ~ 2027-02-15 23:59:00 |
| 人群 | ALL（所有用户） |
| 预算 | 1000 元 |
| 商品活动数 | {len(products)} |
| 操作人 | mcp-agent |

**商品活动**

| ID | POI | SKU | UPC | 商品优惠 |
| --- | --- | --- | --- | --- |
{product_rows}

说明：大活动与全部商品活动在同一事务内创建完成；商品活动自动继承类型并挂到 actId=16 下。"""

    trace_id = uuid.uuid4().hex
    root_id = uuid.uuid4().hex[:16]
    route_id = uuid.uuid4().hex[:16]
    llm_id = uuid.uuid4().hex[:16]
    tool_id = uuid.uuid4().hex[:16]
    now = time.time_ns()

    request = ExportTraceServiceRequest()
    resource_spans = request.resource_spans.add()
    resource_spans.resource.CopyFrom(
        Resource(
            attributes=[
                _kv("service.name", "act-agent"),
                _kv("service.version", "eval-demo"),
                _kv("deployment.environment", "local"),
                _kv("xie_eval.sample_id", sample_id),
            ]
        )
    )
    scope_spans = resource_spans.scope_spans.add()
    scope_spans.scope.name = "xie-eval.act-agent.demo"
    scope_spans.scope.version = "0.1.0"

    root = scope_spans.spans.add()
    root.trace_id = bytes.fromhex(trace_id)
    root.span_id = bytes.fromhex(root_id)
    root.name = "act-agent"
    root.start_time_unix_nano = now
    root.end_time_unix_nano = now + 4_200_000_000
    root.status.CopyFrom(Status(code=Status.STATUS_CODE_OK))
    _attributes(
        root,
        {
            "openinference.span.kind": "AGENT",
            "langsmith.span.kind": "chain",
            "langsmith.trace.name": "act-agent",
            "xie_eval.sample_id": sample_id,
            "langsmith.metadata.session_id": f"session-{sample_id}",
            "langsmith.metadata.thread_id": f"thread-{sample_id}",
            "gen_ai.prompt": _json({"messages": [{"role": "user", "content": os.environ.get("XIE_EVAL_SAMPLE_INPUT", "")}]}),
            "gen_ai.completion": _json(
                {"messages": [{"type": "ai", "content": final_answer}]}
            ),
        },
    )

    route = scope_spans.spans.add()
    route.trace_id = bytes.fromhex(trace_id)
    route.span_id = bytes.fromhex(route_id)
    route.parent_span_id = bytes.fromhex(root_id)
    route.name = "route_skill"
    route.start_time_unix_nano = now + 50_000_000
    route.end_time_unix_nano = now + 700_000_000
    _attributes(
        route,
        {
            "openinference.span.kind": "CHAIN",
            "langsmith.span.kind": "chain",
            "xie_eval.sample_id": sample_id,
            "gen_ai.prompt": _json({"message": "新建活动 中秋节16"}),
            "gen_ai.completion": _json({"skill": "act-mcp-combined-create"}),
        },
    )

    llm = scope_spans.spans.add()
    llm.trace_id = bytes.fromhex(trace_id)
    llm.span_id = bytes.fromhex(llm_id)
    llm.parent_span_id = bytes.fromhex(root_id)
    llm.name = "deepseek-flash"
    llm.start_time_unix_nano = now + 750_000_000
    llm.end_time_unix_nano = now + 2_600_000_000
    _attributes(
        llm,
        {
            "openinference.span.kind": "LLM",
            "langsmith.span.kind": "llm",
            "gen_ai.request.model": "deepseek-flash",
            "gen_ai.operation.name": "chat",
            "xie_eval.sample_id": sample_id,
            "gen_ai.prompt": _json(
                {"messages": [{"role": "user", "content": os.environ.get("XIE_EVAL_SAMPLE_INPUT", "")}]}
            ),
            "gen_ai.completion": _json(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": final_answer,
                            }
                        }
                    ]
                }
            ),
            "gen_ai.usage.input_tokens": 1860,
            "gen_ai.usage.output_tokens": 420,
        },
    )

    tool = scope_spans.spans.add()
    tool.trace_id = bytes.fromhex(trace_id)
    tool.span_id = bytes.fromhex(tool_id)
    tool.parent_span_id = bytes.fromhex(root_id)
    tool.name = "create_big_activity_with_products"
    tool.start_time_unix_nano = now + 2_650_000_000
    tool.end_time_unix_nano = now + 4_150_000_000
    tool.status.CopyFrom(Status(code=Status.STATUS_CODE_OK))
    _attributes(
        tool,
        {
            "openinference.span.kind": "TOOL",
            "langsmith.span.kind": "tool",
            "gen_ai.tool.name": "create_big_activity_with_products",
            "xie_eval.sample_id": sample_id,
            "gen_ai.prompt": _json(tool_args),
            "gen_ai.completion": _json(
                {
                    "bigActivity": {
                        "id": 16,
                        "name": "中秋节16",
                        "actType": 2,
                        "startTime": "2027-01-01 12:00:00",
                        "endTime": "2027-02-15 23:59:00",
                        "audienceScope": "ALL",
                        "budget": 1000,
                        "productCount": len(products),
                    },
                    "productActivities": [
                        {
                            "id": 16 + index,
                            "poiId": product.get("poiId"),
                            "skuId": product.get("skuId"),
                            "upc": product.get("upc"),
                            "productDiscountJson": product.get("productDiscountJson"),
                        }
                        for index, product in enumerate(products)
                    ],
                }
            ),
        },
    )

    headers = {"Content-Type": "application/x-protobuf"}
    token = os.environ.get("XIE_EVAL_OTLP_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=15) as client:
        response = client.post(endpoint, content=request.SerializeToString(), headers=headers)
        response.raise_for_status()

    print(
        json.dumps(
            {
                "trace_id": trace_id,
                "xie_eval.sample_id": sample_id,
                "span_count": 4,
                "endpoint": endpoint,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
