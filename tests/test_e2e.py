from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from com.ai.eval.application import EvalPlatform
from com.ai.eval.cli import main
from com.ai.eval.config import (
    AlertingConfig,
    ConcurrencyConfig,
    DatasetConfig,
    EvaluatorConfig,
    RetrieverConfig,
    TargetConfig,
    TaskConfig,
)
from com.ai.eval.errors import EvalError
from tests.support import write_jsonl


def _agent_assets(tmp_path: Path) -> tuple[Path, Path]:
    kb = write_jsonl(
        tmp_path / "kb.jsonl",
        [
            {
                "id": "doc-founder",
                "title": "Acme founder",
                "text": "Acme Corp was founded by Jane Doe.",
            },
            {
                "id": "doc-hq",
                "title": "Acme HQ",
                "text": "Acme Corp is headquartered in Berlin.",
            },
            {
                "id": "doc-products",
                "title": "Acme products",
                "text": "Acme Corp sells robots.",
            },
        ],
    )
    dataset = write_jsonl(
        tmp_path / "agent.jsonl",
        [
            {
                "id": "m1",
                "input": "What is 2 * 3?",
                "expected": "6",
                "metadata": {"expected_tools": ["calculator"]},
            },
            {
                "id": "m2",
                "input": "What is 10 / 2?",
                "expected": "5",
                "metadata": {"expected_tools": ["calculator"]},
            },
            {
                "id": "k1",
                "input": "Who founded Acme Corp?",
                "expected": "Jane Doe",
                "metadata": {"expected_tools": ["knowledge_search"]},
            },
            {
                "id": "k2",
                "input": "Where is Acme Corp headquartered?",
                "expected": "Berlin",
                "metadata": {"expected_tools": ["knowledge_search"]},
            },
        ],
    )
    return dataset, kb


def _agent_config(
    tmp_path: Path,
    dataset: Path,
    kb: Path,
    *,
    name: str,
    tools: list[str],
    alerts: dict[str, float] | None = None,
    webhook_url: str | None = None,
) -> TaskConfig:
    return TaskConfig(
        name=name,
        dataset=DatasetConfig(path=str(dataset)),
        target=TargetConfig(
            type="react_agent",
            name=f"{name}-target",
            provider="offline",
            tools=tools,
            max_steps=4,
            retriever=RetrieverConfig(knowledge_base=str(kb), top_k=2, min_score=0.05),
        ),
        evaluators=[
            EvaluatorConfig(type="contains", name="answer", required=True),
            EvaluatorConfig(type="tool_call", name="tool_usage", required=True),
            EvaluatorConfig(
                type="llm_judge",
                name="quality",
                required=False,
                params={"provider": "offline"},
            ),
        ],
        concurrency=ConcurrencyConfig(shards=2, max_concurrency=2),
        alerting=AlertingConfig(
            thresholds=alerts or {"answer": 0.9},
            webhook_url=webhook_url,
        ),
        output_dir=str(tmp_path / "reports"),
    )


def test_platform_run_compare_and_export(tmp_path: Path) -> None:
    dataset, kb = _agent_assets(tmp_path)
    baseline_config = _agent_config(
        tmp_path, dataset, kb, name="baseline", tools=["calculator", "knowledge_search"]
    )
    candidate_config = _agent_config(
        tmp_path, dataset, kb, name="candidate", tools=["knowledge_search"]
    )
    db_path = tmp_path / "eval.db"

    with EvalPlatform(db_path) as platform:
        baseline = asyncio.run(platform.run_task(baseline_config))
        candidate = asyncio.run(platform.run_task(candidate_config))

        assert baseline.run.status == "completed"
        assert baseline.run.summary is not None
        assert baseline.run.summary.passed == 4
        assert baseline.run.summary.pass_rate == 1.0
        for artifact in baseline.artifacts.values():
            assert Path(artifact).exists()

        assert candidate.run.summary is not None
        assert candidate.run.summary.passed == 2
        assert candidate.run.summary.pass_rate == 0.5
        assert candidate.run.summary.alerts
        assert platform.get_run("missing") is None

        comparison, artifacts = platform.compare(
            baseline.run.id, candidate.run.id, output_dir=tmp_path / "comparisons"
        )
        assert comparison["summary"]["regressed_count"] == 2
        assert comparison["summary"]["improved_count"] == 0
        assert comparison["summary"]["verdict"] == "regression"
        assert Path(artifacts["comparison_md"]).exists()
        assert Path(artifacts["comparison_html"]).exists()
        assert Path(artifacts["comparison_json"]).exists()

        badcases_path = platform.export_badcases(
            candidate.run.id, output=tmp_path / "regression.jsonl"
        )
        lines = Path(badcases_path).read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2
        assert {json.loads(line)["id"] for line in lines} == {"m1", "m2"}

        regenerated = platform.write_reports(
            baseline.run.id, output_dir=tmp_path / "regenerated", formats=("md", "csv")
        )
        assert set(regenerated) == {"report_md", "samples_csv", "metrics_csv"}

        with pytest.raises(EvalError, match="different runs"):
            platform.compare(baseline.run.id, baseline.run.id)
        with pytest.raises(EvalError, match="not found"):
            platform.compare("missing", candidate.run.id)

        stored = platform.get_run(baseline.run.id)
        assert stored is not None
        assert stored.config["_dataset"]["samples"] == 4
        assert stored.config["target"]["provider"] == "offline"


def test_webhook_is_sent_when_alert_fires(tmp_path: Path) -> None:
    dataset, kb = _agent_assets(tmp_path)
    config = _agent_config(
        tmp_path,
        dataset,
        kb,
        name="alerting",
        tools=["knowledge_search"],
        alerts={"answer": 0.99},
        webhook_url="https://example.invalid/hook",
    )
    sent: list[tuple[str, dict]] = []
    with EvalPlatform(
        tmp_path / "eval.db",
        webhook_sender=lambda url, payload: sent.append((url, payload)),
    ) as platform:
        outcome = asyncio.run(platform.run_task(config))
    assert outcome.alerts
    assert sent
    assert sent[0][0] == "https://example.invalid/hook"
    assert sent[0][1]["run_id"] == outcome.run.id
    assert sent[0][1]["alerts"]


def test_run_tasks_uses_priority_scheduler(tmp_path: Path) -> None:
    dataset, kb = _agent_assets(tmp_path)
    configs = [
        _agent_config(tmp_path, dataset, kb, name="low", tools=["knowledge_search"]),
        _agent_config(
            tmp_path, dataset, kb, name="high", tools=["calculator", "knowledge_search"]
        ),
    ]
    configs[0].priority = 1
    configs[1].priority = 9
    with EvalPlatform(tmp_path / "eval.db") as platform:
        outcomes = asyncio.run(
            platform.run_tasks(configs, workers=1, write_reports=False)
        )
    assert {outcome.run.task_name for outcome in outcomes} == {"low", "high"}
    assert len(outcomes) == 2


def _direct_config(
    tmp_path: Path, *, expected: str, name: str, threshold: float = 1.0
) -> Path:
    dataset = write_jsonl(
        tmp_path / f"{name}.jsonl",
        [{"id": "s1", "input": "Say something", "expected": expected}],
    )
    config_path = tmp_path / f"{name}.yaml"
    config_path.write_text(
        f"""
name: {name}
dataset:
  path: {dataset.name}
target:
  type: model
  provider: offline
evaluators:
  - type: contains
    name: answer
output_dir: out-{name}
concurrency: {{shards: 1, max_concurrency: 1}}
alerting:
  thresholds: {{answer: {threshold}}}
""",
        encoding="utf-8",
    )
    return config_path


def test_cli_run_list_show_report_badcases(tmp_path: Path, capsys) -> None:
    db = tmp_path / "cli.db"
    config = _direct_config(tmp_path, expected="I don't know.", name="passing")

    exit_code = main(["--db", str(db), "run", "-c", str(config), "--quiet", "--json"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    run_id = payload[0]["run_id"]
    assert payload[0]["status"] == "completed"
    assert payload[0]["summary"]["pass_rate"] == 1.0

    assert main(["--db", str(db), "list-runs", "--json"]) == 0
    runs = json.loads(capsys.readouterr().out)
    assert runs[0]["id"] == run_id

    assert main(["--db", str(db), "show-run", run_id, "--json"]) == 0
    detail = json.loads(capsys.readouterr().out)
    assert detail["id"] == run_id
    assert len(detail["samples"]) == 1

    out_dir = tmp_path / "regen"
    assert (
        main(
            [
                "--db",
                str(db),
                "report",
                run_id,
                "--formats",
                "md,html",
                "--out-dir",
                str(out_dir),
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "report_md" in output
    assert (out_dir / "report.md").exists()

    badcases_path = tmp_path / "badcases.jsonl"
    assert main(["--db", str(db), "badcases", run_id, "-o", str(badcases_path)]) == 0
    assert "exported 0 sample(s)" in capsys.readouterr().out
    assert badcases_path.exists()

    assert main(["--db", str(db), "show-run", "missing"]) == 2
    assert "run not found" in capsys.readouterr().err


def test_cli_fail_on_alert(tmp_path: Path, capsys) -> None:
    db = tmp_path / "cli.db"
    config = _direct_config(tmp_path, expected="impossible answer", name="failing")

    exit_code = main(
        ["--db", str(db), "run", "-c", str(config), "--quiet", "--fail-on-alert"]
    )
    assert exit_code == 3
    assert "ALERT" in capsys.readouterr().err


def test_cli_compare_and_badcases_for_failures(tmp_path: Path, capsys) -> None:
    db = tmp_path / "cli.db"
    passing = _direct_config(tmp_path, expected="I don't know.", name="p1")
    failing = _direct_config(tmp_path, expected="nope", name="p2")
    assert main(["--db", str(db), "run", "-c", str(passing), "--quiet", "--json"]) == 0
    baseline_id = json.loads(capsys.readouterr().out)[0]["run_id"]
    assert main(["--db", str(db), "run", "-c", str(failing), "--quiet", "--json"]) == 0
    candidate_id = json.loads(capsys.readouterr().out)[0]["run_id"]

    comparison_dir = tmp_path / "cli-comparisons"
    assert (
        main(
            [
                "--db",
                str(db),
                "compare",
                baseline_id,
                candidate_id,
                "--out-dir",
                str(comparison_dir),
                "--json",
            ]
        )
        == 0
    )
    comparison = json.loads(capsys.readouterr().out)
    assert (
        comparison_dir / f"{baseline_id}__vs__{candidate_id}" / "comparison.md"
    ).exists()
    assert comparison["summary"]["regressed_count"] == 1
    assert comparison["summary"]["verdict"] == "regression"

    output = tmp_path / "fail_badcases.jsonl"
    assert main(["--db", str(db), "badcases", candidate_id, "-o", str(output)]) == 0
    assert "exported 1 sample(s)" in capsys.readouterr().out
    assert len(output.read_text(encoding="utf-8").strip().splitlines()) == 1

    assert main(["--db", str(db), "compare", "missing", candidate_id]) == 2


def test_cli_demo(tmp_path: Path, capsys) -> None:
    exit_code = main(["demo", "--workdir", str(tmp_path / "demo")])
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "verdict=regression" in output
    assert (tmp_path / "demo" / "eval.db").exists()
