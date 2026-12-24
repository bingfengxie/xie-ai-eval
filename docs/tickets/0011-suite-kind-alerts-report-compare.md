> GitHub Issue: [#11](https://github.com/bingfengxie/xie-ai-eval/issues/11)
> Status: Done — implemented and merged in M1.

# Suite kind, capability/regression alert defaults, report and compare upgrades

## Parent

- #1

## What to build

Support `kind: capability | regression` on Evaluation suites：报告标注 kind；regression 未显式配置 alert thresholds 时默认对 `overall_pass_rate` 使用阈值 1.0，capability 默认不自动告警；`compare` 按 task_id 对齐并对比 pass@k / pass^k 与单 Trial 通过率；完善 summary、Markdown/HTML 报告与 CSV 对新指标与 Suite kind 的展示。

## Acceptance criteria

- [x] Suite 支持 `kind` 配置与校验，报告与 summary 标注 kind
- [x] regression 默认 `overall_pass_rate=1.0` 告警（未显式配置 thresholds 时），capability 无默认告警
- [x] `compare` 按 task_id 对齐，展示 pass@k/pass^k 与单 Trial 通过率差异
- [x] 报告、HTML、CSV 完整呈现新 summary 指标；主接缝测试覆盖告警与 compare 行为
