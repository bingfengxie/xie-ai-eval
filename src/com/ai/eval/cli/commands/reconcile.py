"""``reconcile`` command: attach delayed HITL approvals to pending samples."""

from __future__ import annotations

import argparse
import asyncio
import json

from ...application import EvalPlatform
from ..context import platform_from_args


def cmd_reconcile(args: argparse.Namespace) -> int:
    platform: EvalPlatform = platform_from_args(args)
    try:
        outcome = asyncio.run(
            platform.reconcile_run(
                args.run_id,
                watch=args.watch,
                interval_s=args.interval,
                write_reports=not args.no_report,
            )
        )
    finally:
        platform.close()
    print(json.dumps(outcome, ensure_ascii=False, indent=2))
    return 0
