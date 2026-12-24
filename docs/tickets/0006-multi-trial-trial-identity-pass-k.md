> GitHub Issue: [#6](https://github.com/bingfengxie/xie-ai-eval/issues/6)
> Status: Done — implemented and merged in M1.

# Multi-Trial execution, Trial identity and persistence, pass@k / pass^k

## Parent

- #1

## What to build

执行单元从 Task 扩展为 Task × Trial：支持 `trials` 配置与 Task 级覆盖；同一 Task 的 Trial 默认串行、不同 Task 按现有并发、`concurrency.parallel_trials` 可显式开启同 Task 并发；基础设施 retry 仍属于单 Trial 且不增加 Trial 数；引入 `trial_id = task_id#trial-k`、`task_id`、`trial_index`；持久化模型与数据库迁移/重建为 trials / trial_graders / trial_hitl 并以 `(run_id, task_id, trial_index)` 为键；自动计算 k=1..N 的 pass@k / pass^k、Task 通过率与 insufficient_trials，支持 `report.pass_k` 过滤展示；更新 summary、progress、报告产物、trials.csv 与 badcases.jsonl。

## Acceptance criteria

- [x] `trials: N` 与 Task 级覆盖生效；同 Task 默认串行，`parallel_trials` 生效；retry 不产生新 Trial
- [x] Trial 身份 `trial_id` / `task_id` / `trial_index` 贯穿模型、存储、进度与产物
- [x] 数据库表与主键迁移为 Trial 语义，旧数据按迁移或清理策略处理且不丢数据库
- [x] 自动计算 1..N 的 pass@k / pass^k 与 insufficient_trials，Task 仅在全部 Trial 通过时通过
- [x] summary、report.md/html、trials.csv、badcases.jsonl（含 task_id / trial_index）输出新指标与明细
- [x] 通过主接缝与纯计算接缝测试覆盖多 Trial、并发策略、指标与迁移行为
