# xie-ai-eval

一个**跨框架 AI Agent 自动化评测平台**。围绕 OpenCompass 的模块化解耦思路，把评测拆成五层：配置管理、任务调度、接入层、评测器引擎、结果与报告。

- **两种接入模式覆盖 7 种主流框架**：OpenTelemetry（LangChain / LangGraph / DeerFlow 2 / Pi / DeepSeek Harness）和 HTTP API（Coze / Dify / 任意 Agent-as-a-Service）。新建 Agent 接入评测**仅需写 YAML 配置，零 Python 代码**。
- **OpenInference 对齐的完整 Trace**：10 种 span kind（LLM / TOOL / AGENT / RETRIEVER / EMBEDDING / RERANKER / CHAIN / GUARDRAIL / EVALUATOR / PROMPT），每个 span 自动记录耗时、Token、成本、错误。
- **三类评测器**：规则指标（Exact / Contains / Regex / JSON Schema / Tool Call / Retrieval Hit / Numeric）、嵌入相似度（可选）、LLM Judge 多维打分（HTTP-only）。
- **A/B 对比**：基线 vs 候选，自动列出进步、退化、新增、移除样本，并生成 HTML 对比看板。
- **坏 case 闭环**：一键导出可回归 JSONL，报告含失败样本与完整 Trace。
- **成本与稳定性**：分片并发、优先级队列、重试退避、单样本超时、Token / 成本 / 墙钟预算熔断、阈值告警。
- **离线可测**：98 个测试全部离线运行，无需 API Key、无需网络。

> 详细设计见 [docs/技术方案设计文档.md](docs/技术方案设计文档.md)。

---

## 快速开始

要求：Python >= 3.10、[uv](https://docs.astral.sh/uv/)。

```bash
# 1. 安装依赖（含测试）
uv sync --extra dev

# 2. 运行测试（98 passed，全离线）
uv run pytest

# 3. 跑通一个 HTTP Agent Mock 评测（需先写好 YAML 配置）
uv run xie-eval run -c examples/configs/http_mock.yaml
```

---

## 接入 7 种 Agent 框架

### OpenTelemetry 模式（LangChain / LangGraph / DeerFlow 2 / Pi / DeepSeek Harness）

两种接入方式：

**1. 进程内 SpanBuffer**（默认，适合嵌入同一 Python 进程）

```yaml
target:
  type: otel
  otel:
    service_name: langgraph-weather-agent
```

Agent 端只需一行：

```python
from opentelemetry.instrumentation.langchain import LangChainInstrumentor
LangChainInstrumentor().instrument()
# 正常运行 Agent — span 进入平台 SpanBuffer
```

**2. 标准 OTLP/HTTP collector**（适合独立进程；act-agent 走这条路径）

```yaml
target:
  type: otel
  otel:
    mode: collector
    service_name: act-agent
    db_path: .xie-eval/eval.db
    receiver:
      host: 127.0.0.1
      port: 4318
      paths: [/v1/traces, /otel/v1/traces]
      auth_token: ${OTLP_TOKEN}        # 可选
      auto_start: true
    correlation:
      mode: attribute                  # attribute | claim
      wait_for_status: ok
    agent_command: python examples/act_agent_live_driver.py
```

Agent 侧使用标准 OTLP/HTTP exporter 上报即可（默认 `http://127.0.0.1:4318/v1/traces`）：

```python
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
# OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:4318/v1/traces
```

接收器也支持 protobuf / JSON / gzip，并接受 `Authorization: Bearer` 或 `x-api-key`。

act-agent 接入：

```bash
export ACT_AGENT_OTEL_ENABLED=true
export ACT_AGENT_OTEL_ENDPOINT=http://127.0.0.1:4318/v1/traces
export ACT_AGENT_OTEL_HEADERS='authorization=Bearer <token>'   # 可选
```

act-agent 一次会话会拆出多条 trace（HTTP、登录、prepare_context、messages、resume）。
示例配置使用 `wait_for_status: ok` 并优先选择 resume trace；`examples/act_agent_live_driver.py`
会输出 `session_id` / `thread_id`，平台用它们与 `langsmith.metadata.session_id` 关联。

### HTTP API 模式（Coze / Dify / 任意 Agent Service）

```yaml
name: coze-researcher-bot
dataset: { path: datasets/research.jsonl }
target:
  type: http
  http:
    endpoint: https://api.coze.cn/v3/chat
    method: POST
    headers:
      Authorization: Bearer ${COZE_API_KEY}
    request_template: |
      {
        "bot_id": "xxxxxxx",
        "user": "eval-${sample_id}",
        "stream": false,
        "auto_save_history": true,
        "additional_messages": [{"role": "user", "content": "${input}"}]
      }
    response_path: "$.data.messages[0].content"       # JSONPath 提取答案
    usage_path: "$.data.usage"                        # 可选：Token/成本
    trace_path: "$.intermediate_steps"                # 可选：中间步骤
    trace_mapping:                                     # 可选：中间步骤字段映射
      step_type_path: "$.action.type"
      name_path: "$.action.name"
      input_path: "$.action.input"
      output_path: "$.observation"
```

Dify 示例：

```yaml
name: dify-chatflow-v3
target:
  type: http
  http:
    endpoint: https://api.dify.ai/v1/chat-messages
    headers: { Authorization: Bearer ${DIFY_API_KEY} }
    request_template: |
      {"query": "${input}", "user": "${sample_id}", "response_mode": "blocking"}
    response_path: "$.answer"
    trace_path: "$.workflow_data"
    trace_mapping:
      step_type_path: "$.node_type"
      name_path: "$.node_title"
```

---

## CLI

```bash
# 运行一个或多个任务
uv run xie-eval run -c task.yaml

# 覆盖产物目录 / 机器可读输出 / 告警即失败（CI 门禁，退出码 3）
uv run xie-eval run -c task.yaml --output-dir artifacts --json --fail-on-alert

# 基线 vs 候选
uv run xie-eval compare <baseline_run_id> <candidate_run_id>

# 重新生成报告
uv run xie-eval report <run_id> --formats md,html,csv

# 导出坏 case（默认只导失败样本）
uv run xie-eval badcases <run_id> -o regression.jsonl

# 查询
uv run xie-eval list-runs
uv run xie-eval show-run <run_id> --json

# 接收 OTLP/HTTP trace（默认 0.0.0.0:4318，路径 /v1/traces）
uv run xie-eval otlp-server --port 4318 --auth-token "$OTLP_TOKEN"

# 查询已接收的 trace
uv run xie-eval traces --limit 20 --service act-agent
uv run xie-eval show-trace <trace_id> --json
```

默认数据库：`.xie-eval/eval.db`，可用全局参数 `--db` 指定。

---

## 配置结构

```yaml
name: my-agent-v1

dataset:
  path: datasets/agent_qa.jsonl
  # format: jsonl | json | yaml（默认按后缀推断）
  # limit: 100                       # 限制评测集大小
  # id_field / input_field / ...     # 字段名映射

target:
  type: otel                         # otel | http

  otel:                              # type=otel 时
    service_name: my-agent
    mode: buffer                     # buffer（SpanBuffer）| collector（OTLP/HTTP）
    endpoint: http://localhost:4318  # collector 模式的目标端点（可选）
    db_path: .xie-eval/eval.db       # collector 模式落库位置
    receiver: { host: 127.0.0.1, port: 4318, auto_start: true }
    correlation: { mode: attribute, wait_for_status: ok }

  http:                              # type=http 时
    endpoint: https://api.acme.com/agent
    method: POST
    timeout_s: 60
    headers: { Authorization: Bearer ${AGENT_TOKEN} }
    request_template: '{"message": "${input}"}'
    response_path: "$.answer"

evaluators:
  - type: contains
    name: answer_accuracy
    required: true
  - type: tool_call
    name: tool_usage
    required: false
    params: { mode: all }
  - type: llm_judge
    name: response_quality
    weight: 0.5
    threshold: 0.6
    params:
      endpoint: https://api.openai.com/v1
      api_key_env: OPENAI_API_KEY
      model: gpt-4o-mini
      dimensions: [accuracy, helpfulness, safety, completeness]
      scale: 5

budget:
  max_tokens: 200000
  max_cost_usd: 1.0
  max_seconds: 300
  per_sample_timeout_s: 60

concurrency: { shards: 4, max_concurrency: 8 }
retries: { max_attempts: 2, initial_backoff_s: 0.5 }

alerting:
  thresholds:
    answer_accuracy: 0.85
    overall_pass_rate: 0.80
  webhook_url: https://example.com/hooks/eval
  fail_on_alert: false
```

配置支持 `${ENV_VAR}` / `${ENV_VAR:-default}` 环境变量替换、相对路径解析、未知字段拒绝、密钥自动脱敏。

---

## 架构

```text
CLI / Python API
      │
      ▼
EvalPlatform ──► TaskConfig / DatasetLoader
      │
      ▼
ExecutionEngine ──► Shards ──► asyncio.Semaphore ──► Retry / Timeout / Budget
      │
      ▼
Target（接入层）
  ├── OtelTarget  ◄──  SpanBuffer ◄── OTel Collector / Agent 进程 instrumentation
  │       │
  │       └── from_otel_spans() ──► TargetTrace（OpenInference 对齐）
  │
  └── HttpTarget  ──► httpx.AsyncClient ──► Agent HTTP API
                │
                └── from_http_response() ──► TargetTrace

TargetResult + TargetTrace
      │
      ├──► EvaluatorEngine（规则 / 嵌入 / LLM Judge）
      ├──► SQLiteStore（runs / samples / sample_metrics）
      └──► Reporting（Markdown / HTML / CSV / Badcases / Compare / Alerts）
```

目录结构：

```text
src/com/ai/eval/
├── __init__.py / api.py         # 版本与对外便捷 API
├── domain/                      # 领域模型（无外部业务依赖）
│   ├── sample.py                # EvalSample
│   ├── trace.py                 # TargetTrace（OpenInference 对齐） / TargetResult
│   ├── evaluation.py            # MetricResult / SampleResult
│   ├── run.py                   # RunRecord / RunSummary / Alert
│   └── status.py                # 状态字面量
├── config/                      # 配置管理
│   ├── models.py                # TaskConfig 及子配置（otel / http 两种接入）
│   ├── loader.py                # YAML/JSON、环境变量、路径解析
│   └── redaction.py             # 密钥脱敏
├── datasets/                    # 数据集加载与指纹
│   ├── loader.py
│   └── fingerprint.py
├── targets/                     # 被测对象接入层
│   ├── base.py                  # BaseTarget 抽象基类
│   ├── otel_target.py           # SpanBuffer + OtelTarget
│   ├── http_target.py           # HttpTarget（httpx + JSONPath）
│   └── registry.py              # dict 注册 + register_target_type() API
├── evaluators/                  # 评测器引擎
│   ├── base.py / utils.py
│   ├── rules/                   # text / structured 规则评测
│   ├── semantic.py              # 嵌入相似度（可选依赖）
│   ├── judge.py                 # LLM Judge（HTTP-only，无 LangChain 依赖）
│   └── registry.py              # 注册表 + 延迟加载 optional 评测器
├── execution/                   # 任务执行与调度
│   ├── engine.py                # 重试/超时/预算/评测编排
│   ├── budget.py                # Token/成本/墙钟熔断
│   └── scheduler.py             # 分片/并发/优先级队列
├── reporting/                   # 聚合、报告与对比
│   ├── summary.py               # 指标聚合与告警
│   ├── markdown.py / html.py    # 渲染
│   ├── csv_export.py / badcases.py
│   ├── compare.py               # A/B 差异
│   └── artifacts.py / formatting.py
├── storage/                     # 持久化
│   ├── contract.py              # RunStore 协议
│   ├── schema.py                # SQL Schema
│   └── sqlite.py                # SQLite 实现
├── application/                 # 应用编排
│   ├── platform.py              # EvalPlatform 门面
│   ├── outcome.py / run_ids.py
│   └── notifications.py         # Webhook
└── cli/                         # 命令行
    ├── main.py / parser.py / console.py
    └── commands/                # run / compare / reports / inspect
```

---

## Python API

```python
import asyncio
from com.ai.eval.api import EvalPlatform, load_task_config

config = load_task_config("examples/configs/task.yaml")

with EvalPlatform(".xie-eval/eval.db") as platform:
    outcome = asyncio.run(platform.run_task(config))
    print(outcome.run.summary.pass_rate)
    print(outcome.artifacts["report_html"])
```

---

## 测试

```bash
uv run pytest          # 98 passed，全离线
```

覆盖配置校验、数据集边界、规则评测、Target 接入（Otel / HTTP）、Trace 转换、并发调度、重试/超时/预算、SQLite 持久化、报告与 A/B 对比。

---

## MVP 边界

已落地：配置、数据集、OTel/HTTP 两种接入、标准 OTLP/HTTP 接收与 trace 查询、OpenInference Trace、规则/嵌入/Judge、分片并发、优先级队列、重试/超时/预算、SQLite、Markdown/HTML/CSV、A/B 对比、坏 case 导出、阈值告警与 CI 退出码。

暂未落地（设计文档给出扩展路径）：分布式执行、Web UI、多租户、人工标注闭环、Trace 可视化看板、实时运行监控、断点续跑、OpenTelemetry Collector 进程。
