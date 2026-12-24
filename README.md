# xie-ai-eval

一个**跨框架 AI Agent 自动化评测平台**。围绕 OpenCompass 的模块化解耦思路，把评测拆成五层：配置管理、任务调度、接入层、Grader引擎、结果与报告。

- **两种接入模式覆盖 7 种主流框架**：OpenTelemetry（LangChain / LangGraph / DeerFlow 2 / Pi / DeepSeek Harness）和 HTTP API（Coze / Dify / 任意 Agent-as-a-Service）。新建 Agent 接入评测**仅需写 YAML 配置，零 Python 代码**。
- **OpenInference 对齐的完整 Trace**：10 种 span kind（LLM / TOOL / AGENT / RETRIEVER / EMBEDDING / RERANKER / CHAIN / GUARDRAIL / EVALUATOR / PROMPT），每个 span 自动记录耗时、Token、成本、错误。
- **两类Grader**：规则指标（Exact / Contains / Regex / JSON Schema / Tool Call / Retrieval Hit / Numeric）、LLM Judge 多维打分（HTTP-only）。
- **A/B 对比**：基线 vs 候选，自动列出进步、退化、新增、移除Task，并生成 HTML 对比看板。
- **坏 case 闭环**：一键导出可回归 JSONL，报告含失败Task与完整 Trace。
- **成本与稳定性**：分片并发、优先级队列、重试退避、单Task超时、Token / 成本 / 墙钟预算熔断、阈值告警。
- **PostgreSQL 持久化与运行日志**：runs / samples / metrics 与 OTLP trace 统一落 PostgreSQL；默认写 `logs/` 并按天滚动。
- **本地可重复测试**：111 个测试无需 API Key，存储测试使用独立的 PostgreSQL 测试库（不可达时跳过）。

> 详细设计见 [docs/技术方案设计文档.md](docs/技术方案设计文档.md)。

---

## 快速开始

要求：Python >= 3.10、[uv](https://docs.astral.sh/uv/)、PostgreSQL（默认本机 `127.0.0.1:5432`）。

```bash
# 1. 安装依赖（含测试）
uv sync --extra dev

# 2. 指定 PostgreSQL 连接串（本机 act-agent 的 Postgres，使用独立库名）
export XIE_EVAL_DATABASE_URL=postgresql://act:act@127.0.0.1:5432/xie_eval

# 3. 初始化数据库与表结构（库不存在会自动创建）
uv run xie-eval init-db

# 4. 运行测试（142 passed，直接使用 xie_eval；每个用例前后清空业务表）
uv run pytest

# 5. 跑通 act-agent OTel 评测示例
uv run xie-eval run -c examples/configs/act_agent_otel.yaml
```

> 连接串也可用 `--dsn` 传入：`uv run xie-eval --dsn postgresql://... run -c ...`。
> 默认库名为 `xie_eval`，与 act-agent 的 `act_agent` 库隔离，避免混用。
> 运行日志默认写入项目下的 `logs/xie-eval.log`。

---

## 存储（PostgreSQL）与运行日志

### PostgreSQL 初始化

平台只使用 PostgreSQL 一套存储实现，表结构与索引如下（`init-db` 自动创建）：

- `runs` / `samples` / `sample_metrics`：评测运行、逐Task结果与指标。
- `otel_traces` / `otel_spans`：OTLP 接收到的 trace 汇总与 span 明细。
- 索引：`idx_runs_started`、`idx_metrics_metric`、`idx_samples_passed`、
  `idx_otel_traces_received`、`idx_otel_traces_service`、`idx_otel_spans_trace`。

连接串解析顺序：`--dsn` > `XIE_EVAL_DATABASE_URL` > `DATABASE_URL` >
`postgresql://act:act@127.0.0.1:5432/xie_eval`。

```bash
# 创建 xie_eval 库（不存在时）并建表/索引；重复执行是幂等的
uv run xie-eval init-db

# 使用其它实例/库
uv run xie-eval --dsn postgresql://user:pass@db-host:5432/xie_eval init-db
```

> 本机 5432 上已有 act-agent 使用的 `act_agent` 库，本平台固定使用独立的
> `xie_eval` 库，不会写入 act-agent 的表。测试直接复用 `xie_eval`，每个用例
> 执行前后会清空 `runs` / `samples` / `sample_metrics` / `otel_traces` /
> `otel_spans`，因此测试会重置该库中的评测数据；需要指向其它实例时可用
> `XIE_EVAL_TEST_DATABASE_URL` 覆盖。

### 运行日志

覆盖三段关键链路：

1. **接收请求**：CLI 命令、OTLP/HTTP 请求（路径、内容类型、长度、来源）。
2. **核心处理**：数据集加载、trace 解码/关联、逐Task状态、指标、耗时、Token、成本、重试。
3. **最终落库**：run 开始/完成/失败落库、OTLP 批次落库的 span/trace 数量。

每条日志都会带上当前业务上下文里的关键 ID：

```text
2026-12-11 10:00:00 INFO [com.ai.eval.execution.engine]【run_id=20261211-...】 trial processed ...
2026-12-11 10:00:01 INFO [com.ai.eval.agent_harness.otel_harness]【trace_id=abc123 run_id=20261211-...】 otlp trace correlated ...
```

- `run_id`：一次评测任务内所有日志都会携带。
- `trace_id`：trace 关联成功后，该Task后续的评测/落库日志都会携带；OTLP 接收线程在单 trace 批次下也会携带。
- 批量接收多个 trace 时，`trace_ids=[...]` 会写在日志正文里。

默认写入 `logs/xie-eval.log`，按天滚动（保留 14 天）。可配置：

| 配置项 | CLI | 环境变量 | 默认值 |
| --- | --- | --- | --- |
| 日志级别 | `--log-level` | `XIE_EVAL_LOG_LEVEL` | `INFO` |
| 日志目录 | `--log-dir` | `XIE_EVAL_LOG_DIR` | `<项目>/logs` |
| 滚动保留天数 | - | `XIE_EVAL_LOG_BACKUP_DAYS` | `14` |

`logs/` 已加入 `.gitignore`。

---

## 接入 7 种 Agent 框架

### OpenTelemetry 模式（LangChain / LangGraph / DeerFlow 2 / Pi / DeepSeek Harness）

两种接入方式：

**1. 进程内 SpanBuffer**（默认，适合嵌入同一 Python 进程）

```yaml
agent_harness:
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
agent_harness:
  type: otel
  otel:
    mode: collector
    service_name: act-agent
    receiver:
      host: 127.0.0.1
      port: 4318
      paths: [/v1/traces, /otel/v1/traces]
      auth_token: ${OTLP_TOKEN}        # 可选
      auto_start: true
    correlation:
      mode: attribute                  # attribute | claim
      sample_id_attribute: xie_eval.sample_id   # 主键：精确匹配 sample.id
      fallback_attributes: [session_id, thread_id, request_id]
      fallback_after_s: 5              # 主键等不到才兜底
      settle_s: 8                      # trace 静默 N 秒后才认领（多轮/HITL）
      wait_for_status: ok              # 跳过 HITL 预览产生的 error trace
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
`examples/act_agent_live_driver.py` 会在 `/messages` 和 `/resume` 请求上带
`X-Xie-Eval-Sample-Id: <sample_id>`，act-agent 将其映射为 `xie_eval.sample_id` span 属性；
平台优先按该属性精确关联，只有主键等待超时后才回退到 `session_id` / `thread_id`。

### HTTP API 模式（Coze / Dify / 任意 Agent Service）

```yaml
name: coze-researcher-bot
dataset: { path: datasets/research.jsonl }
agent_harness:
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
agent_harness:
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

## OTLP 数据流转与评测触发

### 关联规则（优先级从高到低）

1. 显式 `sample.metadata.trace_id` / agent 命令 stdout 输出的 `trace_id`；
2. **精确匹配** `sample_id_attribute`（默认 `xie_eval.sample_id`）== `sample.id`；
3. 主键等待超过 `fallback_after_s`（默认 5s）后，回退到 `session_id` / `thread_id` / `request_id`
   （含 `langsmith.metadata.*`）；
4. `correlation.mode: claim` 或 `allow_claim_fallback: true` 时，按接收顺序认领最老的未认领 trace。

`wait_for_status: ok` 不再丢弃 HITL 预览 trace：`tools` span 标记
`langsmith.metadata.hitl_required=true` 且带有 `GraphInterrupt` 事件时，该 trace 会被识别为
HITL 预览并进入 `hitl_pending`，不会当成 agent error。
`settle_s` 只解决**连续事件**的时序问题：同一条 trace 的 span 可能被 BatchSpanProcessor
拆成间隔约 5 秒的两批，静默 8–10 秒再认领。HITL 是**非连续事件**，不使用静默窗口等待审批。

配置了 `agent_command` 时，AgentHarness 还会忽略本次 Task 启动之前接收到的 trace，避免
sample id 固定（如 `act-create-001`）时误匹配上一次运行遗留的未认领 trace。

### HITL（人工审批）

写操作会触发 act-agent 的 HITL interrupt。xie-eval 将审批建模为正式状态：

| 状态 | 含义 | 指标 |
| --- | --- | --- |
| `hitl_pending` | 预览已到达，等待人工决定或 `/resume` trace | 暂不计算，不计入失败 |
| `hitl_cancelled` | 用户拒绝，resume trace 带 `hitl_verdict=cancel` | 按用例预期正常评测 |
| `hitl_expired` | 超过 `expire_after_s` 仍无 resume trace | 暂不计算 |
| `success` / `error` | 审批通过并执行完成 | 正常评测 |

```yaml
correlation:
  settle_s: 8              # 只用于连续 trace 的 span 批次收敛
  hitl:
    expire_after_s: 86400  # pending 过期时间
```

- 未审批（驱动 `defer` 或无审批信号）：运行立即返回 `hitl_pending`，控制台显示
  `HITL`，报告单独列出，不算失败。
- 驱动已立即审批（`hitl.state=approved/cancelled`）：resume trace 是本次操作的
  连续结果，本次运行会等待其到达并正常评测；这里等待的是 trace 到达，不是人工决定。
- 不存在固定的 in-run 审批等待时间（不再支持 `wait` 模式）：真实用户的审批可能
  几秒或几小时后才发生，统一交给 `reconcile`。
- 审批通过/拒绝后，最终 trace 会正常评测；拒绝场景由数据集期望决定通过与否。

**多次 HITL 与持久化**

一条业务可能多次触发 HITL（一次写操作批 = 一条交互）。持久化到 `sample_hitl`
子表，每个交互一行：

```text
seq | state | action | tool_calls | interrupt_ids
previous_trace_id | preview_trace_id | final_trace_id | inferred
```

- `preview_trace_id`：包含 interrupt span 的那条流程 trace，永远来自实际 trace；
- `final_trace_id`：解决该次审批的 `/resume` trace；
- `previous_trace_id`：该 preview 在Task时间线上紧邻的前一条 trace；
- 同一 trace 可以同时是上一轮的 `final_trace_id` 和下一轮的
  `preview_trace_id`（resume 后再次触发写操作）；
- 链按 trace 开始时间重建，与 OTLP 到达顺序无关；
- 立即审批时即使先查到 `/resume` trace，链重建也会回填 preview；`reconcile`
  同样会对已 `approved/cancelled` 但缺 preview 的Task做 backfill；
- `samples.hitl_*` 列保留聚合值（`hitl_state` / `hitl_json` 完整链 /
  首个 preview / 最后一个 final）。

- 延迟审批（如数小时后）：启动常驻接收器保存 `/resume` trace，再执行

  ```bash
  xie-eval otlp-server --port 4318
  xie-eval reconcile --run-id <id>            # 处理一次
  xie-eval reconcile --run-id <id> --watch    # 持续轮询
  ```

  命令会更新 samples / sample_hitl / sample_metrics / run summary 并重新生成报告。
- 驱动侧支持多轮审批：

  ```json
  "hitl": {
    "decision": "confirm | reject | defer",
    "decisions": ["confirm", "reject"],
    "confirmations": ["确认创建 X", "确认修改 X"],
    "delay_s": 0,
    "max_rounds": 5
  }
  ```

  `decisions` 按轮次消费；未配置时每轮使用 `decision`。`defer` 表示本轮不审批，
  留给后续 `reconcile`；达到 `max_rounds` 仍有 interrupt 时保持 pending。

### 数据流

```text
测试集 Task
  │  xie-eval run -c task.yaml
  ▼
OtelAgentHarness(collector)
  │  ① 按需启动 OTLP receiver（或连接已启动的 4318）
  │  ② 执行 agent_command，注入 XIE_EVAL_SAMPLE_ID / INPUT / METADATA
  ▼
act-agent / 被测 Agent
  │  ③ 请求头 X-Xie-Eval-Sample-Id → span 属性 xie_eval.sample_id
  │  ④ 标准 OTLP/HTTP protobuf → POST http://127.0.0.1:4318/v1/traces
  ▼
OTLP receiver
  │  ⑤ 解码 protobuf / JSON / gzip
  ▼
PostgreSQL（otel_traces / otel_spans）
  │  ⑥ 轮询、按 sample_id 精确关联、必要时 session 兜底、claim
  ▼
Transcript → Graders → TrialResult
  │  ⑦ 写入 runs / samples / sample_metrics
  ▼
报告产物（output_dir）：report.md/html、metrics.csv、samples.csv、badcases.jsonl
```

### 触发命令

**离线可重复流程**（内置 OTLP emitter，不依赖 act-agent）：

```bash
cd /Users/xiebingfeng/pythonSpaces/xie-ai-eval
uv run xie-eval run -c examples/configs/act_agent_otel.yaml
```

**真实 act-agent 流程**：

```bash
# 1. 启动 act-mcp 工具服务（ActivityMCP 仓库，默认 8090）
# 2. 启动 act-agent，打开原生 OTLP 上报
cd /Users/xiebingfeng/pythonSpaces/ActivityMCP/act-agent
ACT_AGENT_OTEL_ENABLED=true \
ACT_AGENT_OTEL_ENDPOINT=http://127.0.0.1:4318/v1/traces \
ACT_AGENT_OTEL_HEADERS='authorization=Bearer <token>' \
.venv/bin/python -m uvicorn act_agent.main:app --host 0.0.0.0 --port 8088

# 3.（可选）独立启动接收器；配置里 receiver.auto_start=true 时可省略
cd /Users/xiebingfeng/pythonSpaces/xie-ai-eval
uv run xie-eval otlp-server --port 4318 --auth-token <token>

# 4. 触发评测：逐条读取测试集、驱动 act-agent、接收 trace、评测并出报告
uv run xie-eval run -c examples/configs/act_agent_live.yaml
```

`examples/act_agent_live.yaml` 通过 `agent_command: python examples/act_agent_live_driver.py`
驱动 act-agent：登录 → 创建会话 → 发 `/messages` → 确认 `/resume`。每个Task都会带上
`X-Xie-Eval-Sample-Id`，因此接收端可以用 `xie_eval.sample_id` 精确关联。

> **API Key 归属**：本配置里的Grader都是规则Grader，xie-ai-eval 自身不发起 LLM 调用；
> 评测期间的 LLM 请求全部由被测服务 act-agent 发起，使用 act-agent 自身的
> `ACT_AGENT_LLM_API_KEY`（未设置时回退 shell 的 `DEEPSEEK_API_KEY`）。
> xie-ai-eval 自身唯一会调用 LLM API 的是 `llm_judge` Grader：默认读取
> `XIE_EVAL_KEY`（见项目根目录 `.env`，进程环境变量优先）；如配置了
> `params.api_key`（key 字面量、环境变量名或 `${VAR}`），则优先使用它。
>
> 驱动会在每个Task结束后删除自己创建的 act-agent 会话（避免触达 act-agent 每租户
> 50 个会话上限导致 HTTP 429）；处于 `awaiting_confirmation` 的 HITL 会话会保留
> 供人工后续审批。调试时可设置 `ACT_AGENT_KEEP_SESSION=1` 保留会话。

### 默认收录与存放位置

- **trace 数据**：PostgreSQL 的 `otel_traces` / `otel_spans`（连接串见上文，默认库
  `xie_eval`）
  - `otel_traces`：`trace_id`、`service.name`、root span、开始/结束时间、耗时、span 数、
    status、resource/attributes JSON、`claimed_by_run`、`claimed_sample_id`、`received_at`
  - `otel_spans`：`span_id`、`parent_span_id`、name、kind、时间、status、attributes JSON
    （含 `xie_eval.sample_id`、`langsmith.*`、`gen_ai.*`）、resource JSON、events JSON
  - 默认会把 span attributes 原样落库，因此会收录 `gen_ai.prompt` / `gen_ai.completion`、
    工具入参/出参等完整内容（可能含 Prompt、模型输出和业务数据），当前未做字段级脱敏；
    生产环境需按数据分级配置脱敏或保留期。
  - 原始 OTLP 二进制不落库，落库的是解码后的规范化 span；trace 可用
    `uv run xie-eval traces` / `show-trace <trace_id>` 或 HTTP `/api/traces` 查询。
- **评测结果**：PostgreSQL 的 `runs` / `samples` / `sample_metrics`。
- **报告产物**：由 YAML 的 `output_dir` 决定，默认相对配置文件目录解析；
  `examples/configs/act_agent_live.yaml` 的 `output_dir: runs` 会落到
  `examples/configs/runs/<timestamp>-<task>-<hash>/`，包含 `report.md`、`report.html`、
  `metrics.csv`、`samples.csv`、`badcases.jsonl`。

> 为什么真实验证产物在 `/private/tmp/act_native_runs/`：那次验证是两步：
> 1. 先运行 `examples/act_agent_live_driver.py` 驱动真实 act-agent，得到 `session_id`；
> 2. 再用临时 YAML `/tmp/act_native_eval.yaml` 执行：
>    `uv run xie-eval run -c /tmp/act_native_eval.yaml --json`。
>
> 该临时 YAML 写的是 `dataset: /tmp/act_native_dataset.jsonl`、
> `output_dir: /tmp/act_native_runs`，macOS 上 `/tmp` 实际指向 `/private/tmp`。
> 目录由配置的 `output_dir` 决定，不是代码默认值。仓库内的
> `examples/configs/act_agent_live.yaml` 已经把“驱动 act-agent + 评测”合并成一条命令，
> 正常触发会落到 `examples/configs/runs/<run_id>/`。

---

## CLI

```bash
# 初始化 PostgreSQL 数据库与表结构（幂等）
uv run xie-eval init-db
uv run xie-eval --dsn postgresql://user:pass@host:5432/db init-db

# 运行一个或多个任务
uv run xie-eval run -c task.yaml

# 覆盖产物目录 / 机器可读输出 / 告警即失败（CI 门禁，退出码 3）
uv run xie-eval run -c task.yaml --output-dir artifacts --json --fail-on-alert

# 基线 vs 候选
uv run xie-eval compare <baseline_run_id> <candidate_run_id>

# 重新生成报告
uv run xie-eval report <run_id> --formats md,html,csv

# 导出坏 case（默认只导失败Task）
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

默认数据库：PostgreSQL `xie_eval` 库，可用全局参数 `--dsn` 或环境变量
`XIE_EVAL_DATABASE_URL` 指定连接串。

---

## 配置结构

```yaml
name: my-agent-v1

dataset:
  path: ../datasets/act_agent_activity.jsonl   # 相对配置文件目录
  # format: jsonl | json | yaml（默认按后缀推断）
  # limit: 100                       # 限制评测集大小
  # id_field / input_field / ...     # 字段名映射

agent_harness:
  type: otel                         # otel | http

  otel:                              # type=otel 时
    service_name: my-agent
    mode: buffer                     # buffer（SpanBuffer）| collector（OTLP/HTTP）
    endpoint: http://localhost:4318  # collector 模式的目标端点（可选）
    receiver: { host: 127.0.0.1, port: 4318, auto_start: true }
    correlation:
      mode: attribute
      sample_id_attribute: xie_eval.sample_id
      fallback_attributes: [session_id, thread_id, request_id]
      fallback_after_s: 5
      wait_for_status: ok

  http:                              # type=http 时
    endpoint: https://api.acme.com/agent
    method: POST
    timeout_s: 60
    headers: { Authorization: Bearer ${AGENT_TOKEN} }
    request_template: '{"message": "${input}"}'
    response_path: "$.answer"

graders:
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
      api_key: OPENAI_API_KEY   # 可填 key 字面量或环境变量名；省略时默认用 XIE_EVAL_KEY
      model: gpt-4o-mini
      dimensions: [accuracy, helpfulness, safety, completeness]
      scale: 5

budget:
  max_tokens: 200000
  max_cost_usd: 1.0
  max_seconds: 300
  per_trial_timeout_s: 60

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
EvalPlatform ──► EvaluationSuiteConfig / DatasetLoader
      │
      ▼
ExecutionEngine ──► Shards ──► asyncio.Semaphore ──► Retry / Timeout / Budget
      │
      ▼
AgentHarness（接入层）
  ├── OtelAgentHarness  ◄──  SpanBuffer ◄── OTel Collector / Agent 进程 instrumentation
  │       │
  │       └── from_otel_spans() ──► Transcript（OpenInference 对齐）
  │
  └── HttpAgentHarness  ──► httpx.AsyncClient ──► Agent HTTP API
                │
                └── from_http_response() ──► Transcript

AgentRunResult + Transcript
      │
      ├──► GraderEngine（规则 / LLM Judge）
      ├──► PostgreSQLStore（runs / samples / sample_metrics）
      └──► Reporting（Markdown / HTML / CSV / Badcases / Compare / Alerts）
```

目录结构：

```text
src/com/ai/eval/
├── __init__.py / api.py         # 版本与对外便捷 API
├── domain/                      # 领域模型（无外部业务依赖）
│   ├── sample.py                # Task
│   ├── trace.py                 # Transcript（OpenInference 对齐） / AgentRunResult
│   ├── evaluation.py            # GraderResult / TrialResult
│   ├── run.py                   # EvaluationRun / RunSummary / Alert
│   └── status.py                # 状态字面量
├── config/                      # 配置管理
│   ├── models.py                # EvaluationSuiteConfig 及子配置（otel / http 两种接入）
│   ├── loader.py                # YAML/JSON、环境变量、路径解析
│   └── redaction.py             # 密钥脱敏
├── datasets/                    # 数据集加载与指纹
│   ├── loader.py
│   └── fingerprint.py
├── agent_harness/                     # 被测对象接入层
│   ├── base.py                  # AgentHarness 抽象基类
│   ├── otel_harness.py           # SpanBuffer + OtelAgentHarness
│   ├── http_harness.py           # HttpAgentHarness（httpx + JSONPath）
│   └── registry.py              # dict 注册 + register_agent_harness_type() API
├── graders/                  # Grader引擎
│   ├── base.py / utils.py
│   ├── rules/                   # text / structured 规则评测
│   ├── judge.py                 # LLM Judge（HTTP-only，无 LangChain 依赖）
│   └── registry.py              # Grader注册表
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
│   ├── schema.py                # PostgreSQL Schema 与索引
│   └── postgres.py              # PostgreSQL 实现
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
from com.ai.eval.api import EvalPlatform, load_suite_config

config = load_suite_config("examples/configs/task.yaml")

with EvalPlatform(dsn="postgresql://act:act@127.0.0.1:5432/xie_eval") as platform:
    outcome = asyncio.run(platform.run_task(config))
    print(outcome.run.summary.pass_rate)
    print(outcome.artifacts["report_html"])
```

---

## 测试

```bash
uv run pytest          # 142 passed（使用本机 PostgreSQL 测试库；不可用时自动跳过）
```

覆盖配置校验、数据集边界、规则评测、AgentHarness 接入（Otel / HTTP）、Trace 转换、并发调度、重试/超时/预算、PostgreSQL 持久化、报告与 A/B 对比。

---

## MVP 边界

已落地：配置、数据集、OTel/HTTP 两种接入、标准 OTLP/HTTP 接收与 trace 查询、OpenInference Trace、规则/Judge、分片并发、优先级队列、重试/超时/预算、PostgreSQL、运行日志、Markdown/HTML/CSV、A/B 对比、坏 case 导出、阈值告警与 CI 退出码。

暂未落地（设计文档给出扩展路径）：分布式执行、Web UI、多租户、人工标注闭环、Trace 可视化看板、实时运行监控、断点续跑、OpenTelemetry Collector 进程。
