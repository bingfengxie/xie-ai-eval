# xie-ai-eval

## 回复语言
所有面向用户的回复一律使用简体中文。

## 项目定位与标准（不可遗忘）
- 聚焦 7 种主流框架 Agent 的自动化评测：LangChain、LangGraph、Coze、Dify、DeerFlow 2、Pi (OpenClaw)、DeepSeek Harness。
- 遵循标准 OTel（OTLP 接入），语义模型对齐 OpenInference span kind。
- 详见 `README.md`「项目定位与接入标准」与 `docs/架构设计文档.md`。

## Agent skills

### Issue tracker

Issues live in GitHub Issues (`bingfengxie/Xie-AI-Eval`), managed via `gh`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default canonical labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: `GLOSSARY.md` at repo root and architecture decisions in `docs/架构设计文档.md`. See `docs/agents/domain.md`.
