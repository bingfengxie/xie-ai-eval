# PROTOTYPE — suite / tasks 配置形状 demo

用于确认重构后的配置文件细节，不是正式实现。

## 文件

- `suite.yaml`：新版 Evaluation suite 配置（`version`、无 `graders`、`tasks:` 引用标准 `tasks.jsonl`）。
- `tasks.jsonl`：从 `scenarios/act_agent/datasets/act_agent_activity.jsonl` 前两条 Task 迁移而来。
- `graders-examples.yaml`：启用的文章 Grader 配置示例。
- `prompts/final_answer_quality.md`：`llm_rubric` 引用的 rubric 文件示例（路径相对 `tasks.jsonl` 所在目录）。

## 当前约定

### Evaluation suite（suite.yaml）

- `name`、`description`、`version`（必填字符串；run 记录保存对应版本）。
- `kind`：单值 `capability | regression`。
- `tasks:`：`TasksConfig` 列表；只支持引用标准格式的 `tasks.jsonl`，`TasksConfig` 仅保留 `path`（移除 `field_map`、`format`、`limit`、`encoding` 等）。
- 移除 `graders`、`report.pass_k`、`tags`。
- `trials: {passK: N}`：仅 suite 级配置，N 为每个 Task 的 Trial 次数（整数 ≥ 1，默认 1）；报告只展示 k = passK 的 pass@k / pass^k。
- 其余执行配置保持：`agent_harness`、`budget`、`retries`、`concurrency`、`alerting`、`scoring`、`environment`、`output_dir`、`priority`。

### Task（标准 tasks.jsonl 行）

- 顶层字段顺序：`id`、`kinds`、`input`、`expected`、`context`（可选）、`graders`、`reference_solution`（可选）、`metadata`。
- `kinds`：必填列表，取值 `capability | regression`，可多选；加载时按 suite `kind` 过滤。
- `graders`：必填且至少 1 个；每个 Task 内联完整 Grader 配置。
- driver / 关联相关属性留在 `metadata`：`expected_tools`、`expected_arguments`、`expected_doc_ids`、`trace_id`、`session_id`、`thread_id`、`request_id`；场景注解 `category`、`purpose`、`confirmation`、`expected_activity` 也在 `metadata`。
- Task 级 `trials` 覆盖已移除；`metadata.graders` 等框架配置约定失效。
- `XIE_EVAL_TASK_METADATA` 保持不变；不新增 `XIE_EVAL_TASK_CONFIG`。

### Grader 集合（对齐文章 Task Example）

启用的 Grader 类型仅：

- `deterministic_tests`（纳入）
- `llm_rubric`
- `state_check`
- `tool_calls`
- `transcript`

暂不纳入：`static_analysis`。

舍弃的现有 Grader 类型及配置描述：`exact_match`、`contains`、`regex`、`json_schema`、`numeric`、`retrieval_hit`、`tool_call`、`outcome`、`llm_judge`。

字段样式以文章 Example 为准，包括 `required` 测试/工具清单、`rubric` + `assertions`、`expect`、`max_turns`。`llm_rubric.rubric` 路径按相对 `tasks.jsonl` 所在目录解析。

### 加载与命名

- 同一 suite 多个 tasks.jsonl 间 Task id 重复：加载失败并指出冲突 id 与来源。
- 任一 tasks.jsonl 不可读 / 格式错误：加载失败。
- 按 suite `kind` 过滤后最终 0 个 Task：加载失败并说明是 kind 过滤导致。
- `DatasetConfig` → `TasksConfig`；`datasets/` package → `tasks/`；`load_dataset` → `load_tasks`；`DatasetError` → `TasksError`；`dataset_fingerprint` → `tasks_fingerprint`。`Task` 留在 `domain/task.py`，`TasksConfig` 留在 `config/models.py`。
- `graders/resolution.py` 的 metadata 解析/覆盖逻辑移除。
- scenario 现有 9 个 Task 初始 `kinds: ["capability"]`。

## 待确认

1. 文章 Grader 的 `required` 列表与现有评分层 `GraderConfig.required: bool` 冲突：是否彻底移除 Grader 级 `required: bool`（binary scoring 即所有 Grader 全部通过）？
2. `TasksConfig` 只保留 `path`、仅支持标准 `tasks.jsonl` 是否确认？
3. `tool_calls.params` 约束（如 `"<=100"`、通配符 `"src/auth/*"`）是否确认按文章示例支持？
