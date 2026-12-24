> GitHub Issue: [#7](https://github.com/bingfengxie/xie-ai-eval/issues/7)
> Status: Done — implemented and merged in M1.

# OTLP trial correlation protocol rename and act-agent sync

## Parent

- #1

## What to build

将 OTLP 关联协议彻底从 sample 切换为 trial：驱动只写 `XIE_EVAL_TRIAL_ID`、`XIE_EVAL_TASK_ID`、`XIE_EVAL_TRIAL_INDEX`（移除 `XIE_EVAL_SAMPLE_ID`）；发送 `X-Xie-Eval-Trial-Id`；act-agent 映射为 span 属性 `xie_eval.trial_id`；correlation 配置使用 `trial_id_attribute`（默认 `xie_eval.trial_id`），trace claim 字段改为 `claimed_trial_id`；读取端不再兼容 `xie_eval.sample_id`。同步修改 act-agent 项目，并保持 HITL preview/resume trace 链与 live eval 正常。

## Acceptance criteria

- [x] 驱动环境变量、header、span 属性、correlation 配置、claim 字段全部使用 trial 语义，无 sample_id 残留
- [x] act-agent 完成 header / metadata / span 属性改名，采样 ID 注入链路有单测覆盖
- [x] 同一 Task 多个 Trial 的 OTLP trace 精确关联、互不串扰；旧 `xie_eval.sample_id` 不再匹配
- [x] HITL preview/resume 多轮链路与真实 live eval 仍可运行
