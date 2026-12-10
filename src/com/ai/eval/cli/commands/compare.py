"""``compare`` command."""

from __future__ import annotations

import argparse
import json

from ..console import pct
from ..context import platform_from_args


def cmd_compare(args: argparse.Namespace) -> int:
    platform = platform_from_args(args)
    try:
        comparison, artifacts = platform.compare(
            args.baseline, args.candidate, output_dir=args.out_dir
        )
    finally:
        platform.close()

    summary = comparison["summary"]
    if args.json:
        print(json.dumps(comparison, ensure_ascii=False, indent=2))
    else:
        base = comparison["baseline"]
        cand = comparison["candidate"]
        print(
            f"Baseline:  {base['run_id']}  pass={pct(base['pass_rate'])}  score={base['overall_score']:.4f}"
        )
        print(
            f"Candidate: {cand['run_id']}  pass={pct(cand['pass_rate'])}  score={cand['overall_score']:.4f}"
        )
        print(
            f"Delta:     pass={summary['pass_rate_delta']:+.2%}  "
            f"score={summary['overall_score_delta']:+.4f}  "
            f"verdict={summary['verdict']}"
        )
        print(
            f"Samples:   improved={summary['improved_count']}  "
            f"regressed={summary['regressed_count']}  "
            f"unchanged={summary['unchanged_count']}"
        )
        for name, path in artifacts.items():
            print(f"{name}: {path}")
    if args.fail_on_regression and summary["verdict"] == "regression":
        return 3
    return 0
