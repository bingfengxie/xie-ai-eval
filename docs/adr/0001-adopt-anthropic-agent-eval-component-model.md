# Adopt the Anthropic agent-eval component model in place

## Status

Accepted — implemented in M1 (tickets #2–#12).

We align xie-ai-eval with the component model from Anthropic's "Demystifying evals for AI agents" (Task, Trial, Grader/Assertion, Transcript, Outcome, Environment, Reference solution, Evaluation harness, Agent harness, Evaluation suite) by evolving the existing platform rather than rewriting it, renaming domain classes to the canonical terms and introducing Environment as a first-class pluggable interface.

## Consequences

- Existing OTel/HTTP integration, PostgreSQL storage, HITL and reporting stay in place.
- Configs use canonical fields (`graders`, `agent_harness`, `per_trial_timeout_s`).
- Environment starts as an optional interface so existing targets keep working without implementing it.

## Addendum (tickets #13–#15)

The configuration shape evolved after this ADR was written; the decisions above are kept as the historical record, while current config is documented in the README and `docs/技术方案设计文档.md`:

- The suite config now requires a non-empty string `version`, references one or more standard `tasks.jsonl` / `tasks.json` files via `tasks:` (each entry only `path`), and no longer has suite-level `graders`, `tags`, `dataset` or `report.pass_k`.
- Trial count and the reporting k are a single suite-level `trials: {passK: N}`.
- Tasks declare `kinds` (`capability` / `regression`) and own their inline `graders`; the production Grader set is `tool_calls`, `state_check`, `llm_rubric`, `transcript`, `deterministic_tests` (`static_analysis` deferred).
- The `datasets/` package was renamed to `tasks/` (`TasksConfig`, `load_tasks`, `TasksError`, `tasks_fingerprint`).
