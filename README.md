# xie-ai-eval

xie-ai-eval 是一个**专业 AI Agent 评测 harness**，领域模型对齐 Anthropic《Demystifying evals for AI agents》的组件模型：Task、Trial、Grader、Assertion、Transcript、Outcome、Environment、Reference solution、Evaluation suite、Agent harness。

- **Task × Trial 执行模型**：支持 `trials: N` 与 Task 级覆盖；同一 Task 的 Trial 默认串行、不同 Task 并发；聚合 `pass@k`、`pass^k`、Trial 通过率与 Task 通过率。
- **Grader + Assertion**：规则 Grader（exact_match / contains / regex / json_schema / tool_call / retrieval_hit / numeric）、`outcome` 终态 Grader（JSONPath / JSON Schema / 子集匹配）、`transcript` 过程 Grader（max_turns / max_tool_calls / required_tools / forbidden_tools）以及 `llm_judge`；支持 `all / any / weighted / mean` 断言聚合与 `binary / weighted / hybrid` Task scoring。
- **Environment 与 Outcome**：可插拔 Environment 生命周期（`prepare → reset → observe_outcome → cleanup`），默认 `noop`；AgentHarness 可通过执行上下文获取 Environment；失败 Trial 仍尝试观察 Outcome 并标记为 error。
- **Reference solution 自检**：Task 可带 `reference_solution`；`xie-eval validate-suite -c suite.yaml` 在不启动 AgentHarness / Environment 的情况下校验 Grader 与评分引擎。
- **Suite kind**：`capability` / `regression`；regression 未显式配置 alert thresholds 时默认对 `overall_pass_rate` 采用阈值 `1.0`。
- **两种 AgentHarness 接入**：OpenTelemetry（内存 SpanBuffer / 标准 OTLP/HTTP collector）与 HTTP API；OTLP 关联使用 `X-Xie-Eval-Trial-Id` → `xie_eval.trial_id`。
- **HITL 支持**：预览 trace、`/resume` trace 链、`hitl_pending` / `hitl_cancelled` / `hitl_expired` 状态与 `reconcile` 延迟审批。
- **报告与对比**：Markdown / HTML 报告、`trials.csv` / `metrics.csv` / `summary.csv`、badcases、按 `task_id` 对齐的 A/B compare（含 pass@k / pass^k 与单 Trial 通过率差异）。
- **PostgreSQL 持久化与日志**：`runs` / `trials` / `trial_graders` / `trial_hitl` 与 OTLP trace 统一落库；按天滚动日志。

> 详细技术设计见 [docs/技术方案设计文档.md](docs/技术方案设计文档.md)，术语文档见 [GLOSSARY.md](GLOSSARY.md)，架构决策见 [docs/adr/0001-adopt-anthropic-agent-eval-component-model.md](docs/adr/0001-adopt-anthropic-agent-eval-component-model.md)。

---

## 核心组件

| 概念 | 代码位置 | 说明 |
| --- | --- | --- |
| Task | `domain/task.py` (`Task`) | 单个测试用例，含 `input` / `expected` / `context` / `metadata` / `reference_solution` |
| Trial | `domain/evaluation.py` (`TrialResult`) | 对 Task 的一次独立尝试，含 `trial_id = "{task_id}#trial-{trial_index}"`、Transcript、Outcome、Grader 结果、用量、HITL 链 |
| Grader | `graders/` | 评分逻辑，输出 `GraderResult` 与若干 `AssertionResult` |
| Assertion | `domain/evaluation.py` (`AssertionResult`) | Grader 内的一条断言，含 pass/fail、部分分、权重与原因 |
| Transcript | `domain/trace.py` (`Transcript`) | Trial 的完整执行记录（OpenInference 对齐的步骤、Token、耗时、错误） |
| Outcome | `TrialResult.outcome` + `EvalContext.outcome` | Environment 终态 JSON；不依赖 Agent 口头输出 |
| Environment | `environments/` | 可插拔生命周期：`prepare` / `reset` / `observe_outcome` / `cleanup` |
| Reference solution | `Task.reference_solution` | 已知可解参考解，可包含 `output` / `transcript` / `outcome` |
| Agent harness | `agent_harness/` | 被测 Agent 接入方式：`otel` 或 `http` |
| Evaluation suite | `config/models.py` (`EvaluationSuiteConfig`) | 一份 YAML 配置 + 一个 dataset；每条数据是一个 Task |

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
kind: capability                     # capability | regression，默认 capability
trials: 3                            # 每个 Task 的 Trial 数（Task metadata.trials 可覆盖）

dataset:
  path: ../datasets/act_agent_activity.jsonl   # 相对配置文件目录
  # format: jsonl | json | yaml
  # limit: 100
  # id_field / input_field / expected_field / context_field / metadata_field
  # reference_solution_field: reference_solution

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

graders:
  - type: contains
    name: answer_accuracy
    required: true
    params: { mode: all }
  - type: tool_call
    name: tool_usage
    required: true
    params:
      mode: all
      expected_tools: [create_activity]
  - type: outcome
    name: final_state
    required: true
    assertions:
      - name: status_completed
        params: { type: jsonpath, path: "$.status", equals: completed }
      - name: result_shape
        params:
          type: json_schema
          path: "$.result"
          schema:
            type: object
            required: [count, items]
      - name: has_expected_item
        params:
          type: subset
          path: "$.result"
          expected: { count: 1 }
  - type: transcript
    name: process_constraints
    params:
      max_turns: 8
      max_tool_calls: 10
      required_tools: [create_activity]
      forbidden_tools: [delete_activity]
  - type: llm_judge
    name: response_quality
    required: false
    weight: 0.5
    threshold: 0.6
    params:
      endpoint: https://api.openai.com/v1
      api_key: OPENAI_API_KEY       # key 字面量 / 环境变量名 / ${VAR}；省略时默认 XIE_EVAL_KEY
      model: gpt-4o-mini
      dimensions: [accuracy, helpfulness, safety, completeness]
      scale: 5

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
    answer_accuracy: 0.85
    overall_pass_rate: 0.80
  webhook_url: https://example.com/hooks/eval
  fail_on_alert: false

report:
  pass_k: [1, 2, 3]

output_dir: runs
```

说明：

- `kind: regression` 且未显式配置 `alerting.thresholds` 时，默认对 `overall_pass_rate` 使用阈值 `1.0`；`kind: capability` 默认不产生告警。
- 仅使用规范配置字段；旧字段（`evaluators` / `target` / `per_sample_timeout_s`）已移除并会被配置校验拒绝。
- 配置支持 `${ENV_VAR}` / `${ENV_VAR:-default}` 环境变量替换、相对路径解析、未知字段拒绝与密钥脱敏（敏感值统一打码为 `******`）。

### Grader 类型

| `type` | 说明 | 主要参数 |
| --- | --- | --- |
| `exact_match` | 输出与 `expected` 精确匹配（支持候选列表） | `case_sensitive` / `collapse_whitespace` / `strip_punctuation` |
| `contains` | 输出包含期望片段 | `mode: all\|any` |
| `regex` | 输出匹配正则 | `pattern`、`flags` |
| `json_schema` | 输出 JSON 通过 JSON Schema 校验 | `schema` |
| `tool_call` | 检查 Transcript 中的工具调用 | `expected_tools`、`expected_arguments`、`mode: all\|any\|sequence` |
| `retrieval_hit` | 检查检索到的文档 id | `expected_doc_ids`、`threshold` |
| `numeric` | 提取数值并与期望比较 | `tolerance` |
| `outcome` | 校验 Environment 终态 Outcome | `assertions[].params`: `type: jsonpath\|json_schema\|subset` |
| `transcript` | 校验 Transcript 过程约束 | `max_turns`、`max_tool_calls`、`required_tools`、`forbidden_tools` |
| `llm_judge` | 多维度 LLM 评分（HTTP-only） | `endpoint`、`model`、`api_key`、`dimensions`、`rubric`、`scale` |

`outcome` 断言细节：

- `jsonpath`：`path` 查询 Outcome；`equals` 要求所有选中值等于期望值；`exists: true|false` 断言存在/不存在；否则要求路径存在。
- `json_schema`：对 `path`（默认 `$`）选中的所有值做 JSON Schema 校验。
- `subset`：`expected` 递归匹配选中值；对象按子集匹配，列表按无序一对一匹配（重复元素需要不同实际元素）。

`transcript` 约束：`turns` 统计 `LLM` 步骤，工具调用统计 `TOOL` 步骤；`required_tools` 要求存在成功（无 error）调用；`forbidden_tools` 任何调用（含失败调用）都会失败。

### Reference solution 数据格式

数据集每行可带 `reference_solution`：

```json
{
  "id": "act-create-001",
  "input": "创建活动...",
  "expected": ["活动名", "开始时间", "结束时间"],
  "reference_solution": {
    "output": "创建成功",
    "transcript": {
      "steps": [
        {"step_id": "llm-1", "kind": "LLM", "name": "chat", "output": "创建成功"},
        {"step_id": "tool-1", "kind": "TOOL", "name": "create_activity"}
      ],
      "final_answer": "创建成功"
    },
    "outcome": {"status": "completed", "result": {"count": 1, "items": [{"id": 1}]}}
  }
}
```

`validate-suite` 使用与正式运行相同的 Grader/Assertion 与 scoring 引擎，但不会创建 AgentHarness 或 Environment。任意 Assertion 失败退出 `1`；缺失 `reference_solution` 默认标记 `skipped` 并退出 `0`；`--require-all` 下缺失参考解退出 `1`。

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

- `runs`：运行配置、summary（含 suite kind、pass@k/pass^k、alerts）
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

**API Key 归属**：规则 Grader / `outcome` / `transcript` / `validate-suite` 不调用 LLM；live eval 中的 LLM 请求由 act-agent 发起，使用 act-agent 的 `ACT_AGENT_LLM_API_KEY`（`act-agent/.env` 或进程环境）。xie-ai-eval 自身仅 `llm_judge` 会调用 LLM：优先 `params.api_key`（字面量 / 环境变量名 / `${VAR}`），否则回退 `XIE_EVAL_KEY`（项目根目录 `.env` 或进程环境变量）。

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
EvalPlatform ──► EvaluationSuiteConfig / DatasetLoader
      │
      ▼
ExecutionEngine ──► Task × Trial 调度 / Shards / Retry / Timeout / Budget
      │                  │
      │                  ├── Environment（prepare / reset / observe_outcome / cleanup）
      │                  └── AgentHarness（otel / http）──► Transcript + Outcome
      ▼
Graders（规则 / outcome / transcript / llm_judge）
      │   GraderResult + AssertionResult
      ▼
Scoring / pass@k / pass^k / Alerts
      │
      ├──► PostgreSQLStore（runs / trials / trial_graders / trial_hitl）
      └──► Reporting（Markdown / HTML / CSV / Badcases / Compare）
```

场景目录（示例数据集、评测套件配置与触发驱动）：

```text
scenarios/
└── act_agent/
    ├── suites/         # act_agent_otel.yaml / act_agent_live.yaml
    ├── datasets/       # act_agent_activity.jsonl
    └── drivers/        # act_agent_live_driver.py / act_agent_trace_sender.py
```

测试目录与被测包结构对齐：

```text
tests/
├── agent_harness/  application/  config/  datasets/  environments/
├── execution/      graders/      otlp/    reporting/ storage/
├── test_hitl.py    test_logging_setup.py  test_redaction.py
├── conftest.py     support.py
```

```text
src/com/ai/eval/
├── api.py
├── domain/
│   ├── task.py                  # Task（含 reference_solution）
│   ├── trace.py                 # Transcript / AgentRunResult
│   ├── evaluation.py            # GraderResult / AssertionResult / TrialResult
│   ├── run.py                   # EvaluationRun / RunSummary / Alert
│   └── status.py                # RunStatus / TrialStatus / SuiteKind
├── config/                      # EvaluationSuiteConfig、loader、redaction
├── datasets/                    # 数据集加载与指纹
├── agent_harness/               # AgentHarness、Otel/Http 实现、trial 上下文
├── environments/                # Environment 协议、noop、注册表、上下文
├── graders/
│   ├── rules/                   # text / structured / outcome / transcript
│   ├── judge.py                 # LLM Judge
│   ├── jsonpath.py              # 轻量 JSONPath
│   ├── scoring.py               # 断言聚合、Task scoring
│   └── resolution.py            # Task 级 metadata.graders 解析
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

覆盖领域模型、配置校验与兼容别名、数据集加载、规则 / outcome / transcript / LLM Judge Grader、断言聚合与 scoring、Multi-Trial 与 pass@k/pass^k、Environment 生命周期与 Outcome、reference solution 与 `validate-suite`、OTLP trial_id 关联、HITL 链、PostgreSQL 持久化、报告 / CSV / badcases / compare。存储测试使用 `XIE_EVAL_TEST_DATABASE_URL`（默认 `xie_eval` 库），不可达时自动跳过。

---

## 范围边界

已落地：上述 Task/Trial/Grader/Assertion/Environment/Outcome/Reference solution/Suite kind、OTel/HTTP 接入、标准 OTLP/HTTP 接收、HITL、PostgreSQL、报告与 A/B compare、坏 case 导出、CI 退出码。

暂未落地：`deterministic_tests` / `static_analysis` Grader、人工标注工作流、分布式 worker、Web UI、多 dataset suite 组合。
