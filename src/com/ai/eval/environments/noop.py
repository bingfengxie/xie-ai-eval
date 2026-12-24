"""Default no-op Environment preserving existing AgentHarness behavior."""

from __future__ import annotations

from .base import Environment


class NoopEnvironment(Environment):
    type = "noop"
