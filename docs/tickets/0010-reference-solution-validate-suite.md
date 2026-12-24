> GitHub Issue: [#10](https://github.com/bingfengxie/xie-ai-eval/issues/10)
> Status: Done — implemented and merged in M1.

# Reference solution and validate-suite CLI

## Parent

- #1

## What to build

Task 支持可选 `reference_solution`（可包含 output / transcript / outcome 等 Grader 可用数据）；平台提供 validate-suite 能力与 `xie-eval validate-suite -c <suite.yaml>` CLI：不启动 AgentHarness 或 Environment，仅使用与正式评测相同的 Grader/Assertion 引擎校验参考解；任意 assertion 失败退出 1；缺失 reference_solution 默认 skipped 且退出 0；`--require-all` 下缺失参考解退出 1；输出逐 Task 的 Grader/Assertion 结果与原因；普通运行不执行 reference_solution，并标注未验证 Task。

## Acceptance criteria

- [x] Task 支持 reference_solution 并可被所有 Grader 消费
- [x] `validate-suite` 不启动 AgentHarness/Environment，使用同一评分引擎校验参考解
- [x] 退出码规则与 `--require-all` 行为符合 spec，输出逐 Task 的 Grader/Assertion 结果
- [x] 普通评测运行不执行 reference_solution，报告标注未验证 Task
- [x] 通过主接缝测试覆盖全过、失败、缺失与 `--require-all` 场景
