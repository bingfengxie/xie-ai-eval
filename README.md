# xie-ai-eval

xie-ai-eval 是一个面向 AI Agent 的**服务化评测平台**：以单个 FastAPI 进程提供 Web 页面、REST API、OTLP/HTTP 数据接收、act-agent HTTP 调用线程池与定时状态机，使用 PostgreSQL 作为唯一状态源。

核心流程：**构建被测系统 / Task / Suite → 发起 Suite 测试 → 接收 OTel 数据 → 定时评测 → Web 报告展示**。

> 完整架构与实现说明（数据表、核心流程、状态机、评测规则、日志规范）见 [docs/架构设计文档.md](docs/架构设计文档.md)，领域术语见 [GLOSSARY.md](GLOSSARY.md)。

## 项目定位与接入标准

这两点是平台的起点与长期约束：

- **平台定位**：聚焦 **7 种主流框架 Agent 的自动化评测**。目标框架：**LangChain、LangGraph、Coze、Dify、DeerFlow 2、Pi (OpenClaw)、DeepSeek Harness**。
- **遵循标准**：全平台遵循标准 **OTel（OpenTelemetry）**，通过 OTLP/HTTP（`/v1/traces`、`/otel/v1/traces`）接收 trace；语义模型采用 AI Agent 领域的 OTel 语义约定 **OpenInference**（span kind：`LLM` / `TOOL` / `RETRIEVER` / `AGENT` / `CHAIN` / `EMBEDDING` / `RERANKER` / `GUARDRAIL` / `EVALUATOR` / `PROMPT`），`Transcript` / `TranscriptStep` 与之对齐。

接入策略：不为每个框架编写专用适配器，只保留两种接入方式——OTLP 直连（Agent 原生/插件上报 OTel trace）与 HTTP API 调用（配合 OTLP 上报 trace）。当前已落地的被测系统接入示例为 act-agent（HTTP 调用 + OTLP 上报）。

## 特性

- **无 CLI、纯 Web/API**：所有操作在 FastAPI Web 系统内完成，无登录鉴权（内网内部服务）。
- **被测系统管理**：`target_system` 维护 act-agent 地址、租户、账号、密码（支持 `${ENV}`，接口/页面掩码返回）与超时；停用后禁止发起新 run，历史数据与自然数据不受影响。
- **全局任务库**：Task JSON 支持 `id` / `kinds` / `input` / `confirmation` / `graders`，可附带 rubric 文档与 Python 测试脚本；支持 JSON / zip 批量上传（整批校验）、编辑、导出、删除。
- **Suite 管理**：选择 Task、配置 `kind` / `pass_k` / 时间窗口 `N`、`M`；发起 run 时生成完整快照，后续编辑/删除不影响历史 run。
- **异步调用**：服务级线程池按 Trial 调用 act-agent（登录 → 创建会话 → SSE 消息 → 按 `confirmation` 顺序 `/resume`），调用结果异步写回 Trial。
- **OTLP 分流**：`/v1/traces` 与 `/otel/v1/traces` 接收 protobuf / JSON；带 `xie_eval.trial_id` 的 trace 写入 suite 表并按 `run_trials.id` 关联，其余按 `service.name == target_system.code` 写入自然数据表；未命中丢弃并记 warning（HTTP 200）。
- **六个 Grader**：`tool_calls`、`llm_rubric`、`response_check`、`state_check`、`transcript`、`deterministic_tests`；统一的值匹配规则（简单 JSONPath + 类型推断 / 显式 op）。
- **状态机 + 4 个定时任务**：`init / processing / completed` 与 `init / updated / completed / timeout_failed / hitl_pending / hitl_timeout`，支持迟到调用结果回写、HITL 挂起与超时、手动刷新重评。
- **实时报告**：Web 页面展示 pass@k / pass^k、各 Grader 通过率与均分、Trial 列表与详情（输出、Grader 断言、Transcript）。
- **自然数据转 Task**：自然 trace 详情可提取首个用户输入与参考最终输出（只读），人工补全后保存到任务库。
- **日志与告警**：`logs/xie-eval.log` 按天滚动、最多保留 14 天；核心业务操作记 `INFO`，拒绝与外部失败记 `WARNING`，系统告警（`ALARM`）与未捕获异常记 `ERROR`。

## 快速开始

要求：Python >= 3.10、[uv](https://docs.astral.sh/uv/)、PostgreSQL（默认本机 `127.0.0.1:5432`）。

```bash
# 1. 安装依赖
uv sync --extra dev

# 2. 数据库连接（默认 postgresql://act:act@127.0.0.1:5432/xie_eval）
export XIE_EVAL_DATABASE_URL=postgresql://act:act@127.0.0.1:5432/xie_eval

# 3. 首次初始化数据库（用户显式开关；也可用 XIE_EVAL_DB_INIT_ENABLED=1 首次启动时建表）
make init-db

# 4. 启动服务（单进程，启动 4 个定时任务与调用线程池）
uv run uvicorn com.ai.eval.web.app:app --host 127.0.0.1 --port 8000

# 5. 浏览器访问
#    http://127.0.0.1:8000/runs
```

> 数据库初始化规则：
> - 仅首次启动（12 张表尚不存在）且用户开关 `XIE_EVAL_DB_INIT_ENABLED=1`（或执行 `make init-db`）时建表；
> - 表已存在时任何启动都不再执行 DDL，重启不会丢数据；
> - 未初始化且开关为 `0` 时服务拒绝启动并提示初始化方式；
> - 本地开发如需重建 schema（删除并重建 12 张表，不保留数据）：`make reset-db`（等价 `init_database(rebuild=True)`）。

### 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `XIE_EVAL_DATABASE_URL` | `postgresql://act:act@127.0.0.1:5432/xie_eval` | PostgreSQL 连接串（也接受 `DATABASE_URL`） |
| `XIE_EVAL_HOST` / `XIE_EVAL_PORT` | `127.0.0.1` / `8000` | 服务地址（`Settings` 默认值） |
| `XIE_EVAL_INVOKE_WORKERS` | `8` | act-agent HTTP 调用线程池大小 |
| `XIE_EVAL_DETERMINISTIC_TIMEOUT_S` | `60` | `deterministic_tests` 单个脚本超时（秒） |
| `XIE_EVAL_MAX_BODY_BYTES` | `33554432` | OTLP 请求体上限 |
| `XIE_EVAL_TASK1_INTERVAL_S` | `60` | 定时任务 1 周期 |
| `XIE_EVAL_TASK2_INTERVAL_S` | `300` | 定时任务 2 周期 |
| `XIE_EVAL_TASK3_INTERVAL_S` | `60` | 定时任务 3 周期 |
| `XIE_EVAL_TASK4_INTERVAL_S` | `300` | 定时任务 4 周期 |
| `XIE_EVAL_SCHEDULER_ENABLED` | `1` | 置 `0` 关闭定时任务（测试/调试） |
| `XIE_EVAL_DB_INIT_ENABLED` | `0` | 数据库初始化开关：仅 schema 尚不存在且置 `1` 时首次启动建表；表已存在时始终跳过初始化 |
| `XIE_EVAL_LLM_API_KEY` | - | `llm_rubric` 默认 judge API Key（可放 `.env`） |
| `XIE_EVAL_LOG_LEVEL` / `XIE_EVAL_LOG_DIR` / `XIE_EVAL_LOG_BACKUP_DAYS` | `INFO` / `logs` / `14` | 日志级别 / 目录 / 按天滚动保留天数（最多 14 天） |

`.env` 文件会在包导入时自动加载（已有进程环境变量优先）。

## 页面

| 页面 | 路径 | 功能 |
| --- | --- | --- |
| 被测系统管理 | `/systems` | 列表 / 新建 / 编辑 / 启用停用 |
| Task 管理 | `/tasks` | 列表 / 上传 JSON+附件 / zip / 编辑 / 导出 JSON 或 ZIP / 删除 / 从自然数据预填 |
| Suite 管理 | `/suites` | 列表 / 新建 / 编辑 / 删除（选择 Task） |
| Run | `/runs` | 发起 run / 列表筛选 / 报告页 / 手动刷新 |
| Trial 详情 | `/runs/{run_id}/trials/{trial_id}` | 最终输出、Grader 明细、Transcript |
| 自然数据 | `/natural`、`/natural/{id}` | 列表、Trace/Span 详情、转为测试 Task |

## REST API

| 资源 | 端点 |
| --- | --- |
| 健康检查 | `GET /healthz` |
| 被测系统 | `GET /api/target-systems`、`POST /api/target-systems`、`GET/PUT /api/target-systems/{id}` |
| Suite | `GET /api/suites`、`POST /api/suites`、`GET/PUT/DELETE /api/suites/{id}` |
| Task | `GET /api/tasks?system_code=`、`POST /api/tasks/upload`（multipart：`system_code` + `files` + 可选 `attachments`）、`GET/PUT/DELETE /api/tasks/{task_id}?system_code=`、`GET /api/tasks/export?system_code=&ids=&format=json\|zip` |
| Run | `POST /api/runs`（`{suite_id}`）、`GET /api/runs`、`GET /api/runs/{id}`（含报告聚合数据）、`GET /api/runs/{id}/trials`、`GET /api/runs/{id}/trials/{trial_id}`、`POST /api/runs/{id}/refresh` |
| 自然数据 | `GET /api/natural-traces`、`GET /api/natural-traces/{id}`、`GET /api/natural-traces/{id}/task-prefill` |
| OTLP 接收 | `POST /v1/traces`、`POST /otel/v1/traces` |

## 运行机制

### 状态机与定时任务

- **Trial 完成状态**：`completed`、`timeout_failed`、`hitl_pending`、`hitl_timeout`。
- **Run**：任一 Trial 为 `updated` → `processing`；全部 Trial 为完成状态 → `completed`。
- **任务 1（1 分钟）**：`init` 且落库超过 N 分钟 → `processing`。
- **任务 2（5 分钟）**：完成时间 N~M 分钟内且出现新 span 的 Trial → `updated`、run → `processing`。
- **任务 3（1 分钟）**：处理 `processing` run 下 `init/updated` 的 Trial：`pending` → `timeout_failed`；`hitl_pending` → `hitl_pending`；其余构建 Transcript、执行全部 Grader、写入 `run_trial_grader` 并计算 `passed/score` → `completed`；全部完成则 run → `completed`。
- **任务 4（5 分钟）**：落库超过 M 分钟仍 `hitl_pending` → `hitl_timeout`。
- **手动刷新**：`run_record.state → processing`，该 run 全部 Trial → `updated`，由任务 3 重新评测（不重新调用 agent）。

### act-agent 调用

`invoke/client.py` 对每个 Trial 执行：

1. `POST {base_url}/v1/auth/login`
2. `POST {base_url}/v1/sessions`
3. `POST {base_url}/v1/sessions/{id}/messages`（`X-Xie-Eval-Trial-Id: {trial_id}`，SSE 解析 `start/token/message/done/interrupt/error`）
4. 遇到 interrupt 且 `confirmation` 有对应轮次文案 → `POST /v1/sessions/{id}/resume`，超出列表或未配置 → `invoke_status = hitl_pending` 并保留 session；正常结束调用 `DELETE /v1/sessions/{id}`

任务输入与 `confirmation` 在调用前替换 `{{run_id}}` / `{{task_id}}` / `{{trial_id}}`。

### 统一值匹配

`tool_calls.params`、`response_check.checks`、`state_check.checks` 共用 `core/matching.py`：
简单 JSONPath（`$.a.b[0].c`）+ `{path, value, op?}`；`op` 缺省按 `value` 类型推断（bool 精确相等、数字数值相等、比较符字符串数值比较、其他字符串 `re.fullmatch` 正则、数组无序一一包含、对象递归子集）；显式 op 支持 `eq/ne/gt/gte/lt/lte/regex/contains/exists/in`。

### 示例数据上传

- `docs/task-demo/`：包含全部 6 种 Grader 完整属性的 Task Demo（`tasks.json` + rubric/测试脚本附件 + 属性参考 `README.md`），手写业务 Task 时可直接参考。
- `scenarios/act_agent/tasks/act_agent_activity_simple_part1.json` 为 act-agent 业务 Task JSON 示例；`scenarios/act_agent/prompts/final_answer_quality.md` 为对应 rubric 附件。上传时设置附件相对路径为 `prompts/final_answer_quality.md`（可打 zip 或将文件名包含目录一并上传）。

## 目录结构

```text
src/com/ai/eval/
├── core/        # settings、schema、db、统一匹配、Task/Grader 校验、模板/环境变量
├── suite/       # 被测系统、Suite、全局任务库 service
├── run/         # run 创建与快照、查询、实时报告聚合、手动刷新
├── invoke/      # act-agent HTTP 客户端与线程池结果回写
├── ingest/      # OTLP 解码分流、suite/自然数据分表落库、自然数据查询与预填
├── evaluation/  # Transcript 构建、六个 Grader、计分、Trial 评测
├── scheduler/   # 4 个定时单线程任务循环
├── web/         # FastAPI 装配、REST API、OTLP 路由、Jinja2 模板与静态资源
├── domain/      # Transcript / span 模型与状态枚举
├── llm/         # 共享 OpenAI 兼容 LLM 配置
├── otlp/        # OTLP protobuf/JSON 解码与响应编码
└── logging_setup.py / redaction.py / env.py / errors.py
```

## 测试

```bash
uv run python -m pytest -q
```

测试覆盖统一值匹配、Task/Scoring 校验、六个 Grader（含 mock judge / HTTP / DB / 子进程脚本）、OTLP 分流与 upsert、act-agent 调用 mock、状态机 4 个定时任务与手动刷新、FastAPI API 与页面冒烟、数据库触发器与唯一约束。PostgreSQL 不可用时数据库相关测试自动 skip；测试使用独立的测试库（不会触碰业务库 `xie_eval`）：连接串解析顺序为 `XIE_EVAL_TEST_DATABASE_URL` > 由 `XIE_EVAL_DATABASE_URL`/`DATABASE_URL`/默认连接串派生的 `<dbname>_test`（即默认 `xie_eval_test`）。

## 本期范围外

- 任何 CLI 命令与文件报告（Markdown/HTML/CSV/compare/badcases/告警）。
- 多角色进程 / 消息队列 / 多实例部署 / 登录鉴权。
- 自然数据的直接自动评测（仅支持转为测试 Task）。
- 指标体系体系化（多 run、跨 run 趋势），预计下一期完善。
- 旧数据库 schema 兼容与历史数据迁移。
