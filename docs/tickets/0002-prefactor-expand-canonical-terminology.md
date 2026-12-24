> GitHub Issue: [#2](https://github.com/bingfengxie/xie-ai-eval/issues/2)
> Status: Done — implemented and merged in M1.

# Prefactor: expand canonical domain terminology with compatibility aliases

## Parent

- #1

## What to build

在现有行为完全不变的前提下，引入规范领域术语类型与旧 YAML 配置兼容别名：Task、Transcript、GraderConfig、GraderResult、EvaluationSuiteConfig、AgentHarness、EvaluationRun 等规范类型成为主要定义，旧 Python 类名保留为临时兼容别名；YAML 同时接受 `graders` 与旧 `evaluators`、`per_trial_timeout_s` 与旧 `per_sample_timeout_s`。

## Acceptance criteria

- [x] 规范领域/配置类型可用，旧 Python 类名仍可作为临时别名导入
- [x] YAML 配置同时接受新的规范字段和已确认兼容的旧字段，且校验行为清晰
- [x] 现有功能行为不变，现有测试全部通过
- [x] 新增测试覆盖新旧配置字段兼容性
