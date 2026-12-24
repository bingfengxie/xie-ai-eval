# Adopt the Anthropic agent-eval component model in place

## Status

Accepted — implemented in M1 (tickets #2–#12).

We align xie-ai-eval with the component model from Anthropic's "Demystifying evals for AI agents" (Task, Trial, Grader/Assertion, Transcript, Outcome, Environment, Reference solution, Evaluation harness, Agent harness, Evaluation suite) by evolving the existing platform rather than rewriting it, renaming domain classes to the canonical terms while keeping legacy YAML fields temporarily compatible and introducing Environment as a first-class pluggable interface.

## Consequences

- Existing OTel/HTTP integration, PostgreSQL storage, HITL and reporting stay in place.
- Legacy configuration fields remain accepted as compatibility aliases until a later cleanup.
- Environment starts as an optional interface so existing targets keep working without implementing it.
