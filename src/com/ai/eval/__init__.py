"""xie-ai-eval: a lightweight, reproducible AI evaluation platform.

The public convenience API lives in :mod:`com.ai.eval.api`; semantic
sub-packages are importable directly (``config``, ``agent_harness``, ``graders``,
``execution``, ``reporting``, ``storage``, ``application``, ``cli``).
"""

from __future__ import annotations

from .env import load_env_file

load_env_file()

__version__ = "0.1.0"

__all__ = ["__version__"]
