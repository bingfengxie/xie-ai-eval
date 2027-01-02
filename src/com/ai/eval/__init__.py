"""xie-ai-eval: service-based AI Agent evaluation platform.

Single FastAPI process providing Web pages, REST API, OTLP/HTTP ingestion,
act-agent invocation and scheduled state-machine loops; PostgreSQL is the
single source of truth.  Sub-packages: ``core``, ``domain``, ``suite``,
``run``, ``invoke``, ``ingest``, ``evaluation``, ``scheduler``, ``web``,
``otlp`` and ``llm``.
"""

from __future__ import annotations

from .env import load_env_file

load_env_file()

__version__ = "0.2.0"

__all__ = ["__version__"]
