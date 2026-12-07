from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from com.ai.eval.config import DatasetConfig
from com.ai.eval.datasets import dataset_fingerprint, load_dataset
from com.ai.eval.errors import DatasetError
from tests.support import write_jsonl


def test_load_jsonl_defaults(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "data.jsonl",
        [
            {
                "id": "a",
                "input": "hello",
                "expected": "world",
                "context": ["ctx"],
                "metadata": {"x": 1},
            },
            {"input": "no id"},
        ],
    )
    samples = load_dataset(DatasetConfig(path=str(path)))
    assert len(samples) == 2
    assert samples[0].id == "a"
    assert samples[0].context == ["ctx"]
    assert samples[1].id == "row-2"


def test_load_json_list_and_samples_key(tmp_path: Path) -> None:
    rows = [{"id": "a", "input": "q"}]
    list_path = tmp_path / "list.json"
    list_path.write_text(json.dumps(rows), encoding="utf-8")
    wrapped_path = tmp_path / "wrapped.json"
    wrapped_path.write_text(json.dumps({"samples": rows}), encoding="utf-8")
    assert load_dataset(DatasetConfig(path=str(list_path)))[0].input == "q"
    assert load_dataset(DatasetConfig(path=str(wrapped_path)))[0].input == "q"


def test_load_yaml_and_custom_fields(tmp_path: Path) -> None:
    path = tmp_path / "data.yaml"
    path.write_text(
        yaml.safe_dump(
            [{"key": "id-1", "question": "q", "answer": "a", "meta": {"m": 1}}]
        ),
        encoding="utf-8",
    )
    config = DatasetConfig(
        path=str(path),
        id_field="key",
        input_field="question",
        expected_field="answer",
        metadata_field="meta",
    )
    sample = load_dataset(config)[0]
    assert sample.id == "id-1"
    assert sample.input == "q"
    assert sample.expected == "a"
    assert sample.metadata == {"m": 1}


def test_limit(tmp_path: Path, dataset_path: Path) -> None:
    samples = load_dataset(DatasetConfig(path=str(dataset_path), limit=2))
    assert [sample.id for sample in samples] == ["s1", "s2"]


def test_missing_input_field(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "bad.jsonl", [{"id": "a", "expected": 1}])
    with pytest.raises(DatasetError, match="missing input field"):
        load_dataset(DatasetConfig(path=str(path)))


def test_duplicate_ids(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "dup.jsonl", [{"id": "a", "input": "1"}, {"id": "a", "input": "2"}]
    )
    with pytest.raises(DatasetError, match="duplicate sample ids"):
        load_dataset(DatasetConfig(path=str(path)))


def test_non_object_row(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text("[1, 2]\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="not an object"):
        load_dataset(DatasetConfig(path=str(path)))


def test_metadata_must_be_object(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "bad.jsonl", [{"id": "a", "input": "q", "metadata": [1]}]
    )
    with pytest.raises(DatasetError, match="metadata must be an object"):
        load_dataset(DatasetConfig(path=str(path)))


def test_invalid_jsonl_line(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"id": "a", "input": "q"}\nnot-json\n', encoding="utf-8")
    with pytest.raises(DatasetError, match="invalid JSONL"):
        load_dataset(DatasetConfig(path=str(path)))


def test_unknown_extension_requires_format(tmp_path: Path) -> None:
    path = tmp_path / "data.txt"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(DatasetError, match="cannot infer dataset format"):
        load_dataset(DatasetConfig(path=str(path)))


def test_empty_dataset_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.jsonl"
    path.write_text("\n\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="contains no samples"):
        load_dataset(DatasetConfig(path=str(path)))


def test_fingerprint_is_stable_and_sensitive(dataset_path: Path) -> None:
    config = DatasetConfig(path=str(dataset_path))
    first = load_dataset(config)
    second = load_dataset(config)
    assert dataset_fingerprint(first) == dataset_fingerprint(second)
    assert dataset_fingerprint(first[:2]) != dataset_fingerprint(first)
