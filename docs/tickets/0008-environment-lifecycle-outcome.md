> GitHub Issue: [#8](https://github.com/bingfengxie/xie-ai-eval/issues/8)
> Status: Done — implemented and merged in M1.

# Environment lifecycle and Outcome capture

## Parent

- #1

## What to build

引入可插拔 Environment 协议与注册表（prepare / reset / observe_outcome / cleanup），默认 noop；ExecutionEngine 统一管理每个 Trial 的 Environment 生命周期；AgentHarness 可通过执行上下文获得 Environment 句柄；Outcome 写入 TrialResult 并暴露给 Grader 上下文；Agent 执行失败时仍尝试 observe_outcome，但该 Trial 记为 error 且不按成功计分。

## Acceptance criteria

- [x] Environment 协议与注册表可用，默认 noop 保持现有 target 行为不变
- [x] ExecutionEngine 按 prepare → 每 Trial reset → AgentHarness 执行 → observe_outcome → cleanup 顺序管理生命周期
- [x] Outcome 持久化在 TrialResult 中并可供 Grader 访问；AgentHarness 可在需要时获得 Environment 句柄
- [x] 成功/失败路径均正确清理；失败时仍尝试观察 Outcome 但 Trial 状态为 error
- [x] 主接缝测试覆盖生命周期顺序、noop 默认、Outcome 采集与失败场景
