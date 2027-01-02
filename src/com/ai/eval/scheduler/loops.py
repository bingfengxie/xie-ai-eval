"""Scheduled tasks 1-4 (design doc section 9.2)."""

from __future__ import annotations

import logging
import threading
from typing import Any

from ..core.db import Database, jsonb, now_ms
from ..core.settings import Settings
from ..domain.status import COMPLETION_TRIAL_STATES
from ..evaluation.runner import build_trial_transcript, evaluate_trial
from ..logging_setup import alarm, run_log_context

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Task 1: init runs older than N minutes -> processing
# ---------------------------------------------------------------------------


def run_task1(db: Database, *, now: int | None = None) -> int:
    current = now if now is not None else now_ms()
    with db.transaction() as conn:
        cursor = conn.execute(
            """
            UPDATE run_record
            SET state = 'processing'
            WHERE state = 'init'
              AND created_at < %s - ((snapshot->'suite'->>'n_minutes')::int * 60000)
            """,
            (current,),
        )
        return int(cursor.rowcount or 0)


# ---------------------------------------------------------------------------
# Task 2: completed runs in N~M window with new spans -> trial updated
# ---------------------------------------------------------------------------


def run_task2(db: Database, *, now: int | None = None) -> list[int]:
    current = now if now is not None else now_ms()
    runs = db.fetchall(
        "SELECT id, created_at, snapshot FROM run_record WHERE state = 'completed'"
    )
    touched_runs: list[int] = []
    for run in runs:
        suite = (run.get("snapshot") or {}).get("suite") or {}
        try:
            n_minutes = int(suite.get("n_minutes"))
            m_minutes = int(suite.get("m_minutes"))
        except (TypeError, ValueError):
            continue
        run_created = int(run["created_at"])
        age_ms = current - run_created
        if age_ms < n_minutes * 60000 or age_ms > m_minutes * 60000:
            continue
        threshold = run_created + n_minutes * 60000
        new_spans = db.fetchall(
            """
            SELECT DISTINCT t.id AS trial_id
            FROM run_trials t
            JOIN ingest_suite_trace tr ON tr.trial_id = t.id
            JOIN ingest_suite_span s ON s.trace_id = tr.trace_id
            WHERE t.run_id = %s
              AND (s.created_at > %s OR tr.created_at > %s)
            """,
            (run["id"], threshold, threshold),
        )
        if not new_spans:
            continue
        trial_ids = [int(row["trial_id"]) for row in new_spans]
        with db.transaction() as conn:
            conn.execute(
                "UPDATE run_trials SET state = 'updated' WHERE id = ANY(%s)",
                (trial_ids,),
            )
            conn.execute(
                "UPDATE run_record SET state = 'processing' WHERE id = %s",
                (run["id"],),
            )
        touched_runs.append(int(run["id"]))
    return touched_runs


# ---------------------------------------------------------------------------
# Task 3: process init / updated trials of processing runs
# ---------------------------------------------------------------------------


def _process_trial(
    db: Database, run: dict[str, Any], trial_id: int, timeout_s: float
) -> None:
    row = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trial_id,))
    if row is None or row["state"] not in {"init", "updated"}:
        return
    invoke_status = row["invoke_status"]

    if invoke_status == "pending":
        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE run_trials SET state = 'timeout_failed'
                WHERE id = %s AND state IN ('init', 'updated') AND invoke_status = 'pending'
                """,
                (trial_id,),
            )
        logger.warning(
            "trial timeout_failed: no invoke result before evaluation trial_id=%s "
            "task_id=%s run_id=%s",
            trial_id,
            row["task_id"],
            run["id"],
        )
        return
    if invoke_status == "hitl_pending":
        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE run_trials SET state = 'hitl_pending'
                WHERE id = %s AND state IN ('init', 'updated') AND invoke_status = 'hitl_pending'
                """,
                (trial_id,),
            )
        logger.info(
            "trial hitl_pending: awaiting external confirmation trial_id=%s task_id=%s run_id=%s",
            trial_id,
            row["task_id"],
            run["id"],
        )
        return

    task_snapshot = row["task_snapshot"] or {}
    transcript = build_trial_transcript(db, row)
    evaluation = evaluate_trial(
        task_snapshot,
        output=row.get("output") or "",
        transcript=transcript,
        trial={
            "run_id": run["id"],
            "task_id": row["task_id"],
            "trial_id": row["id"],
            "trial_index": row["trial_index"],
        },
        deterministic_timeout_s=timeout_s,
    )
    results = evaluation["results"]
    grader_types = [item["type"] for item in (task_snapshot.get("graders") or {}).get("items") or []]

    with db.transaction() as conn:
        locked = conn.execute(
            "SELECT id, state FROM run_trials WHERE id = %s FOR UPDATE", (trial_id,)
        ).fetchone()
        if locked is None or locked["state"] not in {"init", "updated"}:
            return
        # Remove grader rows that are no longer part of the snapshot.
        conn.execute(
            "DELETE FROM run_trial_grader WHERE trial_id = %s AND NOT (grader = ANY(%s))",
            (trial_id, grader_types),
        )
        for result in results:
            conn.execute(
                """
                INSERT INTO run_trial_grader
                    (system_code, run_id, trial_id, grader, score, passed, reason,
                     assertions, details, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (trial_id, grader) DO UPDATE SET
                    score = EXCLUDED.score,
                    passed = EXCLUDED.passed,
                    reason = EXCLUDED.reason,
                    assertions = EXCLUDED.assertions,
                    details = EXCLUDED.details
                """,
                (
                    row["system_code"],
                    row["run_id"],
                    trial_id,
                    result["grader"],
                    float(result["score"]),
                    bool(result["passed"]),
                    str(result["reason"]),
                    jsonb(result["assertions"]),
                    jsonb(result["details"]),
                    now_ms(),
                    now_ms(),
                ),
            )
        conn.execute(
            """
            UPDATE run_trials
            SET state = 'completed', passed = %s, score = %s
            WHERE id = %s
            """,
            (bool(evaluation["passed"]), float(evaluation["score"]), trial_id),
        )
    logger.info(
        "trial evaluated trial_id=%s run_id=%s task_id=%s trial_index=%s "
        "passed=%s score=%.4f graders=%d",
        trial_id,
        run["id"],
        row["task_id"],
        row["trial_index"],
        bool(evaluation["passed"]),
        float(evaluation["score"]),
        len(results),
    )


def run_task3(db: Database, *, timeout_s: float = 60.0) -> list[int]:
    runs = db.fetchall("SELECT * FROM run_record WHERE state = 'processing' ORDER BY id")
    processed_runs: list[int] = []
    for run in runs:
        with run_log_context(str(run["id"])):
            trials = db.fetchall(
                "SELECT id FROM run_trials WHERE run_id = %s AND state IN ('init', 'updated') "
                "ORDER BY id",
                (run["id"],),
            )
            for trial in trials:
                try:
                    _process_trial(db, run, int(trial["id"]), timeout_s)
                except Exception:  # noqa: BLE001 - one bad trial must not stop the sweep
                    alarm(
                        "task3 failed processing trial %s in run %s",
                        trial["id"],
                        run["id"],
                        logger=logger,
                        exc_info=True,
                    )
            remaining = db.fetchone(
                """
                SELECT COUNT(*) AS n FROM run_trials
                WHERE run_id = %s AND NOT (state = ANY(%s))
                """,
                (run["id"], list(COMPLETION_TRIAL_STATES)),
            )
            if remaining and int(remaining["n"]) == 0:
                db.execute(
                    "UPDATE run_record SET state = 'completed' WHERE id = %s AND state = 'processing'",
                    (run["id"],),
                )
                logger.info(
                    "run completed run_id=%s system_code=%s",
                    run["id"],
                    run["system_code"],
                )
            processed_runs.append(int(run["id"]))
    return processed_runs


# ---------------------------------------------------------------------------
# Task 4: hitl_pending trials of runs older than M minutes -> hitl_timeout
# ---------------------------------------------------------------------------


def run_task4(db: Database, *, now: int | None = None) -> int:
    current = now if now is not None else now_ms()
    with db.transaction() as conn:
        cursor = conn.execute(
            """
            UPDATE run_trials t
            SET state = 'hitl_timeout'
            FROM run_record r
            WHERE t.run_id = r.id
              AND t.state = 'hitl_pending'
              AND r.created_at < %s - ((r.snapshot->'suite'->>'m_minutes')::int * 60000)
            """,
            (current,),
        )
        return int(cursor.rowcount or 0)


def run_all_once(db: Database, *, timeout_s: float = 60.0) -> None:
    run_task1(db)
    run_task2(db)
    run_task3(db, timeout_s=timeout_s)
    run_task4(db)


# ---------------------------------------------------------------------------
# Scheduler threads
# ---------------------------------------------------------------------------


class Scheduler:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def _loop(self, name: str, interval: float, fn) -> None:
        while not self._stop.is_set():
            try:
                fn()
            except Exception:  # noqa: BLE001 - keep loops alive across DB hiccups
                alarm(
                    "scheduled task %s failed",
                    name,
                    logger=logger,
                    exc_info=True,
                )
            self._stop.wait(interval)

    def _task1(self) -> None:
        changed = run_task1(self.db)
        if changed:
            logger.info("scheduler task1 moved %d run(s) to processing", changed)

    def _task2(self) -> None:
        touched = run_task2(self.db)
        if touched:
            logger.info("scheduler task2 marked runs updated: %s", touched)

    def _task3(self) -> None:
        processed = run_task3(
            self.db, timeout_s=self.settings.deterministic_timeout_s
        )
        if processed:
            logger.info("scheduler task3 processed run(s): %s", processed)

    def _task4(self) -> None:
        changed = run_task4(self.db)
        if changed:
            logger.info("scheduler task4 marked %d trial(s) hitl_timeout", changed)

    def start(self) -> None:
        definitions = [
            ("task1", self.settings.task1_interval_s, self._task1),
            ("task2", self.settings.task2_interval_s, self._task2),
            ("task3", self.settings.task3_interval_s, self._task3),
            ("task4", self.settings.task4_interval_s, self._task4),
        ]
        for name, interval, fn in definitions:
            thread = threading.Thread(
                target=self._loop,
                args=(name, max(0.01, float(interval)), fn),
                name=f"xie-scheduler-{name}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=2.0)
        self._threads = []
