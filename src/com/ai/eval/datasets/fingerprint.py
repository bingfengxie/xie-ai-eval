"""Stable dataset fingerprint used for reproducibility and drift detection."""

from __future__ import annotations

import hashlib
import json

from ..domain import Task


def dataset_fingerprint(tasks: list[Task]) -> str:
    payload = json.dumps(
        [task.model_dump(mode="json") for task in tasks],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
