"""Stable dataset fingerprint used for reproducibility and drift detection."""

from __future__ import annotations

import hashlib
import json

from ..domain import EvalSample


def dataset_fingerprint(samples: list[EvalSample]) -> str:
    payload = json.dumps(
        [sample.model_dump(mode="json") for sample in samples],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
