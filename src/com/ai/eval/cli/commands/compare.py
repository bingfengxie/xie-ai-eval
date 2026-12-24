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
            f"Baseline:  {base['run_id']}  "
            f"trial_pass={pct(base['trial_pass_rate'])}  "
            f"task_pass={pct(base['task_pass_rate'])}  "
            f"score={base['overall_score']:.4f}"
        )
        print(
            f"Candidate: {cand['run_id']}  "
            f"trial_pass={pct(cand['trial_pass_rate'])}  "
            f"task_pass={pct(cand['task_pass_rate'])}  "
            f"score={cand['overall_score']:.4f}"
        )
        print(
            f"Delta:     trial_pass={summary['trial_pass_rate_delta']:+.2%}  "
            f"task_pass={summary['task_pass_rate_delta']:+.2%}  "
            f"score={summary['overall_score_delta']:+.4f}  "
            f"verdict={summary['verdict']}"
        )
        print(
            f"Tasks:     improved={summary['improved_count']}  "
            f"regressed={summary['regressed_count']}  "
            f"unchanged={summary['unchanged_count']}"
        )
        for row in comparison.get("pass_metrics", []):
            k = row["k"]
            print(
                f"pass@{k}: baseline={pct(row['baseline_pass_at_k'])}  "
                f"candidate={pct(row['candidate_pass_at_k'])}  "
                f"delta={row['pass_at_k_delta']:+.2%}  |  "
                f"pass^{k}: baseline={pct(row['baseline_pass_pow_k'])}  "
                f"candidate={pct(row['candidate_pass_pow_k'])}  "
                f"delta={row['pass_pow_k_delta']:+.2%}"
            )
        for name, path in artifacts.items():
            print(f"{name}: {path}")
    if args.fail_on_regression and summary["verdict"] == "regression":
        return 3
    return 0
