"""SQLite persistence for runs, samples and metrics.

One file-backed database keeps the MVP self-contained while still providing
queryable history and A/B comparison.  The repository API is intentionally
narrow so it can be swapped for PostgreSQL/ClickHouse later.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .errors import StoreError
from .models import MetricResult, RunRecord, SampleResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    task_name TEXT NOT NULL,
    target_name TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at REAL NOT NULL,
    finished_at REAL,
    config_json TEXT NOT NULL,
    summary_json TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS samples (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    passed INTEGER NOT NULL,
    sample_json TEXT NOT NULL,
    target_json TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    tokens INTEGER NOT NULL,
    cost_usd REAL NOT NULL,
    error TEXT,
    PRIMARY KEY (run_id, sample_id),
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sample_metrics (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    evaluator TEXT NOT NULL,
    metric TEXT NOT NULL,
    score REAL NOT NULL,
    passed INTEGER NOT NULL,
    reason TEXT NOT NULL,
    details_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sample_id, metric),
    FOREIGN KEY (run_id, sample_id) REFERENCES samples(run_id, sample_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_metrics_metric ON sample_metrics(run_id, metric);
CREATE INDEX IF NOT EXISTS idx_samples_passed ON samples(run_id, passed);
"""


class SQLiteStore:
    def __init__(self, path: str | Path = ".xie-eval/eval.db") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(_SCHEMA)
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open database {self.path}: {exc}") from exc

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    @staticmethod
    def _dump(model: Any) -> str:
        return model.model_dump_json()

    def upsert_run(self, run: RunRecord) -> None:
        summary = self._dump(run.summary) if run.summary is not None else None
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs
                        (id, task_name, target_name, status, started_at, finished_at,
                         config_json, summary_json, error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        status=excluded.status,
                        finished_at=excluded.finished_at,
                        summary_json=excluded.summary_json,
                        error=excluded.error
                    """,
                    (
                        run.id,
                        run.task_name,
                        run.target_name,
                        run.status,
                        run.started_at,
                        run.finished_at,
                        json.dumps(run.config, ensure_ascii=False),
                        summary,
                        run.error,
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"failed to save run {run.id}: {exc}") from exc

    def save_run(self, run: RunRecord, samples: Iterable[SampleResult]) -> None:
        sample_list = list(samples)
        summary = self._dump(run.summary) if run.summary is not None else None
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs
                        (id, task_name, target_name, status, started_at, finished_at,
                         config_json, summary_json, error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        task_name=excluded.task_name,
                        target_name=excluded.target_name,
                        status=excluded.status,
                        finished_at=excluded.finished_at,
                        config_json=excluded.config_json,
                        summary_json=excluded.summary_json,
                        error=excluded.error
                    """,
                    (
                        run.id,
                        run.task_name,
                        run.target_name,
                        run.status,
                        run.started_at,
                        run.finished_at,
                        json.dumps(run.config, ensure_ascii=False),
                        summary,
                        run.error,
                    ),
                )
                self._conn.execute("DELETE FROM sample_metrics WHERE run_id = ?", (run.id,))
                self._conn.execute("DELETE FROM samples WHERE run_id = ?", (run.id,))

                for position, sample_result in enumerate(sample_list):
                    target = sample_result.target
                    self._conn.execute(
                        """
                        INSERT INTO samples
                            (run_id, sample_id, position, status, passed, sample_json,
                             target_json, latency_ms, tokens, cost_usd, error)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run.id,
                            sample_result.sample.id,
                            position,
                            target.status,
                            1 if sample_result.passed else 0,
                            self._dump(sample_result.sample),
                            self._dump(target),
                            target.latency_ms,
                            target.total_tokens,
                            target.cost_usd,
                            target.error,
                        ),
                    )
                    for metric_position, metric in enumerate(sample_result.metrics):
                        self._conn.execute(
                            """
                            INSERT INTO sample_metrics
                                (run_id, sample_id, position, evaluator, metric,
                                 score, passed, reason, details_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                run.id,
                                sample_result.sample.id,
                                metric_position,
                                metric.evaluator,
                                metric.metric,
                                metric.score,
                                1 if metric.passed else 0,
                                metric.reason,
                                json.dumps(metric.details, ensure_ascii=False, default=str),
                            ),
                        )
        except sqlite3.Error as exc:
            raise StoreError(f"failed to save run {run.id}: {exc}") from exc

    def get_run(self, run_id: str) -> RunRecord | None:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM runs WHERE id = ?", (run_id,)
                ).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to load run {run_id}: {exc}") from exc
        if row is None:
            return None
        return self._row_to_run(row)

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (max(1, limit),)
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to list runs: {exc}") from exc
        return [self._row_to_run(row) for row in rows]

    def get_sample_results(self, run_id: str) -> list[SampleResult]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM samples WHERE run_id = ? ORDER BY position", (run_id,)
                ).fetchall()
                metric_rows = self._conn.execute(
                    "SELECT * FROM sample_metrics WHERE run_id = ? ORDER BY sample_id, position",
                    (run_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to load samples for {run_id}: {exc}") from exc

        metrics_by_sample: dict[str, list[MetricResult]] = {}
        for row in metric_rows:
            metrics_by_sample.setdefault(row["sample_id"], []).append(
                MetricResult(
                    evaluator=row["evaluator"],
                    metric=row["metric"],
                    score=row["score"],
                    passed=bool(row["passed"]),
                    reason=row["reason"],
                    details=json.loads(row["details_json"] or "{}"),
                )
            )

        results: list[SampleResult] = []
        for row in rows:
            from .models import EvalSample, TargetResult

            results.append(
                SampleResult(
                    sample=EvalSample.model_validate_json(row["sample_json"]),
                    target=TargetResult.model_validate_json(row["target_json"]),
                    metrics=metrics_by_sample.get(row["sample_id"], []),
                    passed=bool(row["passed"]),
                )
            )
        return results

    def delete_run(self, run_id: str) -> bool:
        try:
            with self._lock, self._conn:
                cursor = self._conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            raise StoreError(f"failed to delete run {run_id}: {exc}") from exc

    def count_runs(self) -> int:
        try:
            with self._lock:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()
            return int(row["n"])
        except sqlite3.Error as exc:
            raise StoreError(f"failed to count runs: {exc}") from exc

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> RunRecord:
        from .models import RunSummary

        return RunRecord(
            id=row["id"],
            task_name=row["task_name"],
            target_name=row["target_name"],
            status=row["status"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            config=json.loads(row["config_json"] or "{}"),
            summary=(
                RunSummary.model_validate_json(row["summary_json"])
                if row["summary_json"]
                else None
            ),
            error=row["error"],
        )
