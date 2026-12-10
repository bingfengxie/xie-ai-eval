"""CLI entry point and error handling."""

from __future__ import annotations

import logging
import sys

from ..errors import EvalError
from ..logging_setup import configure_logging
from .parser import build_parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    log_dir = configure_logging(
        level=getattr(args, "log_level", None),
        log_dir=getattr(args, "log_dir", None),
    )
    logger = logging.getLogger("com.ai.eval.cli")
    logger.info(
        "command received command=%s dsn=%s log_dir=%s",
        args.command,
        "provided" if getattr(args, "dsn", None) else "env/default",
        log_dir,
    )
    try:
        return int(args.func(args))
    except EvalError as exc:
        logger.error("command failed command=%s error=%s", args.command, exc)
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - unexpected failures must reach the log
        logger.exception("command crashed command=%s", args.command)
        raise
    except KeyboardInterrupt:
        logger.warning("command interrupted command=%s", args.command)
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
