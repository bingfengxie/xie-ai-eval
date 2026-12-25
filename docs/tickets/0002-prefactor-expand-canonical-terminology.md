> GitHub Issue: [#2](https://github.com/bingfengxie/xie-ai-eval/issues/2)
> Status: Done — implemented and merged in M1.

# Prefactor: expand canonical domain terminology

## Parent

- #1

## What to build

在现有行为完全不变的前提下，引入规范领域术语类型：Task、Transcript、GraderConfig、GraderResult、EvaluationSuiteConfig、AgentHarness、EvaluationRun 等规范类型成为主要定义；YAML 使用规范字段 `graders`、`per_trial_timeout_s`、`agent_harness`。

## Acceptance criteria

- [x] 规范领域/配置类型可用
- [x] YAML 配置使用规范字段，校验行为清晰
- [x] 现有功能行为不变，现有测试全部通过
- [x] 新增测试覆盖配置字段校验
