"""Agent harness implementations and their registry."""

from .base import AgentHarness
from .registry import (
    build_agent_harness,
    get_registered_agent_harness_types,
    register_agent_harness_type,
)

# Built-in implementations registered on import
from .http_harness import HttpAgentHarness
from .otel_harness import OtelAgentHarness

register_agent_harness_type("otel", lambda cfg: OtelAgentHarness(cfg))
register_agent_harness_type("http", lambda cfg: HttpAgentHarness(cfg))

__all__ = [
    "AgentHarness",
    "OtelAgentHarness",
    "HttpAgentHarness",
    "build_agent_harness",
    "register_agent_harness_type",
    "get_registered_agent_harness_types",
]
