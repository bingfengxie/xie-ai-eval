"""Platform facade: run tasks, persist results, write reports, compare runs."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import TaskConfig, redact_config
from .datasets import dataset_fingerprint, load_dataset
from .engine import ExecutionEngine, ProgressCallback
from .errors import EvalError
from .evaluators.factory import create_evaluators
from .models import RunRecord, SampleResult
from .reporting import (
    compare_runs as build_comparison,
    export_badcases as build_badcases,
    render_comparison_html,
    render_comparison_markdown,
    render_html,
    render_markdown,
    render_metrics_csv,
    render_samples_csv,
)
from .scheduling import PriorityScheduler, ScheduledJob
from .storage import SQLiteStore
from .summary import build_summary, derive_run_status, metric_metas_from_config
from .targets.factory import build_target

logger = logging.getLogger(__name__)

WebhookSender = Callable[[str, dict[str, Any]], None]


@dataclass
class RunOutcome:
    run: RunRecord
    samples: list[SampleResult]
    artifacts: dict[str, str] = field(default_factory=dict)

    @property
    def alerts(self):
        return self.run.summary.alerts if self.run.summary else []


def generate_run_id(task_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", task_name.lower()).strip("-")[:32] or "task"
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{timestamp}-{slug}-{secrets.token_hex(2)}"


def _default_webhook_sender(url: str, payload: dict[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - user config
        response.read()


class EvalPlatform:
    """High-level API used by the CLI (and importable as a library)."""

    def __init__(
        self,
        db_path: str | Path = ".xie-eval/eval.db",
        *,
        store: SQLiteStore | None = None,
        webhook_sender: WebhookSender | None = None,
    ) -> None:
        self.store = store or SQLiteStore(db_path)
        self.webhook_sender = webhook_sender or _default_webhook_sender

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "EvalPlatform":
        return self

    def __exit__(self, *args: Any) -> None:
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
        samples = load_dataset(config.dataset)
        target = build_target(config.target)
        evaluators = create_evaluators(config.evaluators)

        run_id = run_id or generate_run_id(config.name)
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

        engine = ExecutionEngine(
            target,
            evaluators,
            budget=config.budget,
            retries=config.retries,
            concurrency=config.concurrency,
            progress=progress,
        )
        try:
            results = await engine.run(samples)
        except Exception as exc:
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            run.finished_at = time.time()
            await asyncio.to_thread(self.store.save_run, run, [])
            raise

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
        await asyncio.to_thread(self.store.save_run, run, results)

        artifacts: dict[str, str] = {}
        if write_reports:
            artifacts = await asyncio.to_thread(
                self._write_run_artifacts,
                run,
                results,
                Path(output_dir) if output_dir is not None else Path(config.output_dir),
            )

        if summary.alerts and config.alerting.webhook_url:
            await self._send_webhook(config, run)

        return RunOutcome(run=run, samples=results, artifacts=artifacts)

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

    async def _send_webhook(self, config: TaskConfig, run: RunRecord) -> None:
        assert config.alerting.webhook_url is not None
        payload = {
            "run_id": run.id,
            "task_name": run.task_name,
            "target_name": run.target_name,
            "status": run.status,
            "pass_rate": run.summary.pass_rate if run.summary else 0.0,
            "alerts": (
                [alert.model_dump(mode="json") for alert in run.summary.alerts]
                if run.summary
                else []
            ),
        }
        try:
            await asyncio.to_thread(
                self.webhook_sender, config.alerting.webhook_url, payload
            )
        except Exception as exc:  # noqa: BLE001 - alerting must not fail a run
            logger.warning("alert webhook failed for run %s: %s", run.id, exc)

    def _write_run_artifacts(
        self,
        run: RunRecord,
        results: list[SampleResult],
        output_root: Path,
    ) -> dict[str, str]:
        run_dir = output_root.expanduser().resolve() / run.id
        run_dir.mkdir(parents=True, exist_ok=True)
        artifacts = {
            "report_md": run_dir / "report.md",
            "report_html": run_dir / "report.html",
            "samples_csv": run_dir / "samples.csv",
            "metrics_csv": run_dir / "metrics.csv",
            "badcases_jsonl": run_dir / "badcases.jsonl",
        }
        artifacts["report_md"].write_text(
            render_markdown(run, results), encoding="utf-8"
        )
        artifacts["report_html"].write_text(
            render_html(run, results), encoding="utf-8"
        )
        artifacts["samples_csv"].write_text(
            render_samples_csv(results), encoding="utf-8"
        )
        artifacts["metrics_csv"].write_text(
            render_metrics_csv(results), encoding="utf-8"
        )
        artifacts["badcases_jsonl"].write_text(
            build_badcases(results), encoding="utf-8"
        )
        return {name: str(path) for name, path in artifacts.items()}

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
                Path(run.config.get("output_dir", "runs")).expanduser().resolve() / run.id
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
        out_dir = Path(output_dir).expanduser().resolve() / f"{baseline_id}__vs__{candidate_id}"
        out_dir.mkdir(parents=True, exist_ok=True)
        markdown_path = out_dir / "comparison.md"
        html_path = out_dir / "comparison.html"
        json_path = out_dir / "comparison.json"
        markdown_path.write_text(
            render_comparison_markdown(comparison), encoding="utf-8"
        )
        html_path.write_text(render_comparison_html(comparison), encoding="utf-8")
        json_path.write_text(
            json.dumps(comparison, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return comparison, {
            "comparison_md": str(markdown_path),
            "comparison_html": str(html_path),
            "comparison_json": str(json_path),
        }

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
