> GitHub Issue: [#5](https://github.com/bingfengxie/xie-ai-eval/issues/5)
> Status: Done — implemented and merged in M1.

# Grader / Assertion model and binary / weighted / hybrid scoring

## Parent

- #1

## What to build

将评分模型升级为 Grader + Assertion，并支持 Task 级 scoring 模式。每个 Grader 输出包含 AssertionResult 的 GraderResult；支持 `all/any/weighted/mean` 断言聚合；Task 支持 `binary/weighted/hybrid` 三种 scoring（weighted/hybrid 必须显式提供 threshold）；现有规则 Grader 与 `llm_judge` 均产生 Assertions（llm_judge 每个维度一个 Assertion）；Task 可通过 `metadata.graders` 引用 Suite 级 Grader 或内联定义并覆盖同名 Grader；报告与 badcase 展示 Assertion 明细；旧 `evaluators` 配置保持 binary 语义。

## Acceptance criteria

- [x] GraderConfig 支持 assertions / assertion_mode / weight / threshold，GraderResult 包含 AssertionResult 列表
- [x] 断言聚合支持 all / any / weighted / mean，并有纯函数单测
- [x] Task scoring 支持 binary / weighted / hybrid；weighted/hybrid 缺少 threshold 时配置校验失败
- [x] 现有全部规则 Grader 与 llm_judge 输出 Assertions，旧 `evaluators` 配置行为保持 binary 兼容
- [x] Task 级 `metadata.graders` 引用、内联定义与同名覆盖生效
- [x] 报告、summary、badcase 展示 Assertion 结果；通过主接缝与纯计算接缝测试
