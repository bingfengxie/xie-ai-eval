# Adopt the Anthropic agent-eval component model in place

## Status

Accepted — implemented in M1 (tickets #2–#12).

We align xie-ai-eval with the component model from Anthropic's "Demystifying evals for AI agents" (Task, Trial, Grader/Assertion, Transcript, Outcome, Environment, Reference solution, Evaluation harness, Agent harness, Evaluation suite) by evolving the existing platform rather than rewriting it, renaming domain classes to the canonical terms and introducing Environment as a first-class pluggable interface.

## Consequences

- Existing OTel/HTTP integration, PostgreSQL storage, HITL and reporting stay in place.
- Configs use canonical fields (`graders`, `agent_harness`, `per_trial_timeout_s`).
- Environment starts as an optional interface so existing targets keep working without implementing it.
