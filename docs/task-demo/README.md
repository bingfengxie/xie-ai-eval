# Task Demo（六种 Grader 完整属性示例）

本目录是一个可直接上传的完整 Task 示例，覆盖全部 6 种 Grader 与所有可用属性，手写业务 Task 时可对照本文件。

```text
docs/task-demo/
├── tasks.json                     # Task JSON（上传时必须是「非空数组」）
├── prompts/final_answer_quality.md  # llm_rubric 的 rubric 附件
├── tests/test_demo_answer.py      # deterministic_tests 的测试脚本附件
└── README.md                      # 属性参考（上传时会作为普通附件保存，不影响校验）
```

## 如何上传

Web 页面 `/tasks` 上传 JSON + 附件，或打包 zip 上传（**zip 条目必须在根目录，不能多包一层目录**）：

```bash
cd docs/task-demo
zip -r ../../task-demo.zip tasks.json prompts tests
```

上传前请把 `tasks.json` 里的业务字段（`id`、`input`、工具名、URL、SQL 等）替换为实际值。

## Task 顶层字段

只允许以下 5 个字段，出现任何未知字段（如 `expected`、`context`、`metadata`）都会被整批拒绝：

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `id` | 是 | string | 同一 system 内唯一 |
| `kinds` | 是 | string[] | 非空且不重复，取值 `capability` / `regression`；Suite 只能选到 `kind` 匹配的 Task |
| `input` | 是 | string | 发给被测 Agent 的输入；支持 `{{run_id}}` `{{task_id}}` `{{trial_id}}` `{{trial_index}}` 模板 |
| `confirmation` | 否 | string \| string[] | HITL 确认文案，按 interrupt 轮次依次 `/resume` |
| `graders` | 是 | object | `{scoring, items}` |

### `graders.scoring`

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `mode` | 否 | `binary` / `weighted` / `hybrid`，默认 `hybrid` |
| `threshold` | `weighted`/`hybrid` 必填 | `[0,1]`，默认 `1.0`；`binary` 忽略该字段 |

- `binary`：忽略权重与阈值，`passed = 全部 Grader passed`，`score = 1.0 / 0.0`；
- `weighted`：`score = Σ(s_i × w_i) / Σ(w_i)`，`passed = score >= threshold`；
- `hybrid`：`passed = 全部 Grader passed AND score >= threshold`，`score` 保留加权分。

### `graders.items` 公共属性

- 每个 Task 内 `type` 必须唯一（6 种各最多一个）；
- `type` 必填，取值：`tool_calls` / `llm_rubric` / `response_check` / `state_check` / `transcript` / `deterministic_tests`；
- `weight` 可选，数字且 `> 0`，默认 `1.0`；
- **每个 Grader 除 `type` / `weight` 外只允许下表中的字段**，多写字段会被校验拒绝；
- Grader `passed` = 全部断言通过；`score` ∈ `[0,1]`（`llm_rubric` 为通过断言比例，其余为 1/0）。

## 六种 Grader 完整属性

### 1. `tool_calls` — 校验工具调用

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `required` | 是 | 非空数组，每项 `{tool, params?}` |
| `required[].tool` | 是 | 非空字符串，匹配 Transcript 中成功（`error is None`）的 `TOOL` step 名称 |
| `required[].params` | 否 | 对象；按统一匹配规则与同名成功 TOOL step 的入参匹配（需由同一个 step 整体满足） |

示例：

```json
{
  "type": "tool_calls",
  "weight": 3,
  "required": [
    {"tool": "create_big_activity_with_products",
     "params": {"name": "中秋节16", "type": 2, "budget": ">= 1000"}},
    {"tool": "query_big_activity", "params": {"name": "中秋.*"}}
  ]
}
```

### 2. `llm_rubric` — LLM Judge 评分

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `rubric` | 是 | 非空字符串；可写路径（如 `prompts/final_answer_quality.md`，此时附件中必须存在同名文件）或直接内联整段 rubric 文本 |
| `assertions` | 是 | 非空字符串数组，每条为一个评判标准，逐条由 Judge 输出 `passed`；`score = 通过数 / 总数` |
| `model` | 否 | OpenAI 兼容模型名，默认 `deepseek-flash` |
| `endpoint` | 否 | OpenAI 兼容地址，默认 `https://api.deepseek.com/v1`（会拼 `/chat/completions`） |
| `api_key` | 否 | 明文 key 或环境变量名；支持 `${ENV}` / `${ENV:-default}` 展开；缺省回退 `XIE_EVAL_LLM_API_KEY` |

示例：

```json
{
  "type": "llm_rubric",
  "weight": 2,
  "rubric": "prompts/final_answer_quality.md",
  "assertions": ["回答包含活动名称「中秋节16」", "回答包含 POI 10002 与 10001"],
  "model": "deepseek-flash",
  "endpoint": "https://api.deepseek.com/v1",
  "api_key": "${XIE_EVAL_LLM_API_KEY}"
}
```

> Judge 收到的上下文包含 Task `input`、候选最终输出、轨迹摘要（TOOL/RETRIEVER/EMBEDDING 输出）与 rubric。缺 api_key、judge 调用失败或返回非法 JSON 时全部断言判定失败（`score=0`）。

### 3. `response_check` — 校验最终输出 JSON

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `checks` | 是 | 非空数组，每项 `{path, value, op?}` |

- Agent 最终输出必须能被严格解析为 JSON 对象，否则全部断言失败（`score=0`）；
- `path`：简单 JSONPath（`$` 根、`$.a.b[0].c`），不支持通配/过滤；
- `value`：期望值；仅 `op: "exists"` 时可省略（默认 `true`）；
- `op` 可选，见「统一匹配规则」。

示例（覆盖全部 op）：

```json
{
  "type": "response_check",
  "weight": 2,
  "checks": [
    {"path": "$.code", "value": 0},
    {"path": "$.message", "op": "regex", "value": "ok|success"},
    {"path": "$.data.activity.id", "op": "exists", "value": true},
    {"path": "$.data.activity.type", "op": "eq", "value": 2},
    {"path": "$.data.activity.state", "op": "ne", "value": "deleted"},
    {"path": "$.data.activity.budget", "op": "gte", "value": 1000},
    {"path": "$.data.activity.budget", "op": "lte", "value": 1000},
    {"path": "$.data.activity.budget", "op": "gt", "value": 0},
    {"path": "$.data.activity.budget", "op": "lt", "value": 99999},
    {"path": "$.data.activity.audience_scope", "op": "in", "value": ["ALL", "NEW"]},
    {"path": "$.data.activity.name", "value": "中秋节.*"},
    {"path": "$.data.products", "op": "contains", "value": [{"poi": 10002}, {"poi": 10001}]},
    {"path": "$.data.products", "value": [{"poi": 10002}, {"poi": 10001}]},
    {"path": "$.data.discount", "value": "<= 0.7"}
  ]
}
```

### 4. `state_check` — 校验环境实际状态

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `sources` | 是 | 非空数组，每项 `{source, checks}` |
| `sources[].source` | 是 | `http` 或 `db` 数据源 |
| `sources[].checks` | 是 | 非空数组，`{path, value, op?}`，规则同统一匹配 |

`http` 数据源属性：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | `"http"` |
| `url` | 是 | 请求地址，支持模板与 `${ENV}` |
| `method` | 否 | 默认 `GET` |
| `headers` | 否 | 对象，字符串值支持模板与 `${ENV}` |
| `body` | 否 | 以 JSON body 发送 |
| `timeout_s` | 否 | 正数，默认 30 |

响应 2xx 且为 JSON 时，`checks` 的根为该 JSON；非 2xx / 非 JSON / 网络失败 → 该 source 全部断言失败。

`db` 数据源属性：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | `"db"` |
| `dsn` | 是 | PostgreSQL 连接串，支持 `${ENV}` / `${ENV:-default}` |
| `sql` | 是 | 只允许单条 `SELECT`（不能包含 `;`），支持模板与 `${ENV}` |

查询结果的 `checks` 根为 `{rows: [...], rowcount: N}`，如 `$.rows[0].name`、`$.rowcount`。

模板占位符：`{{run_id}}`、`{{task_id}}`、`{{trial_id}}`、`{{trial_index}}`；环境变量 `${NAME}` / `${NAME:-default}`（缺失且无默认值 → 该 source 全部断言失败）。

示例：

```json
{
  "type": "state_check",
  "weight": 2,
  "sources": [
    {
      "source": {
        "type": "http",
        "method": "GET",
        "url": "http://127.0.0.1:8080/api/big-activities/{{task_id}}",
        "headers": {"Authorization": "Bearer ${ACT_AGENT_TOKEN:-demo-token}"},
        "body": {"trial_id": "{{trial_id}}"},
        "timeout_s": 10
      },
      "checks": [
        {"path": "$.data.state", "op": "eq", "value": "active"},
        {"path": "$.data.products", "value": [{"poi": 10002}, {"poi": 10001}]}
      ]
    },
    {
      "source": {
        "type": "db",
        "dsn": "${ACT_AGENT_DSN:-postgresql://act:act@127.0.0.1:5432/act_agent}",
        "sql": "SELECT name, state, budget FROM big_activity WHERE trial_id = {{trial_id}} ORDER BY id DESC"
      },
      "checks": [
        {"path": "$.rowcount", "op": "gte", "value": 1},
        {"path": "$.rows[0].name", "op": "eq", "value": "中秋节16"},
        {"path": "$.rows[0].budget", "value": ">= 1000"}
      ]
    }
  ]
}
```

### 5. `transcript` — 校验 LLM 轮次

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `max_turns` | 是 | 非负整数；通过条件为 Transcript 中 `LLM` step 数量 `<= max_turns` |

```json
{"type": "transcript", "weight": 1, "max_turns": 8}
```

### 6. `deterministic_tests` — Python 确定性测试

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `required` | 是 | 非空且不重复的 `.py` 文件名数组；文件必须作为附件上传，路径需与附件名完全一致 |

执行约定：

- 每个脚本写入临时目录后由子进程 `runpy.run_path` 加载，调用 `check(context)`；
- 必须返回 `{"code": int, "msg": str}`，`code == 0` 视为通过；抛异常 / 超时 / 非法返回均失败；
- 单脚本超时默认 60s（环境变量 `XIE_EVAL_DETERMINISTIC_TIMEOUT_S`）；
- `context` 结构：
  - `task`: `{id, kinds, input, confirmation}`
  - `output`: 最终输出文本
  - `transcript`: step 数组，每项 `{step_id, parent_step_id, kind, name, input, output, duration_ms, error, prompt_tokens, completion_tokens, total_tokens, cost_usd}`
  - `trial`: `{run_id, task_id, trial_id, trial_index}`

```json
{"type": "deterministic_tests", "weight": 3, "required": ["tests/test_demo_answer.py"]}
```

## 统一匹配规则（`params` / `checks` 共用）

简单 JSONPath：`$.a.b[0].c`（`$` 为根），不支持通配符与过滤；路径不存在时只有 `op: "exists"` 可按 `value` 判定，其余一律失败。

`op` 显式写法：`eq / ne / gt / gte / lt / lte / regex / contains / exists / in`。

`op` 缺省时按 `value` 类型推断：

| `value` 类型 | 语义 |
| --- | --- |
| boolean | 精确相等（`true` 与 `1` 不混） |
| number | 数值相等（`10 == 10.0`） |
| 比较符字符串（`<=` / `<` / `>=` / `>` / `!=` / `==` + 数字） | 数值比较，实际值可为数字或数字字符串 |
| 其它字符串 | 正则 `re.fullmatch`（整串匹配） |
| 数组 | 无序一一包含（元素递归匹配） |
| 对象 | 递归子集包含（所有列出的键都存在且值匹配） |

显式 `op` 补充说明：

- `gt/gte/lt/lte`：`value` 必须是数字，实际值需可转数值；
- `regex`：实际值必须是字符串，`re.fullmatch` 整串匹配；
- `contains`：实际值为数组时判断是否包含期望元素/子序列，标量时按推断匹配；
- `exists`：判断路径是否存在，`value` 默认为 `true`；
- `in`：`value` 必须是数组，实际值为其中任一成员（不支持实际值为数组/对象）。
