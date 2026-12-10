"""Allow ``python -m com.ai.eval.cli`` to behave like the ``xie-eval`` script."""

from .main import main

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
