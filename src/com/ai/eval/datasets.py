"""Evaluation dataset loading (JSONL / JSON / YAML)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from .config import DatasetConfig
from .errors import DatasetError
from .models import EvalSample

_SUFFIX_FORMATS = {
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
}


def _infer_format(path: Path, configured: str | None) -> str:
    if configured:
        return configured
    fmt = _SUFFIX_FORMATS.get(path.suffix.lower())
    if fmt is None:
        raise DatasetError(
            f"cannot infer dataset format from {path.suffix!r}; "
            "set dataset.format to one of jsonl/json/yaml"
        )
    return fmt


def _read_rows(path: Path, fmt: str, encoding: str) -> list[Any]:
    try:
        text = path.read_text(encoding=encoding)
    except OSError as exc:
        raise DatasetError(f"cannot read dataset {path}: {exc}") from exc

    try:
        if fmt == "jsonl":
            rows = []
            for line_no, line in enumerate(text.splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise DatasetError(f"{path}:{line_no}: invalid JSONL row: {exc}") from exc
            return rows
        data = json.loads(text) if fmt == "json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise DatasetError(f"invalid dataset file {path}: {exc}") from exc

    if isinstance(data, dict):
        for key in ("data", "samples", "rows", "items"):
            if key in data and isinstance(data[key], list):
                return data[key]
        raise DatasetError(f"dataset {path} must contain a list under data/samples/rows/items")
    if not isinstance(data, list):
        raise DatasetError(f"dataset {path} must be a list of objects")
    return data


def _to_sample(row: Any, index: int, cfg: DatasetConfig, path: Path) -> EvalSample:
    if not isinstance(row, dict):
        raise DatasetError(f"{path}: row {index + 1} is not an object")

    input_value = row.get(cfg.input_field)
    if input_value is None:
        raise DatasetError(
            f"{path}: row {index + 1} missing input field {cfg.input_field!r}"
        )

    sample_id = row.get(cfg.id_field)
    if sample_id is None or str(sample_id).strip() == "":
        sample_id = f"row-{index + 1}"

    metadata = row.get(cfg.metadata_field, {})
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise DatasetError(
            f"{path}: row {index + 1} metadata must be an object, got {type(metadata).__name__}"
        )

    return EvalSample(
        id=str(sample_id),
        input=str(input_value),
        expected=row.get(cfg.expected_field),
        context=row.get(cfg.context_field),
        metadata=metadata,
    )


def load_dataset(config: DatasetConfig) -> list[EvalSample]:
    """Load and validate every sample of a dataset."""

    path = Path(config.path).expanduser()
    if not path.exists():
        raise DatasetError(f"dataset file not found: {path}")

    fmt = _infer_format(path, config.format)
    rows = _read_rows(path, fmt, config.encoding)
    if config.limit is not None:
        rows = rows[: config.limit]
    if not rows:
        raise DatasetError(f"dataset {path} contains no samples")

    samples = [_to_sample(row, index, config, path) for index, row in enumerate(rows)]

    seen: set[str] = set()
    duplicates: list[str] = []
    for sample in samples:
        if sample.id in seen:
            duplicates.append(sample.id)
        seen.add(sample.id)
    if duplicates:
        shown = ", ".join(sorted(set(duplicates))[:5])
        raise DatasetError(f"duplicate sample ids in {path}: {shown}")

    return samples


def dataset_fingerprint(samples: list[EvalSample]) -> str:
    """Stable fingerprint for reproducibility / drift detection."""

    payload = json.dumps(
        [sample.model_dump(mode="json") for sample in samples],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
