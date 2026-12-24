> GitHub Issue: [#3](https://github.com/bingfengxie/xie-ai-eval/issues/3)
> Status: Done — implemented and merged in M1.

# Prefactor: migrate all call sites to canonical terminology

## Parent

- #1

## What to build

将执行引擎、AgentHarness/target、Grader、OTLP、平台应用层、存储、报告、CLI、示例与测试全部迁移到规范术语；迁移期间旧 Python 别名继续存在以保证可回滚，现有行为与测试保持绿。

## Acceptance criteria

- [x] 所有运行时代码、报告、CLI、示例与测试使用 Task/Trial/Transcript/Grader/EvaluationSuite/AgentHarness/EvaluationRun 术语
- [x] 旧 Python 类名别名仍保留且无运行时回归
- [x] 全量测试通过，无行为变化（除术语命名外）
