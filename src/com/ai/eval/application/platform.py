"""Application facade: run tasks, persist results, render reports and compare."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from ..agent_harness import build_agent_harness
from ..agent_harness.otel_harness import result_from_trace
from ..config import EvaluationSuiteConfig, redact_config
from ..domain import EvaluationRun, HitlInfo, TrialResult
from ..environments import build_environment
from ..errors import EvalError
from ..execution import (
    ExecutionEngine,
    PriorityScheduler,
    ProgressCallback,
    ScheduledJob,
    evaluate_metrics,
)
from ..graders import create_graders
from ..graders.resolution import graders_for_task
from ..graders.scoring import compute_task_score
from ..hitl import (
    aggregate_hitl_state,
    build_hitl_chain,
    hitl_verdict,
    is_resume_trace,
    latest_hitl,
)
from ..logging_setup import (
    reset_run_id,
    reset_trace_id,
    set_run_id,
    set_trace_id,
)
from ..reporting import (
    build_summary,
    derive_run_status,
    metric_metas_from_config,
    render_html,
    render_markdown,
    render_metrics_csv,
    render_summary_csv,
    render_trials_csv,
    write_comparison_artifacts,
    write_run_artifacts,
)
from ..reporting import (
    compare_runs as build_comparison,
)
from ..reporting import (
    export_badcases as build_badcases,
)
from ..storage import PostgresStore, RunStore, resolve_dsn
from ..tasks import load_tasks, tasks_fingerprint
from . import validation
from .notifications import WebhookSender, default_webhook_sender, notify_webhook
from .outcome import RunOutcome
from .run_ids import generate_run_id
from .validation import SuiteValidationOutcome

logger = logging.getLogger(__name__)


class EvalPlatform:
    """High-level API used by the CLI (and importable as a library)."""

    def __init__(
        self,
        store: RunStore | None = None,
        *,
        dsn: str | None = None,
        webhook_sender: WebhookSender | None = None,
    ) -> None:
        self.store = store or PostgresStore(resolve_dsn(dsn))
        self.webhook_sender = webhook_sender or default_webhook_sender

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> EvalPlatform:  # noqa: PYI034
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @staticmethod
    async def validate_suite(
        config: EvaluationSuiteConfig,
        *,
        require_all: bool = False,
    ) -> SuiteValidationOutcome:
        """Validate a suite against reference solutions without a store or Agent."""
        return await validation.validate_suite(config, require_all=require_all)

    async def run_task(
        self,
        config: EvaluationSuiteConfig,
        *,
        run_id: str | None = None,
        output_dir: str | Path | None = None,
        progress: ProgressCallback | None = None,
        write_reports: bool = True,
    ) -> RunOutcome:
        resolved_run_id = run_id or generate_run_id(config.name)
        token = set_run_id(resolved_run_id)
        try:
            return await self._run_task(
                config,
                run_id=resolved_run_id,
                output_dir=output_dir,
                progress=progress,
                write_reports=write_reports,
            )
        finally:
            reset_run_id(token)

    async def _run_task(
        self,
        config: EvaluationSuiteConfig,
        *,
        run_id: str,
        output_dir: str | Path | None = None,
        progress: ProgressCallback | None = None,
        write_reports: bool = True,
    ) -> RunOutcome:
        logger.info(
            "run request received run_id=%s suite=%s agent_harness_type=%s tasks=%d",
            run_id,
            config.name,
            config.agent_harness.type,
            len(config.tasks),
        )
        tasks = load_tasks(config.tasks, kind=config.kind)
        logger.info(
            "tasks loaded run_id=%s suite=%s tasks=%d",
            run_id,
            config.name,
            len(tasks),
        )
        agent_harness = build_agent_harness(config.agent_harness, store=self.store)
        graders = create_graders(config.graders)
        environment = build_environment(config.environment, store=self.store)

        if hasattr(agent_harness, "run_id"):
            agent_harness.run_id = run_id
        started_at = time.time()
        stored_config = redact_config(config.model_dump(mode="json"))
        if output_dir is not None:
            stored_config["output_dir"] = str(Path(output_dir).expanduser().resolve())
        stored_config["_tasks"] = {
            "fingerprint": tasks_fingerprint(tasks),
            "tasks": len(tasks),
        }
        run = EvaluationRun(
            id=run_id,
            task_name=config.name,
            target_name=agent_harness.name,
            status="running",
            started_at=started_at,
            config=stored_config,
            suite_version=config.version,
        )
        await asyncio.to_thread(self.store.upsert_run, run)
        logger.info(
            "run persisted (started) run_id=%s task=%s agent_harness=%s status=%s",
            run.id,
            run.task_name,
            run.target_name,
            run.status,
        )

        engine = ExecutionEngine(
            agent_harness,
            graders,
            budget=config.budget,
            retries=config.retries,
            concurrency=config.concurrency,
            progress=progress,
            scoring=config.scoring,
            trials=config.trials.passK,
            environment=environment,
        )
        engine.run_id = run_id

        def close_target() -> None:
            close = getattr(agent_harness, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.exception(
                        "agent harness close failed run_id=%s task=%s", run.id, run.task_name
                    )

        try:
            results = await engine.run(tasks)
        except Exception as exc:
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            run.finished_at = time.time()
            logger.exception("run failed run_id=%s task=%s", run.id, run.task_name)
            try:
                await asyncio.to_thread(self.store.save_run, run, [])
                logger.info(
                    "run persisted (failed) run_id=%s status=%s error=%s",
                    run.id,
                    run.status,
                    run.error,
                )
            finally:
                close_target()
            raise

        try:
            finished_at = time.time()
            summary = build_summary(
                results,
                metric_metas_from_config(config.graders),
                thresholds=config.alerting.thresholds,
                kind=config.kind,
                started_at=started_at,
                finished_at=finished_at,
            )
            run.summary = summary
            run.finished_at = finished_at
            run.status = derive_run_status(summary)
            logger.info(
                "evaluation finished run_id=%s task=%s status=%s passed=%d/%d "
                "pass_rate=%.4f score=%.4f tokens=%d cost_usd=%.6f duration_s=%.3f",
                run.id,
                run.task_name,
                run.status,
                summary.passed,
                summary.total,
                summary.pass_rate,
                summary.overall_score,
                summary.total_tokens,
                summary.total_cost_usd,
                summary.duration_s,
            )
            # Persist results before closing the target/receiver: a stuck
            # receiver shutdown must never discard a completed evaluation.
            await asyncio.to_thread(self.store.save_run, run, results)
            logger.info(
                "run persisted (completed) run_id=%s trials=%d metrics=%d",
                run.id,
                len(results),
                sum(len(result.metrics) for result in results),
            )

            artifacts: dict[str, str] = {}
            if write_reports:
                try:
                    artifacts = await asyncio.to_thread(
                        write_run_artifacts,
                        run,
                        results,
                        Path(output_dir)
                        if output_dir is not None
                        else Path(config.output_dir),
                    )
                except Exception:
                    # Results are already persisted; a reporting bug must not
                    # turn a completed evaluation into a crashed CLI command.
                    logger.exception(
                        "report generation failed run_id=%s task=%s",
                        run.id,
                        run.task_name,
                    )
                    artifacts = {}

            if summary.alerts and config.alerting.webhook_url:
                await notify_webhook(
                    self.webhook_sender, config.alerting.webhook_url, run
                )

            return RunOutcome(run=run, trials=results, artifacts=artifacts)
        finally:
            close_target()

    async def run_tasks(
        self,
        configs: list[EvaluationSuiteConfig],
        *,
        workers: int = 2,
        output_dir: str | Path | None = None,
        write_reports: bool = True,
    ) -> list[RunOutcome]:
        """Run multiple tasks through the priority scheduler."""

        jobs = [
            ScheduledJob(
                key=f"{index}:{config.name}",
                priority=config.priority,
                func=(
                    lambda config=config: self.run_task(
                        config,
                        output_dir=output_dir,
                        write_reports=write_reports,
                    )
                ),
                meta={"task": config.name},
            )
            for index, config in enumerate(configs)
        ]
        outcomes = await PriorityScheduler(workers=workers).run(jobs)
        errors = [outcome.error for outcome in outcomes if outcome.error]
        if errors:
            raise EvalError("; ".join(errors))
        return [outcome.result for outcome in outcomes]

    def get_run(self, run_id: str) -> EvaluationRun | None:
        return self.store.get_run(run_id)

    def list_runs(self, limit: int = 50) -> list[EvaluationRun]:
        return self.store.list_runs(limit=limit)

    def get_trials(self, run_id: str) -> list[TrialResult]:
        return self.store.get_trial_results(run_id)

    def write_reports(
        self,
        run_id: str,
        *,
        output_dir: str | Path | None = None,
        formats: tuple[str, ...] = ("md", "html", "csv"),
    ) -> dict[str, str]:
        run = self.store.get_run(run_id)
        if run is None:
            raise EvalError(f"run not found: {run_id}")
        results = self.store.get_trial_results(run_id)
        if output_dir is not None:
            run_dir = Path(output_dir).expanduser().resolve()
        else:
            run_dir = (
                Path(run.config.get("output_dir", "runs")).expanduser().resolve()
                / run.id
            )
        run_dir.mkdir(parents=True, exist_ok=True)
        artifacts: dict[str, str] = {}
        if "md" in formats:
            path = run_dir / "report.md"
            path.write_text(render_markdown(run, results), encoding="utf-8")
            artifacts["report_md"] = str(path)
        if "html" in formats:
            path = run_dir / "report.html"
            path.write_text(render_html(run, results), encoding="utf-8")
            artifacts["report_html"] = str(path)
        if "csv" in formats:
            trials_path = run_dir / "trials.csv"
            trials_path.write_text(render_trials_csv(results), encoding="utf-8")
            metrics_path = run_dir / "metrics.csv"
            metrics_path.write_text(render_metrics_csv(results), encoding="utf-8")
            summary_path = run_dir / "summary.csv"
            summary_path.write_text(render_summary_csv(run), encoding="utf-8")
            artifacts["trials_csv"] = str(trials_path)
            artifacts["metrics_csv"] = str(metrics_path)
            artifacts["summary_csv"] = str(summary_path)
        return artifacts

    def compare(
        self,
        baseline_id: str,
        candidate_id: str,
        *,
        output_dir: str | Path = "comparisons",
    ) -> tuple[dict[str, Any], dict[str, str]]:
        if baseline_id == candidate_id:
            raise EvalError("baseline and candidate must be different runs")
        baseline = self.store.get_run(baseline_id)
        candidate = self.store.get_run(candidate_id)
        if baseline is None:
            raise EvalError(f"baseline run not found: {baseline_id}")
        if candidate is None:
            raise EvalError(f"candidate run not found: {candidate_id}")
        comparison = build_comparison(
            baseline,
            self.store.get_trial_results(baseline_id),
            candidate,
            self.store.get_trial_results(candidate_id),
        )
        artifacts = write_comparison_artifacts(comparison, output_dir)
        return comparison, artifacts

    def export_badcases(
        self,
        run_id: str,
        *,
        output: str | Path | None = None,
        include_passed: bool = False,
        limit: int | None = None,
    ) -> str:
        run = self.store.get_run(run_id)
        if run is None:
            raise EvalError(f"run not found: {run_id}")
        results = self.store.get_trial_results(run_id)
        content = build_badcases(results, include_passed=include_passed, limit=limit)
        if output is None:
            return content
        path = Path(output).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return str(path.resolve())

    # ------------------------------------------------------------------
    # HITL reconciliation
    # ------------------------------------------------------------------

    async def reconcile_run(
        self,
        run_id: str,
        *,
        watch: bool = False,
        interval_s: float = 10.0,
        write_reports: bool = True,
    ) -> dict[str, Any]:
        """Attach later ``/resume`` traces to pending HITL Trials.

        ``watch=True`` polls until no pending Trials remain (or the caller
        interrupts).  Delayed approvals need a long-running
        ``xie-eval otlp-server`` so the resume trace is persisted.
        """

        while True:
            outcome = await self._reconcile_once(
                run_id, write_reports=write_reports
            )
            if not watch or outcome["pending"] == 0:
                return outcome
            await asyncio.sleep(max(1.0, interval_s))

    async def _reconcile_once(
        self, run_id: str, *, write_reports: bool
    ) -> dict[str, Any]:
        run = await asyncio.to_thread(self.store.get_run, run_id)
        if run is None:
            raise EvalError(f"run not found: {run_id}")
        token = set_run_id(run.id)
        try:
            config = _suite_config_from_run(run)
            otel = config.agent_harness.otel
            if otel is None:
                raise EvalError(
                    f"run {run.id} does not use an otel target; HITL reconcile "
                    "only applies to collector targets"
                )
            correlation = otel.correlation
            trial_attr = (
                correlation.trial_id_attribute
                if correlation is not None
                else "xie_eval.trial_id"
            )
            expire_after_s = (
                correlation.hitl.expire_after_s
                if correlation is not None
                else 86400.0
            )
            graders = create_graders(config.graders)
            results = await asyncio.to_thread(
                self.store.get_trial_results, run.id
            )
            reconciled = expired = 0
            changed = False

            for index, result in enumerate(results):
                agent_run = result.agent_harness
                if not agent_run.hitl and not agent_run.hitl_chain:
                    continue
                chain = await self._load_hitl_chain(
                    run, result, trial_attr, otel.service_name or None
                )
                if chain and agent_run.hitl_chain != chain:
                    agent_run.hitl_chain = chain
                    agent_run.hitl = latest_hitl(chain)
                    changed = True
                hitl = agent_run.hitl
                if agent_run.status == "hitl_expired":
                    continue
                if agent_run.status != "hitl_pending":
                    # Approved/cancelled results are not re-evaluated, but the
                    # chain above backfills preview_trace_id for them.
                    continue
                if hitl is None:
                    continue
                trace = await self._find_resume_trace(
                    run, result, trial_attr, otel.service_name or None
                )
                if trace is not None:
                    trace_id = str(trace["trace_id"])
                    trace_token = set_trace_id(trace_id)
                    try:
                        await asyncio.to_thread(
                            self.store.claim_otel_trace,
                            trace_id,
                            run_id=run.id,
                            trial_id=result.trial_id,
                        )
                        chain = chain or await self._load_hitl_chain(
                            run, result, trial_attr, otel.service_name or None
                        )
                        if not chain:
                            chain = [hitl]
                        verdict = hitl_verdict(trace)
                        cancelled = str(verdict or "").lower().startswith(
                            "cancel"
                        )
                        last = chain[-1]
                        if last.state == "awaiting_confirmation":
                            last.final_trace_id = trace_id
                            last.state = (
                                "cancelled" if cancelled else "approved"
                            )
                            last.decided_at = time.time()
                            if cancelled and not last.reason:
                                last.reason = "user rejected confirmation"
                        new_agent_run = result_from_trace(
                            trace,
                            result.task,
                            trial_id=result.trial_id,
                            run_id=run.id,
                            agent_name=run.target_name,
                            hitl_chain=chain,
                        )
                        task_graders = graders_for_task(graders, result.task)
                        metrics = await evaluate_metrics(
                            result.task,
                            new_agent_run,
                            task_graders,
                            outcome=result.outcome,
                        )
                        passed, score = compute_task_score(
                            metrics,
                            [g.config for g in task_graders],
                            config.scoring,
                        )
                        results[index] = TrialResult(
                            task=result.task,
                            task_id=result.task_id,
                            trial_index=result.trial_index,
                            trial_id=result.trial_id,
                            agent_harness=new_agent_run,
                            metrics=metrics,
                            passed=passed,
                            score=score,
                            outcome=result.outcome,
                        )
                        reconciled += 1
                        changed = True
                        logger.info(
                            "hitl reconciled run_id=%s trial_id=%s "
                            "interactions=%d state=%s final_trace_id=%s "
                            "passed=%s",
                            run.id,
                            result.trial_id,
                            len(chain),
                            aggregate_hitl_state(chain),
                            trace_id,
                            passed,
                        )
                    finally:
                        reset_trace_id(trace_token)
                else:
                    received_at = hitl.received_at or run.started_at
                    if (
                        expire_after_s > 0
                        and time.time() - received_at >= expire_after_s
                    ):
                        if chain:
                            chain[-1].state = "expired"
                            chain[-1].reason = (
                                "no resume trace within "
                                f"{expire_after_s:.0f}s"
                            )
                            agent_run.hitl_chain = chain
                            agent_run.hitl = latest_hitl(chain)
                        else:
                            agent_run.hitl = hitl.model_copy(
                                update={
                                    "state": "expired",
                                    "reason": (
                                        "no resume trace within "
                                        f"{expire_after_s:.0f}s"
                                    ),
                                }
                            )
                        new_agent_run = agent_run.model_copy(
                            deep=True,
                            update={
                                "status": "hitl_expired",
                                "hitl": agent_run.hitl,
                                "hitl_chain": agent_run.hitl_chain,
                            },
                        )
                        results[index] = TrialResult(
                            task=result.task,
                            task_id=result.task_id,
                            trial_index=result.trial_index,
                            trial_id=result.trial_id,
                            agent_harness=new_agent_run,
                            metrics=[],
                            passed=False,
                            outcome=result.outcome,
                        )
                        expired += 1
                        changed = True

            pending = sum(
                1
                for result in results
                if result.agent_harness.status == "hitl_pending"
            )
            if changed:
                finished_at = time.time()
                summary = build_summary(
                    results,
                    metric_metas_from_config(config.graders),
                    thresholds=config.alerting.thresholds,
                    kind=config.kind,
                    started_at=(
                        run.summary.started_at
                        if run.summary is not None
                        else run.started_at
                    ),
                    finished_at=finished_at,
                )
                run.summary = summary
                run.finished_at = finished_at
                run.status = derive_run_status(summary)
                await asyncio.to_thread(self.store.save_run, run, results)
                if write_reports:
                    output_dir = Path(
                        run.config.get("output_dir") or config.output_dir
                    )
                    await asyncio.to_thread(
                        write_run_artifacts, run, results, output_dir
                    )
            logger.info(
                "hitl reconcile finished run_id=%s reconciled=%d expired=%d "
                "pending=%d status=%s",
                run.id,
                reconciled,
                expired,
                pending,
                run.status,
            )
            return {
                "run_id": run.id,
                "reconciled": reconciled,
                "expired": expired,
                "pending": pending,
                "status": run.status,
            }
        finally:
            reset_run_id(token)

    async def _find_resume_trace(
        self,
        run: EvaluationRun,
        result: TrialResult,
        trial_attr: str,
        service_name: str | None,
    ) -> dict[str, Any] | None:
        hitl = result.agent_harness.hitl
        since = (hitl.received_at if hitl is not None else None) or run.started_at
        candidates = {trial_attr: result.trial_id}
        # A resume triggered by a real user (not the eval driver) usually has
        # no X-Xie-Eval-Trial-Id header.  Fall back to the session/thread ids
        # captured from the HITL preview, or from the task metadata.
        for key in ("session_id", "thread_id", "request_id"):
            value = getattr(hitl, key, None) if hitl is not None else None
            if value:
                candidates[key] = str(value)
                candidates[f"langsmith.metadata.{key}"] = str(value)
            metadata_value = result.task.metadata.get(key)
            if metadata_value:
                candidates[key] = str(metadata_value)
                candidates[f"langsmith.metadata.{key}"] = str(metadata_value)
        exclude = hitl.preview_trace_id if hitl is not None else None
        trace = await asyncio.to_thread(
            self.store.find_otel_trace,
            candidates,
            service_name=service_name,
            run_id=run.id,
            since=since,
            root_span_name_like="%resume%",
            exclude_trace_id=exclude,
        )
        if trace is not None:
            return trace
        # Agents whose resume root is not literally named /resume: accept a
        # later trace that carries a HITL verdict or is otherwise successful.
        trace = await asyncio.to_thread(
            self.store.find_otel_trace,
            candidates,
            service_name=service_name,
            run_id=run.id,
            since=since,
            exclude_trace_id=exclude,
        )
        if trace is not None and (
            is_resume_trace(trace)
            or hitl_verdict(trace) is not None
            or trace.get("status") == "ok"
        ):
            return trace
        return None

    async def _load_hitl_chain(
        self,
        run: EvaluationRun,
        result: TrialResult,
        trial_attr: str,
        service_name: str | None,
    ) -> list[HitlInfo]:
        existing = list(result.agent_harness.hitl_chain or [])
        if not existing and result.agent_harness.hitl is not None:
            existing = [result.agent_harness.hitl]
        fallback: dict[str, str] = {}
        for key in ("session_id", "thread_id"):
            value = None
            for interaction in existing:
                value = getattr(interaction, key, None) or value
            value = value or result.task.metadata.get(key)
            if value:
                fallback[key] = str(value)
                fallback[f"langsmith.metadata.{key}"] = str(value)
        since = min(
            (interaction.received_at for interaction in existing),
            default=run.started_at,
        )
        try:
            traces = await asyncio.to_thread(
                self.store.list_otel_traces_for_trial,
                result.trial_id,
                trial_attr=trial_attr,
                fallback=fallback or None,
                service_name=service_name,
                run_id=run.id,
                since=since,
            )
        except Exception:
            logger.exception(
                "failed to load HITL trace chain run_id=%s trial_id=%s",
                run.id,
                result.trial_id,
            )
            traces = []
        chain = build_hitl_chain(traces)
        return chain or existing


def _suite_config_from_run(run: EvaluationRun) -> EvaluationSuiteConfig:
    payload = {
        key: value
        for key, value in run.config.items()
        if not str(key).startswith("_")
    }
    try:
        return EvaluationSuiteConfig.model_validate(payload)
    except Exception as exc:
        raise EvalError(
            f"stored config for run {run.id} cannot be reloaded: {exc}"
        ) from exc
