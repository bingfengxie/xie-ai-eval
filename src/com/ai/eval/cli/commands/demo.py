"""``demo`` command."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from ...application import EvalPlatform, RunOutcome
from ...config import load_task_config
from ...errors import EvalError
from ..console import print_outcome, progress_printer


def _find_examples_dir() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "examples" / "configs"
        if candidate.is_dir():
            return parent / "examples"
    raise EvalError("demo configs not found: examples/configs is missing")


def cmd_demo(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).expanduser().resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    examples = _find_examples_dir()
    config_dir = examples / "configs"
    required = [
        config_dir / "react_baseline.yaml",
        config_dir / "react_candidate.yaml",
        config_dir / "rag_baseline.yaml",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise EvalError(
            "demo configs not found (run from a source checkout): " + ", ".join(missing)
        )

    configs = [load_task_config(path) for path in required]
    for config in configs:
        config.output_dir = str(workdir / "runs")

    db_path = workdir / "eval.db"
    platform = EvalPlatform(db_path)
    outcomes: list[RunOutcome] = []
    try:
        for config in configs[:2]:
            outcomes.append(
                asyncio.run(
                    platform.run_task(
                        config,
                        progress=progress_printer(config.name),
                    )
                )
            )
        for outcome in outcomes:
            print_outcome(outcome)
        comparison, artifacts = platform.compare(
            outcomes[0].run.id,
            outcomes[1].run.id,
            output_dir=workdir / "comparisons",
        )
        rag_outcome = asyncio.run(
            platform.run_task(
                configs[2],
                progress=progress_printer(configs[2].name),
            )
        )
    finally:
        platform.close()

    print_outcome(rag_outcome)
    print()
    print("A/B comparison (baseline vs candidate):")
    summary = comparison["summary"]
    print(
        f"  verdict={summary['verdict']} improved={summary['improved_count']} "
        f"regressed={summary['regressed_count']} "
        f"pass_delta={summary['pass_rate_delta']:+.2%}"
    )
    for name, path in artifacts.items():
        print(f"{name}: {path}")
    print(f"Workdir: {workdir}")
    print(f"Database: {db_path}")
    return 0
