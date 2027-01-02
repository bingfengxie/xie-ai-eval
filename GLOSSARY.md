# xie-ai-eval

The evaluation harness for AI agents: it runs tasks against an agent harness, records transcripts and outcomes, grades results, and aggregates metrics.

## Language

**Task**:
A single test case with defined inputs and success criteria.
_Avoid_: Sample, EvalSample, problem

**Trial**:
One independent attempt at a Task, starting from a clean environment.
_Avoid_: Attempt, retry, run

**Grader**:
Logic that scores one aspect of a Trial; it contains one or more Assertions.
_Avoid_: Evaluator, metric

**Assertion**:
A single check inside a Grader, with its own pass/fail verdict and optional partial credit.
_Avoid_: Check, test

**Transcript**:
The complete record of a Trial: outputs, tool calls, reasoning, intermediate results and interactions. (Alias: `Trace`)
_Avoid_: Trajectory, log, conversation

**Outcome**:
The final state of the Environment at the end of a Trial, independent of what the agent claims in its answer.
_Avoid_: Final answer, output, result text

**Environment**:
The system the agent acts on and the place where Outcome is observed.
_Avoid_: Sandbox, world

**Reference solution**:
A known working solution for a Task that passes every Grader; it proves the Task is solvable and the Graders are configured correctly.
_Avoid_: Golden answer, expected output

**Evaluation harness**:
The infrastructure that runs evals end-to-end: supplies instructions and tools, runs Tasks concurrently, records Trials, grades results and aggregates metrics. This project is an Evaluation harness.
_Avoid_: Platform, framework

**Agent harness**:
The system under test that enables a model to act as an agent by processing inputs, orchestrating tool calls and returning results. An Evaluation harness evaluates an Agent harness and its model together.
_Avoid_: Scaffold, agent framework, target

**Evaluation suite**:
A collection of Tasks sharing a broad goal that measures specific capabilities or behaviors.
_Avoid_: TaskConfig, dataset, benchmark

**Capability eval**:
An Evaluation suite asking what an Agent harness can do well; it is expected to start at a low pass rate and improve over time.
_Avoid_: Quality eval, benchmark

**Regression eval**:
An Evaluation suite asking whether the Agent harness still handles everything it used to; it is expected to pass at or near 100%.
_Avoid_: Smoke test, regression test

**pass@k**:
The probability that at least one of k Trials of a Task succeeds, averaged across Tasks.
_Avoid_: Success rate

**pass^k**:
The probability that all k Trials of a Task succeed, averaged across Tasks.
_Avoid_: Reliability score

**OpenInference**:
OpenTelemetry semantic conventions for AI applications; defines span kinds (`LLM`, `TOOL`, `RETRIEVER`, `AGENT`, `CHAIN`, `EMBEDDING`, `RERANKER`, `GUARDRAIL`, `EVALUATOR`, `PROMPT`). Transcript and TranscriptStep align with these span kinds.
_Avoid_: custom span schema
