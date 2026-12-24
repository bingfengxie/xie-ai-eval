> GitHub Issue: [#12](https://github.com/bingfengxie/xie-ai-eval/issues/12)
> Status: Done — implemented and merged in M1.

# Documentation sync and end-to-end live verification

## Parent

- #1

## What to build

同步更新 README、技术方案文档、GLOSSARY/ADR/spec 状态与示例配置，确保术语与配置说明一致；运行全部单测套件；使用同步修改后的 act-agent 执行一次真实 live eval（覆盖 HITL、OTLP trial 关联、Trial 结果与报告产物），验证端到端链路可用。

## Acceptance criteria

- [x] README、技术方案文档、示例配置与术语文档同步到新 Task/Trial/Grader/Environment 模型
- [x] 全量单测通过（xie-ai-eval 与 act-agent 相关测试）
- [x] 真实 live eval 跑通：OTLP trial_id 关联正确、HITL 正常、Trial 指标与报告产物完整
- [x] 除已确认的旧 YAML 字段兼容外，无 sample 命名残留
