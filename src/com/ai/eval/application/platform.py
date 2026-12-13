"""Application facade: run tasks, persist results, render reports and compare."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from ..config import TaskConfig, redact_config
from ..datasets import dataset_fingerprint, load_dataset
from ..domain import RunRecord, SampleResult
from ..errors import EvalError
from ..evaluators import create_evaluators
from ..execution import (
    ExecutionEngine,
    PriorityScheduler,
    ProgressCallback,
    ScheduledJob,
)
from ..logging_setup import reset_run_id, set_run_id
from ..reporting import (
    build_summary,
    derive_run_status,
    metric_metas_from_config,
    render_html,
    render_markdown,
    render_metrics_csv,
    render_samples_csv,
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
from ..targets import build_target
from .notifications import WebhookSender, default_webhook_sender, notify_webhook
from .outcome import RunOutcome
from .run_ids import generate_run_id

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

    async def run_task(
        self,
        config: TaskConfig,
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
        config: TaskConfig,
        *,
        run_id: str,
        output_dir: str | Path | None = None,
        progress: ProgressCallback | None = None,
        write_reports: bool = True,
    ) -> RunOutcome:
        logger.info(
            "run request received run_id=%s task=%s target_type=%s dataset=%s",
            run_id,
            config.name,
            config.target.type,
            config.dataset.path,
        )
        samples = load_dataset(config.dataset)
        logger.info(
            "dataset loaded run_id=%s task=%s samples=%d",
            run_id,
            config.name,
            len(samples),
        )
        target = build_target(config.target, store=self.store)
        evaluators = create_evaluators(config.evaluators)

        if hasattr(target, "run_id"):
            target.run_id = run_id
        started_at = time.time()
        stored_config = redact_config(config.model_dump(mode="json"))
        if output_dir is not None:
            stored_config["output_dir"] = str(Path(output_dir).expanduser().resolve())
        stored_config["_dataset"] = {
            "fingerprint": dataset_fingerprint(samples),
            "samples": len(samples),
        }
        run = RunRecord(
            id=run_id,
            task_name=config.name,
            target_name=target.name,
            status="running",
            started_at=started_at,
            config=stored_config,
        )
        await asyncio.to_thread(self.store.upsert_run, run)
        logger.info(
            "run persisted (started) run_id=%s task=%s target=%s status=%s",
            run.id,
            run.task_name,
            run.target_name,
            run.status,
        )

        engine = ExecutionEngine(
            target,
            evaluators,
            budget=config.budget,
            retries=config.retries,
            concurrency=config.concurrency,
            progress=progress,
        )
        engine.run_id = run_id

        def close_target() -> None:
            close = getattr(target, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.exception(
                        "target close failed run_id=%s task=%s", run.id, run.task_name
                    )

        try:
            results = await engine.run(samples)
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
                metric_metas_from_config(config.evaluators),
                thresholds=config.alerting.thresholds,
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
                "run persisted (completed) run_id=%s samples=%d metrics=%d",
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

            return RunOutcome(run=run, samples=results, artifacts=artifacts)
        finally:
            close_target()

    async def run_tasks(
        self,
        configs: list[TaskConfig],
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

    def get_run(self, run_id: str) -> RunRecord | None:
        return self.store.get_run(run_id)

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        return self.store.list_runs(limit=limit)

    def get_samples(self, run_id: str) -> list[SampleResult]:
        return self.store.get_sample_results(run_id)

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
        results = self.store.get_sample_results(run_id)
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
            samples_path = run_dir / "samples.csv"
            samples_path.write_text(render_samples_csv(results), encoding="utf-8")
            metrics_path = run_dir / "metrics.csv"
            metrics_path.write_text(render_metrics_csv(results), encoding="utf-8")
            artifacts["samples_csv"] = str(samples_path)
            artifacts["metrics_csv"] = str(metrics_path)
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
            self.store.get_sample_results(baseline_id),
            candidate,
            self.store.get_sample_results(candidate_id),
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
        results = self.store.get_sample_results(run_id)
        content = build_badcases(results, include_passed=include_passed, limit=limit)
        if output is None:
            return content
        path = Path(output).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return str(path.resolve())
