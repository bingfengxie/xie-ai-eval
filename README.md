# xie-ai-eval

xie-ai-eval 是一个**专业 AI Agent 评测 harness**，领域模型对齐 Anthropic《Demystifying evals for AI agents》的组件模型：Task、Trial、Grader、Assertion、Transcript、Outcome、Environment、Reference solution、Evaluation suite、Agent harness。

- **Task × Trial 执行模型**：`trials: {passK: N}` 仅配置在 suite；同一 Task 的 Trial 默认串行、不同 Task 并发；聚合 `pass@k`、`pass^k`（只展示 k = passK）、Trial 通过率与 Task 通过率。
- **Grader + Assertion**：Task 内联 5 种文章对齐 Grader（`tool_calls` / `state_check` / `llm_rubric` / `transcript` / `deterministic_tests`），每个 Grader 产生一条 `GraderResult` 与若干 `AssertionResult`；`binary / weighted / hybrid` Task scoring 不再依赖 Grader 级 `required`。
- **Environment 与 Outcome**：可插拔 Environment 生命周期（`prepare → reset → observe_outcome → cleanup`），默认 `noop`；AgentHarness 可通过执行上下文获取 Environment；失败 Trial 仍尝试观察 Outcome 并标记为 error。
- **Reference solution 自检**：Task 可带 `reference_solution`；`xie-eval validate-suite -c suite.yaml` 在不启动 AgentHarness / Environment 的情况下校验 Grader 与评分引擎（`deterministic_tests` 在此模式下显式失败）。
- **Suite kind**：`capability` / `regression`；regression 未显式配置 alert thresholds 时默认对 `overall_pass_rate` 采用阈值 `1.0`。
- **两种 AgentHarness 接入**：OpenTelemetry（内存 SpanBuffer / 标准 OTLP/HTTP collector）与 HTTP API；OTLP 关联使用 `X-Xie-Eval-Trial-Id` → `xie_eval.trial_id`。
- **HITL 支持**：预览 trace、`/resume` trace 链、`hitl_pending` / `hitl_cancelled` / `hitl_expired` 状态与 `reconcile` 延迟审批。
- **报告与对比**：Markdown / HTML 报告、`trials.csv` / `metrics.csv` / `summary.csv`、badcases、按 `task_id` 对齐的 A/B compare（各 run 展示自己的 pass@k / pass^k 与单 Trial 通过率差异）。
- **PostgreSQL 持久化与日志**：`runs` / `trials` / `trial_graders` / `trial_hitl` 与 OTLP trace 统一落库；按天滚动日志。

> 详细技术设计见 [docs/技术方案设计文档.md](docs/技术方案设计文档.md)，术语文档见 [GLOSSARY.md](GLOSSARY.md)，架构决策见 [docs/adr/0001-adopt-anthropic-agent-eval-component-model.md](docs/adr/0001-adopt-anthropic-agent-eval-component-model.md)。

---

## 核心组件

| 概念 | 代码位置 | 说明 |
| --- | --- | --- |
| Task | `domain/task.py` (`Task`) | 单个测试用例，含 `id` / `kinds` / `input` / `expected` / `context` / `graders` / `metadata` / `reference_solution` |
| Trial | `domain/evaluation.py` (`TrialResult`) | 对 Task 的一次独立尝试，含 `trial_id = "{task_id}#trial-{trial_index}"`、Transcript、Outcome、Grader 结果、用量、HITL 链 |
| Grader | `graders/` | 评分逻辑，输出 `GraderResult` 与若干 `AssertionResult` |
| Assertion | `domain/evaluation.py` (`AssertionResult`) | Grader 内的一条断言，含 pass/fail、部分分、权重与原因 |
| Transcript | `domain/trace.py` (`Transcript`) | Trial 的完整执行记录（OpenInference 对齐的步骤、Token、耗时、错误） |
| Outcome | `TrialResult.outcome` + `EvalContext.outcome` | Environment 终态 JSON；不依赖 Agent 口头输出 |
| Environment | `environments/` | 可插拔生命周期：`prepare` / `reset` / `observe_outcome` / `cleanup` |
| Reference solution | `Task.reference_solution` | 已知可解参考解，可包含 `output` / `transcript` / `outcome` |
| Agent harness | `agent_harness/` | 被测 Agent 接入方式：`otel` 或 `http` |
| Evaluation suite | `config/models.py` (`EvaluationSuiteConfig`) | 一份 YAML 配置 + 一个或多个 `tasks.jsonl` / `tasks.json` 引用；加载后按 `kind` 过滤为 Task 集 |

---

## 快速开始

要求：Python >= 3.10、[uv](https://docs.astral.sh/uv/)、PostgreSQL（默认本机 `127.0.0.1:5432`）。

```bash
# 1. 安装依赖（含测试）
uv sync --extra dev

# 2. 指定 PostgreSQL 连接串（与 act-agent 的 act_agent 库隔离）
export XIE_EVAL_DATABASE_URL=postgresql://act:act@127.0.0.1:5432/xie_eval

# 3. 初始化数据库与表结构（幂等）
uv run xie-eval init-db

# 4. 运行测试
uv run pytest

# 5. 离线 OTel 示例（无需 act-agent / API Key）
uv run xie-eval run -c scenarios/act_agent/suites/act_agent_otel.yaml

# 6. 校验 suite 的 reference solution 与 Grader 配置（不启动 Agent/Environment）
uv run xie-eval validate-suite -c scenarios/act_agent/suites/act_agent_otel.yaml
```

> 连接串解析顺序：`--dsn` > `XIE_EVAL_DATABASE_URL` > `DATABASE_URL` > 默认 `postgresql://act:act@127.0.0.1:5432/xie_eval`。
> 运行日志默认写入 `logs/xie-eval.log`，按天滚动，保留 14 天。

---

## 配置结构

```yaml
name: activity-agent-v2
description: Activity creation capability suite
version: "1.0.0"                     # 必填字符串；run 记录保存为 suite_version
kind: capability                     # capability | regression，默认 capability

tasks:                               # 引用一个或多个标准 tasks.jsonl / tasks.json（仅 path）
  - path: tasks.jsonl                # 相对配置文件目录解析

agent_harness:
  type: otel                         # otel | http
  otel:
    service_name: act-agent
    mode: collector                  # buffer | collector
    receiver: { host: 127.0.0.1, port: 4318, auto_start: true }
    correlation:
      mode: attribute                # attribute | claim
      trial_id_attribute: xie_eval.trial_id
      fallback_attributes: [session_id, thread_id, request_id]
      fallback_after_s: 5
      settle_s: 8
      wait_for_status: ok
      hitl:
        expire_after_s: 86400

trials:                              # 仅 suite 级；passK 即每 Task Trial 数与报告 k
  passK: 1

scoring:
  mode: hybrid                      # binary | weighted | hybrid
  threshold: 0.8                    # weighted / hybrid 必填

environment:
  type: noop                        # 默认 noop；其他类型需注册
  options: {}

budget:
  max_tokens: 200000
  max_cost_usd: 1.0
  max_seconds: 300
  per_trial_timeout_s: 60

concurrency:
  shards: 4
  max_concurrency: 8
  parallel_trials: false            # 默认同 Task Trial 串行

retries:
  max_attempts: 2
  initial_backoff_s: 0.5

alerting:
  thresholds:
    tool_calls: 0.85
    overall_pass_rate: 0.80
  webhook_url: https://example.com/hooks/eval
  fail_on_alert: false

output_dir: runs
```

标准 `tasks.jsonl` 每行一个 Task，或 `tasks.json` 为一个 Task 数组；顶层字段与顺序为 `id`、`kinds`、`input`、`expected`、`context`（可选）、`graders`、`reference_solution`（可选）、`metadata`；`kinds` 与 `graders` 必填，Grader 配置完整内联在 Task 中：

```json
{"id": "act-create-001", "kinds": ["capability"], "input": "新建活动...", "expected": ["活动名", "开始时间"], "graders": [{"type": "tool_calls", "required": [{"tool": "create_big_activity_with_products", "params": {"name": "中秋节16", "budget": 1000}}]}, {"type": "llm_rubric", "rubric": "../prompts/final_answer_quality.md", "assertions": ["回答包含活动名称 中秋节16"]}], "metadata": {"expected_tools": ["create_big_activity_with_products"], "expected_arguments": {}}}
```

说明：

- suite 必填 `version`（非空字符串）；移除 `dataset` / `graders` / `tags` / `report`，严格校验会拒绝这些旧字段。
- `tasks:` 只支持标准 `tasks.jsonl` 或 `tasks.json`（JSON 文件内容为 Task 数组）；`TasksConfig` 仅保留 `path`，`field_map` / `format` / `limit` / `encoding` 等旧选项已被移除并被拒绝。
- 开发期间可用 JSON 数组编写 Task，上线时用 `scenarios/json_tools.py` 互转：`json_tools.py toJson tasks.jsonl` / `json_tools.py toJsonl tasks.json`（也支持 `-s source -t target`）。
- `kind` 是 suite 单值属性；加载时按 `suite.kind in task.kinds` 过滤，过滤后为空会直接失败。
- `trials.passK`：整数 ≥ 1，默认 1；Task 级 trials 覆盖已移除；报告只展示 k = passK 的 pass@k / pass^k。
- `kind: regression` 且未显式配置 `alerting.thresholds` 时，默认对 `overall_pass_rate` 使用阈值 `1.0`；`kind: capability` 默认不产生告警。
- 配置支持 `${ENV_VAR}` / `${ENV_VAR:-default}` 环境变量替换、相对路径解析、未知字段拒绝与密钥脱敏（敏感值统一打码为 `******`）。

### Grader 类型

启用的 Grader 类型为文章对齐的 5 种（`static_analysis` 暂不纳入）；旧类型 `exact_match` / `contains` / `regex` / `json_schema` / `numeric` / `retrieval_hit` / `tool_call` / `outcome` / `llm_judge` 已移除并被拒绝。

| `type` | 说明 | 主要配置 |
| --- | --- | --- |
| `tool_calls` | 校验 Transcript 中成功（无 error）的 TOOL 步骤 | `required: [{tool, params?}]` |
| `state_check` | 校验 Environment Outcome 的递归子集 | `expect: {..}` |
| `llm_rubric` | 用 OpenAI-compatible 模型逐条判定自然语言准则 | `rubric`、`assertions`、`model` / `endpoint` / `api_key` |
| `transcript` | 校验 LLM 步骤数不超过上限 | `max_turns` |
| `deterministic_tests` | 通过 Environment 能力运行确定性测试 | `required: [test files]` |

通用字段：`type`（必填）、`weight`（可选，默认 1.0）；Grader 指标名即 `type`。旧 `name` / `params` / `threshold` / `assertion_mode` / 结构化 `assertions` / Grader 级布尔 `required` 均已移除并被拒绝。

`tool_calls.params` 支持：精确值、映射/列表递归子集、比较约束（`<=` / `<` / `>=` / `>` / `!=`，如 `"<=100"`）与字符串通配符（如 `"src/auth/*"`）。每个 required 工具调用产生一条 Assertion，全部匹配才通过。

`state_check.expect` 作为 Outcome 的递归子集匹配：dict 按 key 子集，list 无序一对一（重复元素需要不同实际元素）；每个顶层 key 产生一条 Assertion。

`llm_rubric.rubric` 既可以是相对 `tasks.jsonl` 所在目录的文件路径（加载时读取文件内容），也可以是内联文本；`assertions` 是至少一条准则，逐条产生 pass/fail Assertion，全部通过才通过。连接配置保持 OpenAI-compatible 语义，由共用类 `com.ai.eval.llm.LlmConfig` 统一兜底：默认 DeepSeek（`model=deepseek-flash`、`endpoint=https://api.deepseek.com/v1`），`api_key` 默认取项目根目录 `.env` 里的 `XIE_EVAL_LLM_API_KEY`；`model` / `endpoint` / `api_key` 可显式覆盖，`api_key` 支持字面量或环境变量名。

`deterministic_tests.required` 是去重的非空测试文件清单；Grader 调用当前 Environment 的确定性测试执行能力，逐文件产生 Assertion。不支持该能力的环境（含默认 noop）给出显式 unsupported 失败；`validate-suite` 不构建 Environment，因此对 `deterministic_tests` 显式失败。

### Reference solution 数据格式

`tasks.jsonl` 每行可带 `reference_solution`：

```json
{
  "id": "act-create-001",
  "kinds": ["capability"],
  "input": "创建活动...",
  "expected": ["活动名", "开始时间", "结束时间"],
  "graders": [
    {"type": "tool_calls", "required": [{"tool": "create_big_activity_with_products"}]}
  ],
  "reference_solution": {
    "output": "创建成功",
    "transcript": {
      "steps": [
        {"step_id": "llm-1", "kind": "LLM", "name": "chat", "output": "创建成功"},
        {"step_id": "tool-1", "kind": "TOOL", "name": "create_big_activity_with_products"}
      ],
      "final_answer": "创建成功"
    },
    "outcome": {"status": "completed", "result": {"count": 1, "items": [{"id": 1}]}}
  }
}
```

`validate-suite` 使用与正式运行相同的 Grader/Assertion 与 scoring 引擎，但不会创建 AgentHarness 或 Environment。任意 Assertion 失败退出 `1`；缺失 `reference_solution` 默认标记 `skipped` 并退出 `0`；`--require-all` 下缺失参考解退出 `1`；`deterministic_tests` Grader 因不构建 Environment 会显式失败。

---

## 接入 AgentHarness

### OpenTelemetry / OTLP collector

act-agent 等独立进程使用标准 OTLP/HTTP exporter：

```bash
export ACT_AGENT_OTEL_ENABLED=true
export ACT_AGENT_OTEL_ENDPOINT=http://127.0.0.1:4318/v1/traces
```

评测运行器执行 `agent_command` 时注入：

- `XIE_EVAL_RUN_ID`
- `XIE_EVAL_TRIAL_ID`（`{task_id}#trial-{trial_index}`）
- `XIE_EVAL_TASK_ID`
- `XIE_EVAL_TRIAL_INDEX`
- `XIE_EVAL_TASK_INPUT`
- `XIE_EVAL_TASK_METADATA`

驱动脚本在请求头中携带 `X-Xie-Eval-Trial-Id: <trial_id>`；act-agent 将其映射为 span 属性 `xie_eval.trial_id`。平台按该属性精确关联 trace：

1. 显式 `task.metadata.trace_id` / agent 命令 stdout 输出的 `trace_id`；
2. 精确匹配 `correlation.trial_id_attribute`（默认 `xie_eval.trial_id`）；
3. 等待 `fallback_after_s` 后回退到 `session_id` / `thread_id` / `request_id`；
4. 仅当启用 `claim` 模式或 `allow_claim_fallback` 时按接收顺序认领。

`settle_s` 等 trace 静默收敛多批 span；HITL 为非连续事件，通过 `reconcile` 处理。

### HTTP API

```yaml
agent_harness:
  type: http
  http:
    endpoint: https://api.example.com/chat
    method: POST
    headers: { Authorization: "Bearer ${AGENT_TOKEN}" }
    request_template: '{"message": "${input}", "sid": "${task_id}"}'
    response_path: "$.answer"
    usage_path: "$.usage"
    trace_path: "$.intermediate_steps"
    trace_mapping:
      step_type_path: "$.type"
      name_path: "$.name"
      input_path: "$.input"
      output_path: "$.observation"
```

请求模板变量：`${input}`、`${task_id}`、`${trial_id}`、`${metadata.<key>}`。

---

## HITL（人工审批）

| 状态 | 含义 |
| --- | --- |
| `hitl_pending` | 预览 trace 已到达，等待人工决定或 `/resume` trace；暂不计分 |
| `hitl_cancelled` | 用户拒绝，resume trace 带取消 verdict；按预期正常评分 |
| `hitl_expired` | 超过 `expire_after_s` 仍无 resume trace |
| `success` / `error` | 审批完成并正常执行 |

- 多次 HITL 交互持久化在 `trial_hitl`（每个交互一行，含 `seq` / `state` / `tool_calls` / `previous_trace_id` / `preview_trace_id` / `final_trace_id`）。
- 延迟审批：先运行 `xie-eval otlp-server` 接收 trace，再运行 `xie-eval reconcile --run-id <id>`（或 `--watch`）更新 `trials` / `trial_hitl` / `trial_graders` / summary 并重新生成报告。
- 驱动可通过 `metadata.hitl` 控制多轮：`decision` / `decisions` / `confirmations` / `delay_s` / `max_rounds`。

---

## 存储与报告产物

PostgreSQL 表（`init-db` 自动创建/迁移）：

- `runs`：运行配置、summary（含 suite kind、pass@k/pass^k、alerts）与 `suite_version`
- `trials`：逐 Trial 结果（`task_id`, `trial_index`, `trial_id`, `outcome_json`, `agent_run_json`, HITL 聚合等）
- `trial_graders`：逐 Trial 的 Grader / Assertion 结果
- `trial_hitl`：逐 Trial 的 HITL 链
- `otel_traces` / `otel_spans`：OTLP trace 与 span 明细（含 `claimed_trial_id`）

> 旧版评测业务表（历史迁移前表）会在 schema bootstrap 时清理并重建为 Trial 模型；不会删除数据库。

`output_dir/<run_id>/` 产物：

- `report.md` / `report.html`
- `trials.csv`（逐 Trial）
- `metrics.csv`（逐 Grader / Assertion）
- `summary.csv`（suite kind、Trial/Task 通过率、pass@k/pass^k、insufficient trials、alerts）
- `badcases.jsonl`（失败 Trial，含 task/trial identity、Outcome、failed assertions、metrics、trace）

---

## CLI

```bash
# 初始化数据库 / 表结构（幂等）
uv run xie-eval init-db

# 运行评测
uv run xie-eval run -c suite.yaml
uv run xie-eval run -c suite.yaml --output-dir artifacts --json --fail-on-alert

# 校验 reference solution（不启动 Agent / Environment）
uv run xie-eval validate-suite -c suite.yaml
uv run xie-eval validate-suite -c suite.yaml --require-all --json

# A/B 对比（按 task_id 对齐，含 pass@k / pass^k 与单 Trial 通过率）
uv run xie-eval compare <baseline_run_id> <candidate_run_id>

# 重新生成报告 / 导出 badcases
uv run xie-eval report <run_id> --formats md,html,csv
uv run xie-eval badcases <run_id> -o regression.jsonl

# HITL 延迟审批
uv run xie-eval reconcile --run-id <run_id> --watch

# 查询
uv run xie-eval list-runs
uv run xie-eval show-run <run_id> --json

# OTLP receiver 与 trace 查询
uv run xie-eval otlp-server --port 4318
uv run xie-eval traces --limit 20 --service act-agent
uv run xie-eval show-trace <trace_id> --json
```

退出码：`0` 成功；`1`（`validate-suite` 校验失败 / `--require-all` 缺失参考解）；`2` 配置或运行错误；`3` `run --fail-on-alert` 或 `compare --fail-on-regression` 触发。

---

## 真实 act-agent 端到端评测

```bash
# 1. 启动 act-mcp（ActivityMCP 仓库，默认 8090）
# 2. 在 act-agent 仓库启动服务（.env 中开启 ACT_AGENT_OTEL_ENABLED=true）
cd /Users/xiebingfeng/pythonSpaces/ActivityMCP/act-agent
uv run uvicorn act_agent.main:app --port 8088

# 3. 在 xie-ai-eval 仓库执行 live eval
cd /Users/xiebingfeng/pythonSpaces/xie-ai-eval
uv run xie-eval run -c scenarios/act_agent/suites/act_agent_live.yaml

# 4. 如存在 hitl_pending Trial，启动接收器并 reconcile
uv run xie-eval otlp-server --port 4318 &
uv run xie-eval reconcile --run-id <run_id> --watch
```

`scenarios/act_agent/suites/act_agent_live.yaml` 使用 `agent_command: uv run --no-sync python scenarios/act_agent/drivers/act_agent_live_driver.py`，自动完成登录 → 建会话 → `/messages` → 审批 `/resume`，并携带 `X-Xie-Eval-Trial-Id`。驱动会在 Trial 结束后清理自己创建的会话（pending HITL 会话保留，`ACT_AGENT_KEEP_SESSION=1` 可保留调试）。

**API Key 归属**：`tool_calls` / `state_check` / `transcript` / `deterministic_tests` 与 `validate-suite` 不调用 LLM；live eval 中的 LLM 请求由 act-agent 发起，使用 act-agent 的 `ACT_AGENT_LLM_API_KEY`（`act-agent/.env` 或进程环境）。xie-ai-eval 自身仅 `llm_rubric` 会调用 LLM：所有 LLM 连接统一经 `LlmConfig` 解析，默认 DeepSeek（`https://api.deepseek.com/v1` / `deepseek-flash`），优先 `llm_rubric.api_key`（字面量 / 环境变量名），否则回退 `XIE_EVAL_LLM_API_KEY`（项目根目录 `.env` 或进程环境变量）。

---

## Python API

```python
import asyncio
from com.ai.eval.api import EvalPlatform, load_suite_config

config = load_suite_config("scenarios/act_agent/suites/act_agent_otel.yaml")

# 校验 reference solution（无需 Store）
validation = asyncio.run(EvalPlatform.validate_suite(config, require_all=False))
print(validation.exit_code, validation.tasks)

with EvalPlatform(dsn="postgresql://act:act@127.0.0.1:5432/xie_eval") as platform:
    outcome = asyncio.run(platform.run_task(config))
    print(outcome.run.summary.pass_rate)
    print(outcome.artifacts["report_html"])
```

---

## 架构与目录

```text
CLI / Python API
      │
      ▼
EvalPlatform ──► EvaluationSuiteConfig ──► resolve_suite()（ResolvedSuite：config + tasks + fingerprint + metric metas）
      │
      ▼
ExecutionEngine ──► Task × Trial 调度 / Shards / Retry / Timeout / Budget
      │                  │
      │                  ├── Environment（prepare / reset / observe_outcome / cleanup / deterministic tests）
      │                  └── AgentHarness（otel / http）──► Transcript + Outcome
      ▼
Graders（tool_calls / state_check / llm_rubric / transcript / deterministic_tests）
      │   GraderResult + AssertionResult
      ▼
Scoring / pass@k / pass^k / Alerts
      │
      ├──► PostgreSQLStore（runs / trials / trial_graders / trial_hitl）
      └──► Reporting（Markdown / HTML / CSV / Badcases / Compare）
```

场景目录（评测套件配置、标准 `tasks.jsonl`、rubric 与触发驱动）：

```text
scenarios/
├── json_tools.py       # Task 文件 JSON 数组 <-> JSONL 转换工具
└── act_agent/
    ├── suites/         # act_agent_otel.yaml / act_agent_live.yaml
    ├── tasks/          # act_agent_activity.jsonl
    ├── prompts/        # final_answer_quality.md（llm_rubric 引用的 rubric）
    └── drivers/        # act_agent_live_driver.py / act_agent_trace_sender.py
```

测试目录与被测包结构对齐：

```text
tests/
├── agent_harness/  application/  config/  tasks/  environments/
├── execution/      graders/      otlp/    reporting/ storage/
├── test_hitl.py    test_logging_setup.py  test_redaction.py
├── conftest.py     support.py
```

```text
src/com/ai/eval/
├── api.py
├── domain/
│   ├── task.py                  # Task（含 kinds / graders / reference_solution）
│   ├── trace.py                 # Transcript / AgentRunResult
│   ├── evaluation.py            # GraderResult / AssertionResult / TrialResult
│   ├── run.py                   # EvaluationRun / RunSummary / Alert
│   └── status.py                # RunStatus / TrialStatus / SuiteKind
├── config/                      # EvaluationSuiteConfig、loader、redaction
├── tasks/                       # 标准 tasks.jsonl 加载（load_tasks）与指纹
├── agent_harness/               # AgentHarness、Otel/Http 实现、trial 上下文
├── environments/                # Environment 协议、noop、注册表、上下文
├── graders/
│   ├── tool_calls.py            # tool_calls Grader
│   ├── state_check.py           # state_check Grader
│   ├── rubric.py                # llm_rubric Grader（OpenAI-compatible judge）
│   ├── transcript.py            # transcript Grader
│   ├── deterministic.py         # deterministic_tests Grader
│   ├── matching.py              # 子集 / 工具参数匹配 helper
│   ├── scoring.py               # Task scoring（binary / weighted / hybrid）
│   └── utils.py                 # JSON 提取等 helper
├── execution/                   # engine / budget / scheduler
├── application/                 # platform / validation / outcome / notifications
├── reporting/                   # summary / markdown / html / csv / badcases / compare
├── storage/                     # schema / postgres / contract
└── cli/                         # parser / commands（run / validate-suite / compare / ...）
```

---

## 测试

```bash
uv run pytest
```

覆盖领域模型、配置校验、`tasks.jsonl` 加载与 kind 过滤、5 种文章对齐 Grader、Task scoring、Multi-Trial 与 pass@k/pass^k、Environment 生命周期与 Outcome、reference solution 与 `validate-suite`、OTLP trial_id 关联、HITL 链、PostgreSQL 持久化、报告 / CSV / badcases / compare，以及 `scenarios/act_agent` 全部 suite / tasks / rubric 的配置合同与端到端加载。存储测试使用 `XIE_EVAL_TEST_DATABASE_URL`（默认 `xie_eval` 库），不可达时自动跳过。

---

## 范围边界

已落地：上述 Task/Trial/Grader/Assertion/Environment/Outcome/Reference solution/Suite kind、suite `version` / `tasks:` 多文件引用 / `kinds` 过滤 / `trials.passK`、Task 内联 5 种文章对齐 Grader、OTel/HTTP 接入、标准 OTLP/HTTP 接收、HITL、PostgreSQL、报告与 A/B compare、坏 case 导出、CI 退出码。

暂未落地：`static_analysis` Grader、人工标注工作流、分布式 worker、Web UI。
