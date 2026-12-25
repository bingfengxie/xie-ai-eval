> GitHub Issue: [#1](https://github.com/bingfengxie/Xie-AI-Eval/issues/1)
>
> Status: Implemented in M1 (tickets #2–#12).
>
> Post-M1 cleanup: legacy YAML compatibility aliases (`evaluators` / `target` / `per_sample_timeout_s`) have been removed; only canonical config fields are accepted.

## Problem Statement

当前 xie-ai-eval 虽然能对接 OTel/HTTP Agent、接收 Trace、运行规则/LLM 评测器并生成报告，但领域模型和 harness 能力与专业 Agent Evaluation harness 仍有明显差距：

- 核心概念仍以 `sample` / `evaluator` / `attempt` 为中心，与 Agent 评测中的 Task、Trial、Grader、Assertion、Transcript、Outcome、Environment、Reference solution、Evaluation suite、Agent harness 语义不一致。
- 没有独立 Trial 概念：现有 `attempts` 是失败重试，不能用于衡量 Agent 的非确定性，也无法计算 `pass@k` / `pass^k`。
- Grader 只能输出单一数值指标，缺少 Assertion 级别的检查与部分分；Task 级通过判定只支持 `required` 全过的二元语义。
- 没有 Environment 生命周期，也没有环境终态 Outcome 校验；只能评估 Transcript / 输出，容易被 Agent 的口头结论误导。
- 没有 `reference_solution` 与可解性/Grader 自检机制。
- 没有 capability eval / regression eval 区分，也没有对应的告警语义。

## Solution

在现有 xie-ai-eval 平台上演进（不重写），按 Anthropic《Demystifying evals for AI agents》的 “Components of evaluations for agents” 补齐专业 Evaluation harness：

- 统一采用文章术语并彻底重命名领域模型、存储、关联协议、CLI 输出与报告；除旧 YAML 字段兼容外，移除 `sample` 命名。
- 执行单元从 Task 演进为 `Task × Trial`：支持每个 Task 多 Trial 独立执行，并聚合 `pass@k` / `pass^k` 与 Task 通过率。
- 将 evaluator 升级为 Grader + Assertion 模型，支持 Code-based / Model-based Grader 的断言结果、部分分，以及 binary / weighted / hybrid 三种 Task scoring 模式。
- 引入可插拔的一等 Environment 接口与 Outcome 终态记录，新增 `outcome`、`transcript` Grader。
- 支持 Task 的 `reference_solution` 与 `xie-eval validate-suite` 自检命令。
- 引入 Evaluation suite 的 `kind: capability | regression` 分类及对应告警默认行为。
- 同步改造 act-agent 的评测关联协议：使用 `X-Xie-Eval-Trial-Id` 与 `xie_eval.trial_id`，移除 `sample_id` 语义。

## User Stories

1. As an evaluation engineer, I want a Task to represent a single test case with inputs and success criteria, so that the domain language matches the agent-eval component model.
2. As an evaluation engineer, I want each attempt at a Task to be recorded as an independent Trial, so that I can measure agent behavior across repeated runs.
3. As an evaluation engineer, I want to configure `trials: N` for a suite, so that every Task runs N independent Trials without writing extra code.
4. As an evaluation engineer, I want to override the Trial count for an individual Task via Task metadata, so that unstable Tasks can run more Trials than stable ones.
5. As an evaluation engineer, I want every Trial to start from a clean Environment, so that shared state does not cause correlated failures or unfair advantages.
6. As an evaluation engineer, I want infrastructure retries to remain inside a Trial and not be counted as Trials, so that non-determinism metrics reflect agent behavior rather than transient infrastructure errors.
7. As an evaluation engineer, I want each Trial to have a stable identity `trial_id = "{task_id}#trial-{trial_index}"`, so that transcripts, HITL sessions, grader results and OTLP traces can be joined unambiguously.
8. As an evaluation engineer, I want a Task to be passed only when all of its Trials pass, so that Task-level pass rate reflects reliability.
9. As an evaluation engineer, I want the harness to automatically compute `pass@k` and `pass^k` for `k = 1..N`, so that I can distinguish "at least one success" from "consistent success".
10. As an evaluation engineer, I want `pass@k` / `pass^k` computed with the unbiased combinatorial estimator, so that results are correct even when more than k Trials are run.
11. As an evaluation engineer, I want Tasks with insufficient Trials for a given k excluded from that k's average and counted in `insufficient_trials`, so that metrics are transparent and never silently wrong.
12. As an evaluation engineer, I want to optionally limit which k values are displayed via `report.pass_k`, so that reports stay readable when N is large.
13. As a product lead, I want to mark a suite as `capability` or `regression`, so that teams know whether low pass rates are expected or a regression signal.
14. As a product lead, I want `regression` suites to default to an `overall_pass_rate` alert threshold of 1.0 when no explicit thresholds are configured, so that regressions are surfaced immediately.
15. As a product lead, I want `capability` suites not to raise default alerts, so that low initial scores are treated as a hill to climb rather than a failure.
16. As an evaluation engineer, I want `EvaluationSuiteConfig` to replace `TaskConfig` as the canonical configuration entity, so that a suite is clearly a collection of Tasks rather than a single test case.
17. As an existing user, I want legacy YAML fields such as `evaluators` to remain accepted as compatibility aliases, so that existing suite files keep working during the transition.
18. As an evaluation engineer, I want `GraderConfig` (with assertions) to replace `EvaluatorConfig`, so that grading logic is modeled as a Grader containing one or more Assertions.
19. As an evaluation engineer, I want each Grader to return a `GraderResult` containing Assertion-level results, score and pass verdict, so that I can see exactly which check failed and why.
20. As an evaluation engineer, I want multiple assertions inside a Grader to support `all`, `any`, `weighted` and `mean` aggregation, so that I can express both strict and partial-credit rubric semantics.
21. As an evaluation engineer, I want Task scoring to support `binary`, `weighted` and `hybrid` modes, so that grading can combine required checks with weighted quality scores.
22. As an evaluation engineer, I want `weighted` / `hybrid` scoring to require an explicit threshold at config validation time, so that no implicit and surprising threshold is used.
23. As an existing user, I want old `evaluators` + `required/weight/threshold` configurations to keep binary semantics, so that current behavior does not change silently.
24. As an evaluation engineer, I want `llm_judge` rubric dimensions to be emitted as individual Assertions, so that model-based grading participates in the Assertion model and partial credit.
25. As an evaluation engineer, I want an `outcome` Grader (state check) that evaluates the Environment's final state, so that grading is based on what the agent actually changed rather than what it claimed.
26. As an evaluation engineer, I want a `transcript` Grader for constraints such as max turns, max tool calls, required tools and forbidden tools, so that I can grade process characteristics without brittle exact step ordering.
27. As an evaluation engineer, I want Task-level `metadata.graders` to reference suite-level graders or define inline graders, so that individual Tasks can customize grading without duplicating suite configuration.
28. As an evaluation engineer, I want inline Task-level grader definitions to override same-named suite graders, so that overrides are deterministic and easy to reason about.
29. As an evaluation engineer, I want an `Environment` protocol with `prepare`, `reset`, `observe_outcome` and `cleanup`, so that different Agent harnesses can provide isolated environments and observable outcomes behind one interface.
30. As an evaluation engineer, I want Environment lifecycle managed by the ExecutionEngine around each Trial, so that every Agent harness gets consistent isolation and outcome capture.
31. As an evaluation engineer, I want a default `noop` Environment, so that existing OTel/HTTP targets continue to work without implementing environment support.
32. As an evaluation engineer, I want `EvalContext` / grading context to include the captured `Outcome`, so that `outcome` Graders can inspect it without reaching into harness internals.
33. As an evaluation engineer, I want a Target/AgentHarness to receive an Environment handle when it needs one, so that the agent can prepare inputs or inspect state if required.
34. As an evaluation engineer, I want a failed Trial to still attempt `observe_outcome` when the Environment is available, but be marked failed rather than scored as a passing run, so that outcomes remain inspectable without corrupting metrics.
35. As an evaluation engineer, I want each Task to accept an optional `reference_solution`, so that I can prove the Task is solvable and the Graders are configured correctly.
36. As an evaluation engineer, I want `xie-eval validate-suite -c <suite.yaml>` to run all Graders against reference solutions without launching the Agent harness or Environment, so that I can validate a suite in CI.
37. As an evaluation engineer, I want `validate-suite` to exit 1 on any assertion failure, skip Tasks without a reference solution by default, and fail missing reference solutions only with `--require-all`, so that CI usage is explicit.
38. As an evaluation engineer, I want the OTLP correlation protocol to use `trial_id`, `X-Xie-Eval-Trial-Id` and `xie_eval.trial_id` only, so that there is no lingering sample/trial ambiguity.
39. As an evaluation engineer, I want the agent driver to receive `XIE_EVAL_TRIAL_ID`, `XIE_EVAL_TASK_ID` and `XIE_EVAL_TRIAL_INDEX`, so that drivers can correlate one Trial uniquely while still knowing the Task.
40. As an evaluation engineer, I want act-agent to map `X-Xie-Eval-Trial-Id` to span attribute `xie_eval.trial_id`, so that real OTLP traces correlate to the correct Trial.
41. As an evaluation engineer, I want all `sample` naming removed from domain models, database schema, CLI output, reports, CSV and correlation configuration (except legacy YAML fields), so that terminology is consistent everywhere.
42. As an evaluation engineer, I want Trials to run serially within the same Task by default, while different Tasks run concurrently, so that shared Environments are not corrupted by concurrent Trials.
43. As an evaluation engineer, I want `concurrency.parallel_trials: true` to allow parallel Trials within a Task when the Environment supports isolation, so that performance can be optimized deliberately.
44. As an evaluation engineer, I want the persisted schema to model trials and trial-level Grader/HITL records keyed by `(run_id, task_id, trial_index)`, so that results and assertions are queryable per Trial.
45. As an evaluation engineer, I want old evaluation database data migrated when straightforward, or cleared/recreated when not, so that schema evolution is safe and the local evaluation database does not carry a confusing half-old model.
46. As an evaluation engineer, I want run summaries to include trial counts, Task pass rate, pass@k, pass^k, insufficient_trials and suite kind, so that the top-level result tells the whole reliability story.
47. As an evaluation engineer, I want CLI progress to show `task_id#trial-k`, so that long multi-Trial runs are observable.
48. As an evaluation engineer, I want `trials.csv` to be the canonical CSV artifact and `badcases.jsonl` to include task_id, trial_index and Assertion details, so that failure analysis maps cleanly back to Tasks and Trials.
49. As an evaluation engineer, I want `compare` to align runs by task_id and compare pass@k/pass^k and single-Trial pass rate, so that A/B conclusions account for non-determinism.
50. As a developer, I want automated tests through the harness public API, the OTLP correlation seam and pure scoring/metric seams, so that changes to Trial/scoring/environment behavior are verified at the right level.

## Implementation Decisions

- **Architecture**: evolve xie-ai-eval in place; retain existing OTel/HTTP ingestion, OTLP receiver, HITL support, PostgreSQL storage and reporting infrastructure. Recorded in ADR 0001.
- **Domain terms / renames** (Python API and persisted/observable names use canonical terms; no legacy Python class aliases):
  - `Task` replaces `EvalSample` (fields: id, input, expected, context, metadata, plus optional reference_solution).
  - `Trial` / `TrialResult` replaces the per-sample result model; key fields: task_id, trial_index, trial_id, status, transcript, outcome, output, error, attempts, latency, tokens, cost, HITL info/chain, graders, passed, score.
  - `Transcript` replaces `TargetTrace`; `TranscriptStep` replaces `TraceStep` where exposed as domain concept (OTLP raw span terminology may remain).
  - `GraderConfig` / `Grader` / `GraderResult` replace evaluator config/base/result; new `Assertion` config/result.
  - `EvaluationSuiteConfig` replaces `TaskConfig`; `AgentHarness` replaces Target domain terminology; `EvaluationRun` naming for run records.
  - `EvaluationSuite` is one YAML config plus one dataset; each dataset row is a Task. Multiple datasets inline per suite are out of scope for M1.
- **Trial semantics**:
  - `trials` defaults to 1; Task metadata may override Trial count.
  - Every Trial starts from a reset Environment and has its own Transcript, Outcome, Grader results, usage and status.
  - Infrastructure `retries` remain inside one Trial; they do not create new Trials.
  - `trial_id = "{task_id}#trial-{trial_index}"`; Trial index is zero-based or one-based consistently across IDs, env vars and display (decision: one-based display/index in IDs and env; persisted index integer).
  - Task passes when all its Trials pass. Per-Trial pass uses Task scoring.
  - Scheduler unit is a Trial. Trials of the same Task run serially by default; `concurrency.parallel_trials: true` enables parallel Trials within a Task. Different Tasks use existing bounded concurrency.
- **Metrics**:
  - Compute `pass@k = 1 - C(n-c, k)/C(n,k)` and `pass^k = C(c,k)/C(n,k)` for each k in `1..N`, averaged across Tasks, where c is passing Trials and n is completed Trials for a Task.
  - Tasks with `n < k` are excluded from that k's average and counted in `insufficient_trials`.
  - Optional `report.pass_k: [k...]` filters which k values are displayed; underlying metrics for 1..N may still be computed/persisted.
  - Persist aggregate fields: trial count, Trial pass rate, Task pass rate, pass@k/pass^k values, insufficient_trials, suite kind.
- **Suite config / compatibility**:
  - Canonical YAML fields: `name`, `description`, `kind` (`capability|regression`, default capability), `trials`, `graders`, `scoring`, `environment`, `budget`, `concurrency`, `retries`, `alerting`, `output_dir`, `report`.
  - Legacy `evaluators` remains accepted as an alias for `graders`; legacy `per_sample_timeout_s` accepted as alias for `per_trial_timeout_s`; existing `target` YAML key remains temporarily accepted while domain naming uses AgentHarness.
  - `scoring`: `mode: binary|weighted|hybrid` (default binary), `threshold` required for weighted/hybrid and rejected for binary if unused or simply ignored (decision: validation rejects missing threshold for weighted/hybrid; binary does not require one).
  - Grader config: `type`, `name`, `required`, `weight` (default 1.0), `threshold` (default per grader type), `assertion_mode` (`all|any|weighted|mean`, default all), optional `assertions`, `params`.
  - Task-level `metadata.graders` accepts a list containing names (references to suite-level graders) and/or inline grader definitions; inline same-name definitions override suite-level ones.
  - `kind: regression` with no explicit alert thresholds defaults `overall_pass_rate` threshold to 1.0; `capability` has no default alert. Existing `--fail-on-alert` semantics unchanged.
- **Grader / Assertion model**:
  - Every Grader produces `GraderResult(score 0..1, passed, assertions: list[AssertionResult], reason, details)`. Each Assertion has name, passed, score, weight, reason.
  - Existing rule graders (exact_match, contains, regex, json_schema, tool_call, retrieval_hit, numeric) are migrated to Grader and emit Assertion results derived from their existing params/checks.
  - `llm_judge` emits one Assertion per rubric dimension and derives overall score from dimensions as today.
  - New `outcome` Grader inspects `Outcome` with JSONPath / JSON Schema / subset match assertions; no dependency on agent final text.
  - New `transcript` Grader checks transcript-level constraints (max turns, max tool calls, required tools, forbidden tools, etc.).
  - `deterministic_tests` and `static_analysis` graders are out of scope for M1; grader registry remains extensible.
  - Assertion aggregation and scoring are pure, deterministic functions with unit tests.
- **Environment / Outcome**:
  - Environment is a pluggable registered type with async lifecycle `prepare(task)`, `reset(task, trial_index)`, `observe_outcome(task)`, `cleanup(task)`; configured by top-level suite `environment: {type, options}`.
  - Built-in `noop` Environment is default and preserves existing target behavior.
  - ExecutionEngine owns lifecycle: prepare as needed, reset before each Trial, execute AgentHarness, observe outcome after execution, cleanup at end. Outcome is JSON-serializable and stored in TrialResult.
  - AgentHarness/Target receives an environment handle through its execution context when needed. Eval/grading context exposes Outcome to Graders.
  - If AgentHarness execution raises, the Trial is marked error; observe_outcome is attempted if Environment is available but the Trial is not scored as successful.
- **Reference solution / validate-suite**:
  - Task has optional `reference_solution` JSON object containing data consumable by Graders (e.g. output, transcript, outcome).
  - New CLI `validate-suite -c <suite.yaml>` runs Graders against each Task's reference_solution without starting an AgentHarness or Environment.
  - Any assertion failure exits 1. Missing reference_solution is skipped and exit 0 by default; `--require-all` makes missing reference_solution exit 1. Output lists per-Task Grader/Assertion results and reasons.
  - Normal runs do not execute reference_solution; reports may mark Tasks without a validated reference solution.
- **OTLP / driver correlation (xie-ai-eval + act-agent)**:
  - Remove all sample-based correlation naming: driver env vars are `XIE_EVAL_TRIAL_ID`, `XIE_EVAL_TASK_ID`, `XIE_EVAL_TRIAL_INDEX`; no `XIE_EVAL_SAMPLE_ID`.
  - Driver sends header `X-Xie-Eval-Trial-Id` with trial_id; act-agent maps it to span attribute `xie_eval.trial_id`; correlation config uses `trial_id_attribute` default `xie_eval.trial_id`; no read compatibility for `xie_eval.sample_id`.
  - OTLP trace claim fields use `claimed_trial_id` (plus run/task/trial metadata) instead of sample_id.
  - Act-agent header reading, metadata key, span attribute injection and tests are updated in the sibling act-agent project as part of this work.
  - Existing HITL session cleanup behavior is preserved; HITL belongs to a Trial.
- **Persistence**:
  - Rename evaluation tables: `samples` → `trials`, `sample_metrics` → `trial_graders`, `sample_hitl` → `trial_hitl`; keys become `(run_id, task_id, trial_index)`; grader/assertion details stored JSON; `otel_traces.claimed_sample_id` → `claimed_trial_id`.
  - Schema bootstrap performs safe idempotent migration where practical; otherwise clears/recreates evaluation business tables (never drops the database). Test fixtures and queries follow the new schema.
  - Run config/summary JSON persisted with canonical keys; existing run history may be cleared as approved.
- **Reports / CLI / artifacts**:
  - Summary/report include suite kind, trial count, Trial pass rate, Task pass rate, pass@1..pass@N / pass^1..pass^N, insufficient_trials and per-Grader Assertion breakdown.
  - Progress prints `task_id#trial-k`.
  - `samples.csv` becomes `trials.csv`; `badcases.jsonl` retains filename and adds task_id, trial_index, grader/assertion details.
  - `compare` aligns by task_id and compares pass@k/pass^k plus per-Trial pass rate.
  - Existing commands (`run`, `reconcile`, `compare`, `reports`, `traces`, `show-trace`, `otlp-server`, `init-db`) remain; only `validate-suite` is added.
- **API key configuration** (already implemented in workspace) remains: judge defaults to `XIE_EVAL_KEY` (root `.env`/env) with `params.api_key` precedence; not part of this spec's new scope but must not regress.

## Testing Decisions

**What makes a good test**: test observable harness behavior through public APIs and persisted/reported outputs, not private implementation details. Use deterministic fake AgentHarness/Environment implementations and fake/scripted Graders; no external network or real LLM calls. Assert exact metrics, scoring, exit codes, artifact contents and correlation behavior. Prefer existing seams over new ones; keep tests independent and clean up created rows/traces.

**Chosen seams** (confirmed with user):
1. **Harness public entry seam (primary)**: `EvalPlatform` public methods (`run_task`, `validate_suite`) with real config loading, dataset loading, Trial expansion, scheduling/retry/budget, Environment lifecycle, scoring, pass@k/pass^k aggregation, PostgreSQL persistence and report artifacts; inject fake AgentHarness via target registry and fake Environment via environment registry. CLI `validate-suite` tested through its thin command wrapper / public platform behavior.
   - Modules covered: config loader/models, datasets loader, execution engine/scheduler/budget, new environment lifecycle, graders/assertions/scoring, application platform, storage, reporting, CLI validate-suite.
   - Prior art: `tests/test_hitl.py` `EvalPlatform(store=store)` integration style; `tests/test_targets.py` external target registration; `tests/test_engine.py` fake target/retry/budget tests.
2. **OTLP correlation seam**: existing collector-mode tests using temporary local OTLP receiver and Postgres store; verify `trial_id` matching, `xie_eval.trial_id` attribute, `X-Xie-Eval-Trial-Id` header contract and driver env vars; verify old `xie_eval.sample_id` no longer matches; HITL preview/resume trace chains still work per Trial. Act-agent side has unit tests for header→metadata→span attribute mapping.
   - Prior art: `tests/test_otlp.py`, `tests/test_hitl.py`, act-agent tracing tests.
3. **Pure computation seam**: unit tests for assertion aggregation (`all/any/weighted/mean`), Task scoring (`binary/weighted/hybrid`, threshold validation), combinatorial pass@k/pass^k including insufficient_trials, grader assertion outputs, and env/key resolution. 
   - Prior art: `tests/test_rules.py`, `tests/test_engine.py`, `tests/test_judge.py`.

**Test coverage decisions**:
- Config compatibility: old `evaluators` + required/weight/threshold config still loads and behaves as binary; weighted/hybrid missing threshold rejected; Task metadata grader references/inline overrides resolved correctly.
- Trial tests: N Trials per Task, per-task override, sequential-by-default same-Task execution and opt-in parallel, retries do not increment Trial count, clean reset ordering, failed target still observes outcome, skipped due budget.
- Metrics tests: pass@k/pass^k with n>=k and n<k, multiple Tasks average, all-pass Task definition, insufficient_trials count, report.pass_k filtering.
- Environment tests: lifecycle call order per Trial, noop default, outcome available to outcome Grader, cleanup called on success/failure.
- Reference solution: validate-suite all pass / assertion fail / missing solution skipped / `--require-all` exit codes; no agent/environment invoked.
- OTLP: trial_id correlation for multiple Trials of same Task (no cross-talk), legacy attribute rejected, HITL flow still passes.
- Migration: schema bootstrap creates new tables/columns and handles old data/idempotency as designed.
- Existing tests updated from sample/evaluator names; act-agent tests updated for trial header/attribute and env var rename.

## Out of Scope

- `deterministic_tests` Grader (running fail-to-pass / pass-to-pass test suites) and `static_analysis` Grader (ruff/mypy/bandit commands).
- Human graders workflow, transcript review UI, inter-annotator agreement, LLM grader calibration tooling.
- Multi-dataset / multi-suite composition inside one EvaluationSuiteConfig.
- Parallel execution of multiple Trials of the same Task beyond the explicit `parallel_trials` flag and Environment isolation declaration.
- Production UI/dashboard; distributed workers; changing storage backend away from PostgreSQL.
- Removing legacy YAML compatibility aliases (deferred to a later cleanup after real configs migrate).
- Preserving/migrating historical evaluation data where migration is not straightforward (approved to clear if needed).
- Deep changes to act-agent agent logic beyond correlation header/attribute/env naming.

## Further Notes

- Implement in lockstep with the sibling act-agent project for the OTLP correlation rename (`X-Xie-Eval-Trial-Id` → `xie_eval.trial_id`) so live eval remains runnable.
- Existing uncommitted improvements in the workspace (HITL multi-turn support, live driver session cleanup, act-agent `.env` precedence fix, judge API key default `XIE_EVAL_KEY`) must be preserved and adapted to the new Task/Trial terminology.
- Glossary (`GLOSSARY.md`) and ADR 0001 are the source of truth for domain vocabulary; use Task/Trial/Grader/Assertion/Transcript/Outcome/Environment/Reference solution/EvaluationSuite/AgentHarness consistently in code, docs, reports and tests.
- Keep the design extensible for phase 2 additions (deterministic tests/static analysis graders, human grading/calibration, richer environment implementations).
