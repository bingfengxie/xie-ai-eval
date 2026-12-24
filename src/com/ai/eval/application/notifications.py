"""Alert notification delivery."""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from collections.abc import Callable
from typing import Any

from ..domain import EvaluationRun

logger = logging.getLogger(__name__)

WebhookSender = Callable[[str, dict[str, Any]], None]


def default_webhook_sender(url: str, payload: dict[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        response.read()


async def notify_webhook(
    sender: WebhookSender,
    url: str,
    run: EvaluationRun,
) -> None:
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
        await asyncio.to_thread(sender, url, payload)
    except Exception as exc:  # noqa: BLE001 - alerting must not fail a run
        logger.warning("alert webhook failed for run %s: %s", run.id, exc)
