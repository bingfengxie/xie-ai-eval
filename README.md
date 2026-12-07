# xie-ai-eval

一个可运行、可复现、可扩展的**企业级 AI 评估平台 MVP**。围绕 OpenCompass 的模块化解耦思路，把评测拆成五层：配置管理、任务调度、执行单元、评测器引擎、结果与报告。

- **一套配置描述一次实验**：数据集、被测对象、评测器、并发、预算、告警全部落在 YAML 里。
- **完整执行 Trace**：模型调用、工具调用、RAG 检索、耗时、Token、成本逐步记录。
- **三类评测器**：规则指标（Exact / Contains / Regex / JSON Schema / Tool Call / Retrieval Hit / Numeric）、嵌入相似度、LLM Judge 多维打分。
- **A/B 对比**：基线 vs 候选，自动列出进步、退化、新增、移除样本，并生成 HTML 对比看板。
- **坏 case 闭环**：一键导出可回归 JSONL，报告含失败样本与 Trace。
- **成本与稳定性**：分片并发、优先级队列、重试退避、单样本超时、Token / 成本 / 墙钟预算熔断、阈值告警。
- **离线可测**：内置确定性 ReAct Agent、RAG 与 Mock 模型，`pytest` 122 个用例无需 API Key、无需网络。

> 详细设计见 [docs/技术方案设计文档.md](docs/技术方案设计文档.md)。

---

## 快速开始

要求：Python >= 3.10、[uv](https://docs.astral.sh/uv/)。

```bash
# 1. 安装依赖（含测试依赖）
uv sync --extra dev

# 2. 运行测试
uv run python -m pytest

# 3. 一条命令跑完离线 Demo（基线、候选、RAG、A/B 对比）
uv run xie-eval demo --workdir demo-output
```

Demo 使用确定性离线模型，输出大致如下：

```text
[react-agent-baseline] 8/8 ... PASS
[react-agent-candidate] 4/8 ... PASS/FAIL
...
Run:       20261205-...-react-agent-baseline-xxxx
Status:    completed
Samples:   8/8 passed (100.00%)

Run:       20261205-...-react-agent-candidate-xxxx
Status:    completed
Samples:   4/8 passed (50.00%)
ALERT:     metric 'answer_contains' is at 50.00%, below the threshold 80.00%

A/B comparison (baseline vs candidate):
  verdict=regression improved=0 regressed=4 pass_delta=-50.00%
```

Demo 刻意让候选版本移除 `calculator` 工具，用于验证平台能稳定识别「算术能力退化、知识问答不变」的版本回归。

产物目录：

```text
demo-output/
├── eval.db                              # SQLite：runs / samples / sample_metrics
├── runs/<run_id>/
│   ├── report.md                        # 可读报告
│   ├── report.html                      # 自包含 HTML 看板
│   ├── samples.csv                      # 样本级明细
│   ├── metrics.csv                      # 指标级明细
│   └── badcases.jsonl                   # 失败样本 + Trace，可直接作为回归集
└── comparisons/<baseline>__vs__<candidate>/
    ├── comparison.md
    ├── comparison.html
    └── comparison.json
```

---

## CLI

```bash
# 运行一个或多个任务（后者的 --config 可重复）
uv run xie-eval run -c examples/configs/react_baseline.yaml

# 覆盖产物目录 / 机器可读输出 / 告警即失败（CI 门禁，退出码 3）
uv run xie-eval run -c task.yaml --output-dir artifacts --json --fail-on-alert

# 基线 vs 候选
uv run xie-eval compare <baseline_run_id> <candidate_run_id> --out-dir comparisons

# 重新生成报告
uv run xie-eval report <run_id> --formats md,html,csv

# 导出坏 case（默认只导失败样本）
uv run xie-eval badcases <run_id> -o regression.jsonl

# 查询
uv run xie-eval list-runs
uv run xie-eval show-run <run_id> --json
```

默认数据库：`.xie-eval/eval.db`，可用全局参数 `--db` 指定。

---

## 配置示例

```yaml
name: react-agent-baseline
dataset:
  path: ../datasets/agent_qa.jsonl

target:
  type: react_agent          # model | rag | react_agent
  provider: offline          # offline | fake | openai | anthropic
  name: react-agent-v1
  tools: [calculator, knowledge_search]
  max_steps: 6
  retriever:
    knowledge_base: ../knowledge/acme_kb.jsonl
    top_k: 2
  options:
    input_cost_per_1k: 0.001
    output_cost_per_1k: 0.002

evaluators:
  - type: contains
    name: answer_contains
    required: true
  - type: tool_call
    name: tool_usage
    required: true
    params: {mode: all}
  - type: llm_judge
    name: response_quality
    required: false
    weight: 0.5
    threshold: 0.6
    params:
      provider: offline
      dimensions: [accuracy, helpfulness, safety, completeness]

budget:
  max_tokens: 200000
  max_cost_usd: 1.0
  max_seconds: 120
  per_sample_timeout_s: 30

concurrency: {shards: 4, max_concurrency: 4}
retries: {max_attempts: 2, initial_backoff_s: 0.05}

alerting:
  thresholds: {answer_contains: 0.8, overall_pass_rate: 0.8}
  webhook_url: https://example.com/hooks/eval
```

配置支持 `${ENV_VAR}` / `${ENV_VAR:-default}` 环境变量替换、相对路径解析、未知字段拒绝，以及持久化时对 `api_key/secret/password/token` 的自动脱敏。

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
Target (model / rag / react_agent) ──► TargetResult + Trace
      │
      ├──► EvaluatorEngine (rules / embeddings / LLM judge)
      ├──► SQLiteStore (runs / samples / sample_metrics)
      └──► Reporting (md / html / csv / badcases / compare / alerts)
```

目录结构（按职责分层，详见设计文档 2.5 节）：

```text
src/com/ai/eval/
├── __init__.py / api.py       # 版本与对外便捷 API
├── domain/                    # 领域模型（无外部依赖）
│   ├── sample.py              # EvalSample
│   ├── trace.py               # Trace / TargetResult
│   ├── evaluation.py          # MetricResult / SampleResult
│   ├── run.py                 # RunRecord / RunSummary / Alert
│   └── status.py              # 状态字面量
├── config/                    # 配置管理
│   ├── models.py              # TaskConfig 及子配置
│   ├── loader.py              # YAML/JSON、环境变量、路径解析
│   └── redaction.py           # 密钥脱敏
├── datasets/                  # 数据集加载与指纹
│   ├── loader.py
│   └── fingerprint.py
├── llm/                       # 模型接入与计量
│   ├── providers.py           # offline/fake/openai/anthropic
│   ├── usage.py               # Token/成本
│   └── offline.py             # 确定性离线模型
├── retrieval/                 # 检索基础设施
│   ├── embeddings.py          # Hashing / SentenceTransformer
│   └── knowledge.py           # 本地知识库
├── tools/                     # Agent 工具
│   ├── calculator.py          # AST 白名单安全求值
│   ├── knowledge_search.py
│   └── registry.py
├── targets/                   # 被测对象（执行单元）
│   ├── base.py / prompting.py
│   ├── model.py               # 单次模型调用
│   ├── rag.py                 # 检索增强生成
│   ├── react_agent.py         # LangChain ReAct Agent
│   └── registry.py
├── evaluators/                # 评测器引擎
│   ├── base.py / utils.py
│   ├── rules/                 # text / structured 规则
│   ├── semantic.py            # 嵌入相似度
│   ├── judge.py               # LLM Judge
│   └── registry.py
├── execution/                 # 任务执行与调度
│   ├── engine.py              # 重试/超时/Trace/评测编排
│   ├── budget.py              # Token/成本/墙钟预算
│   └── scheduler.py           # 分片/并发/优先级队列
├── reporting/                 # 聚合、报告与对比
│   ├── summary.py             # 指标聚合与告警
│   ├── markdown.py / html.py  # 渲染
│   ├── csv_export.py / badcases.py
│   ├── compare.py             # A/B 差异
│   ├── formatting.py / artifacts.py
│   └── ...
├── storage/                   # 持久化适配器
│   ├── contract.py            # RunStore 协议
│   ├── schema.py              # SQL Schema
│   └── sqlite.py              # SQLite 实现
├── application/               # 应用编排
│   ├── platform.py            # EvalPlatform
│   ├── outcome.py / run_ids.py
│   └── notifications.py       # Webhook
└── cli/                       # 命令行
    ├── main.py / parser.py
    ├── console.py
    └── commands/              # run/compare/reports/inspect/demo
```

---

## 被测 Agent

参考被测对象是一个用 LangChain 原语实现的极简 ReAct Agent：

- System prompt 明确 Thought / Action / Action Input / Final Answer 协议；
- `@tool` 装饰的 `calculator`（AST 白名单安全求值）与 `knowledge_search`；
- `BaseChatModel.ainvoke` 驱动循环，逐步记录 LLM 调用、工具入参出参、耗时；
- 最大步数保护、非法 Action / JSON / 工具异常会以 Observation 回灌给 Agent，便于自恢复。

可直接运行：

```bash
uv run python examples/simple_react_agent.py
```

接入真实模型只需改配置：

```yaml
target:
  type: react_agent
  provider: openai
  model: gpt-4.1-mini
```

```bash
uv sync --extra openai
export OPENAI_API_KEY=...
uv run xie-eval run -c your_task.yaml
```

---

## Python API

```python
import asyncio
from com.ai.eval.api import EvalPlatform, load_task_config

config = load_task_config("examples/configs/react_baseline.yaml")
with EvalPlatform(".xie-eval/eval.db") as platform:
    outcome = asyncio.run(platform.run_task(config))
    print(outcome.run.summary.pass_rate)
    print(outcome.artifacts["report_html"])
```

---

## 测试

```bash
uv run python -m pytest          # 122 passed
uv run python -m pytest -q tests/test_engine.py
```

覆盖配置校验、数据集边界、规则/语义/Judge 评测、ReAct 工具调用与异常恢复、并发与优先级、重试/超时/预算、SQLite 持久化、报告与 A/B 对比、CLI 端到端。所有用例离线运行。

---

## MVP 边界

已落地：配置、数据集、执行 Trace、规则/嵌入/Judge、分片并发、优先级队列、重试/超时/预算、SQLite、Markdown/HTML/CSV、A/B 对比、坏 case 导出、阈值告警与 CI 退出码。

暂未落地（设计文档给出扩展路径）：分布式 Spark/Celery 执行、Web UI、多租户隔离、BERTScore、PDF 报告、MCP 工具、知识库版本管理、人工标注闭环。
