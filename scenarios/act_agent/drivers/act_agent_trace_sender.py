"""Emit one standard OTLP/HTTP trace derived from the current task's metadata.

This is a deterministic stand-in for an OTel-instrumented agent: it builds a
real ``ExportTraceServiceRequest`` protobuf and POSTs it to the receiver using
the standard OTLP/HTTP wire format.  It is used by the example target config as
``agent_command`` so the full pipeline (trace export -> receive -> persist ->
evaluate) runs offline.

The emitted tool name, tool arguments and final answer are driven by
``XIE_EVAL_TASK_METADATA`` (``expected_tools`` / ``expected_arguments`` /
``expected_activity`` / ``confirmation``), so switching the suite's task file
does not require editing this sender.

Environment supplied by OtelAgentHarness:
    XIE_EVAL_TRIAL_ID, XIE_EVAL_TASK_INPUT, XIE_EVAL_TASK_METADATA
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


_TOOL_ACTIONS = {
    "create_big_activity_with_products": "已成功创建大活动及商品活动，确认创建成功。",
    "create_big_activity": "已成功创建大活动，确认创建成功。",
    "create_product_activity": "已成功创建商品活动，确认商品活动创建成功。",
    "update_big_activity": "已成功更新大活动，确认修改成功。",
    "update_product_activity": "已成功更新商品活动，确认修改成功。",
    "delete_big_activity": "已成功删除大活动，确认删除大活动。",
    "delete_product_activity": "已成功删除商品活动，确认删除商品活动。",
    "list_big_activities": "查询大活动成功。",
    "list_product_activities": "查询商品活动成功。",
    "get_big_activity": "查询大活动成功。",
    "get_product_activity": "查询商品活动成功。",
}

_FIELD_LABELS = {
    "name": "活动名称",
    "actType": "活动类型",
    "startTime": "开始时间",
    "endTime": "结束时间",
    "audienceScope": "活动人群",
    "budget": "预算",
    "poiId": "POI",
    "skuId": "SKU",
    "upc": "UPC",
    "productDiscountJson": "商品优惠",
    "collectionDiscountJson": "集合优惠",
    "operator": "操作人",
    "price": "折扣价格",
    "actId": "大活动 ID",
    "id": "ID",
}


def _render_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "是" if value else "否"
    return _json(value)


def _render_fields(values: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for key, value in values.items():
        label = _FIELD_LABELS.get(key, key)
        if key in ("productActivitiesJson", "products") and isinstance(value, list):
            lines.append("商品活动：")
            for index, product in enumerate(value, start=1):
                if not isinstance(product, dict):
                    lines.append(f"- 商品{index} {_render_value(product)}")
                    continue
                fields = "，".join(
                    f"{_FIELD_LABELS.get(k, k)} {_render_value(v)}"
                    for k, v in product.items()
                )
                lines.append(f"- 商品{index}：{fields}")
        elif key == "budget" and not isinstance(value, (dict, list)):
            lines.append(f"{label} {value} 元")
        else:
            lines.append(f"{label} {_render_value(value)}")
    return lines


def _resolve_tool(metadata: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    expected_arguments = metadata.get("expected_arguments") or {}
    expected_tools = metadata.get("expected_tools") or []
    tool_name = (
        str(expected_tools[0])
        if expected_tools
        else next(iter(expected_arguments), "create_big_activity_with_products")
    )
    raw_args = expected_arguments.get(tool_name) or {}
    if not isinstance(raw_args, dict):
        raw_args = {}
    return tool_name, dict(raw_args)


def _build_final_answer(
    tool_name: str,
    raw_args: dict[str, Any],
    metadata: dict[str, Any],
    run_id: str,
) -> str:
    lines = [
        _TOOL_ACTIONS.get(tool_name, f"已调用工具 {tool_name} 完成任务。")
    ]
    confirmation = metadata.get("confirmation")
    if confirmation:
        lines.append(str(confirmation).replace("{{run_id}}", run_id))
    render_args = raw_args or (metadata.get("expected_activity") or {})
    if render_args:
        lines.extend(_render_fields(render_args))
    return "\n".join(lines)


def _serialise_tool_args(raw_args: dict[str, Any]) -> dict[str, Any]:
    """Match the act-mcp contract: nested payloads are JSON strings."""
    tool_args = dict(raw_args)
    if isinstance(tool_args.get("productActivitiesJson"), list):
        serialised_products = []
        for product in tool_args["productActivitiesJson"]:
            item = dict(product)
            if isinstance(item.get("productDiscountJson"), dict):
                item["productDiscountJson"] = _json(item["productDiscountJson"])
            serialised_products.append(item)
        tool_args["productActivitiesJson"] = _json(serialised_products)
    if isinstance(tool_args.get("productDiscountJson"), dict):
        tool_args["productDiscountJson"] = _json(tool_args["productDiscountJson"])
    if isinstance(tool_args.get("collectionDiscountJson"), dict):
        tool_args["collectionDiscountJson"] = _json(
            tool_args["collectionDiscountJson"]
        )
    if "collectionDiscountJson" not in tool_args and tool_args:
        tool_args["collectionDiscountJson"] = "{}"
    if "operator" not in tool_args and tool_args:
        tool_args["operator"] = "mcp-agent"
    return tool_args


def _build_tool_output(
    tool_name: str,
    raw_args: dict[str, Any],
    metadata: dict[str, Any],
) -> dict[str, Any]:
    activity = metadata.get("expected_activity") or {}
    products = list(
        activity.get("products") or raw_args.get("productActivitiesJson") or []
    )
    if tool_name == "create_big_activity_with_products" or products:
        return {
            "bigActivity": {
                "id": 16,
                "name": activity.get("name") or raw_args.get("name", ""),
                "actType": activity.get("actType") or raw_args.get("actType"),
                "startTime": activity.get("startTime") or raw_args.get("startTime"),
                "endTime": activity.get("endTime") or raw_args.get("endTime"),
                "audienceScope": activity.get("audienceScope")
                or raw_args.get("audienceScope"),
                "budget": activity.get("budget") or raw_args.get("budget"),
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
    return {
        "success": True,
        "tool": tool_name,
        "arguments": raw_args,
    }


def main() -> int:
    trial_id = os.environ.get("XIE_EVAL_TRIAL_ID", "act-create-001#trial-1")
    run_id = os.environ.get("XIE_EVAL_RUN_ID", "")
    task_input = os.environ.get("XIE_EVAL_TASK_INPUT", "")
    metadata = json.loads(os.environ.get("XIE_EVAL_TASK_METADATA") or "{}")
    endpoint = os.environ.get(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:4318/v1/traces"
    )

    tool_name, raw_args = _resolve_tool(metadata)
    tool_args = _serialise_tool_args(raw_args)
    final_answer = _build_final_answer(tool_name, raw_args, metadata, run_id)
    tool_output = _build_tool_output(tool_name, raw_args, metadata)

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
                _kv("xie_eval.trial_id", trial_id),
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
            "xie_eval.trial_id": trial_id,
            "langsmith.metadata.session_id": f"session-{trial_id}",
            "langsmith.metadata.thread_id": f"thread-{trial_id}",
            "gen_ai.prompt": _json({"messages": [{"role": "user", "content": task_input}]}),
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
            "xie_eval.trial_id": trial_id,
            "gen_ai.prompt": _json({"message": task_input}),
            "gen_ai.completion": _json({"skill": f"act-mcp-{tool_name}"}),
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
            "xie_eval.trial_id": trial_id,
            "gen_ai.prompt": _json(
                {"messages": [{"role": "user", "content": task_input}]}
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
    tool.name = tool_name
    tool.start_time_unix_nano = now + 2_650_000_000
    tool.end_time_unix_nano = now + 4_150_000_000
    tool.status.CopyFrom(Status(code=Status.STATUS_CODE_OK))
    _attributes(
        tool,
        {
            "openinference.span.kind": "TOOL",
            "langsmith.span.kind": "tool",
            "gen_ai.tool.name": tool_name,
            "xie_eval.trial_id": trial_id,
            "gen_ai.prompt": _json(tool_args),
            "gen_ai.completion": _json(tool_output),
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
                "xie_eval.trial_id": trial_id,
                "span_count": 4,
                "endpoint": endpoint,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
