"""Service-level thread pool for act-agent HTTP calls."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..core.db import Database, jsonb
from ..core.settings import Settings
from ..logging_setup import alarm, run_log_context
from .client import call_act_agent

logger = logging.getLogger(__name__)


class InvokeService:
    def __init__(self, db: Database, settings: Settings, *, pool: ThreadPoolExecutor | None = None) -> None:
        self.db = db
        self.settings = settings
        self._owns_pool = pool is None
        self.pool = pool or ThreadPoolExecutor(
            max_workers=settings.invoke_workers,
            thread_name_prefix="xie-invoke",
        )

    def submit_run(
        self,
        run_id: int,
        trials: list[dict[str, Any]],
        system: dict[str, Any],
    ) -> None:
        with run_log_context(str(run_id)):
            logger.info(
                "run submitted for invocation run_id=%s system_code=%s trials=%d",
                run_id,
                system.get("code"),
                len(trials),
            )
        for trial in trials:
            self.pool.submit(self.process_trial, run_id, trial, system)

    def process_trial(
        self, run_id: int, trial: dict[str, Any], system: dict[str, Any]
    ) -> dict[str, Any]:
        with run_log_context(str(run_id)):
            try:
                result = call_act_agent(system, trial, run_id)
            except Exception as exc:  # noqa: BLE001 - never let a pool thread die silently
                alarm(
                    "invoke crashed for trial %s run_id=%s",
                    trial.get("id"),
                    run_id,
                    logger=logger,
                    exc_info=True,
                )
                result = {
                    "invoke_status": "error",
                    "output": None,
                    "error": f"invoke crashed: {type(exc).__name__}: {exc}",
                    "hitl": None,
                }
            status = result.get("invoke_status")
            if status == "success":
                logger.info(
                    "trial invoked trial_id=%s task_id=%s status=%s output_chars=%d",
                    trial.get("id"),
                    trial.get("task_id"),
                    status,
                    len(result.get("output") or ""),
                )
            elif status == "hitl_pending":
                logger.info(
                    "trial awaiting human confirmation trial_id=%s task_id=%s status=%s",
                    trial.get("id"),
                    trial.get("task_id"),
                    status,
                )
            else:
                logger.warning(
                    "trial invoke failed trial_id=%s task_id=%s status=%s error=%s",
                    trial.get("id"),
                    trial.get("task_id"),
                    status,
                    result.get("error"),
                )
            self.write_result(int(trial["id"]), int(run_id), result)
            return result

    def write_result(
        self, trial_id: int, run_id: int, result: dict[str, Any]
    ) -> None:
        with run_log_context(str(run_id)):
            with self.db.transaction() as conn:
                row = conn.execute(
                    "SELECT id, state, run_id FROM run_trials WHERE id = %s FOR UPDATE",
                    (trial_id,),
                ).fetchone()
                if row is None:
                    logger.warning("invoke result ignored: trial %s not found", trial_id)
                    return
                actual_run_id = int(row["run_id"])
                hitl = result.get("hitl")
                timeout_recovery = row["state"] == "timeout_failed"
                previous_state = row["state"]
                if timeout_recovery:
                    conn.execute(
                        """
                        UPDATE run_trials
                        SET invoke_status = %s, output = %s, error = %s, hitl = %s,
                            state = 'updated'
                        WHERE id = %s
                        """,
                        (
                            result.get("invoke_status") or "error",
                            result.get("output"),
                            result.get("error"),
                            jsonb(hitl) if hitl is not None else None,
                            trial_id,
                        ),
                    )
                    conn.execute(
                        "UPDATE run_record SET state = 'processing' WHERE id = %s",
                        (actual_run_id,),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE run_trials
                        SET invoke_status = %s, output = %s, error = %s, hitl = %s
                        WHERE id = %s
                        """,
                        (
                            result.get("invoke_status") or "error",
                            result.get("output"),
                            result.get("error"),
                            jsonb(hitl) if hitl is not None else None,
                            trial_id,
                        ),
                    )
            logger.info(
                "trial result persisted trial_id=%s run_id=%s invoke_status=%s "
                "previous_state=%s timeout_recovery=%s",
                trial_id,
                actual_run_id,
                result.get("invoke_status") or "error",
                previous_state,
                timeout_recovery,
            )

    def shutdown(self, *, wait: bool = False) -> None:
        if self._owns_pool:
            self.pool.shutdown(wait=wait, cancel_futures=not wait)
