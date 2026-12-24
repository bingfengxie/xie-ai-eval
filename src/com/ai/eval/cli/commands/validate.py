"""``validate-suite`` command."""

from __future__ import annotations

import argparse
import asyncio
import json

from ...application import EvalPlatform
from ...config import load_suite_config
from ..console import print_validation_outcome


def cmd_validate_suite(args: argparse.Namespace) -> int:
    config = load_suite_config(args.config)
    outcome = asyncio.run(
        EvalPlatform.validate_suite(config, require_all=args.require_all)
    )
    if args.json:
        print(json.dumps(outcome.to_dict(), ensure_ascii=False, indent=2))
    else:
        print_validation_outcome(outcome)
    return outcome.exit_code
