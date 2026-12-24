"""Agent harness implementations and their registry."""

from .base import AgentHarness, BaseTarget
from .registry import (
    build_agent_harness,
    build_target,
    get_registered_agent_harness_types,
    get_registered_types,
    register_agent_harness_type,
    register_target_type,
)

# Built-in implementations registered on import
from .otel_harness import OtelAgentHarness, OtelTarget
from .http_harness import HttpAgentHarness, HttpTarget

register_agent_harness_type("otel", lambda cfg: OtelAgentHarness(cfg))
register_agent_harness_type("http", lambda cfg: HttpAgentHarness(cfg))

__all__ = [
    "AgentHarness",
    "BaseTarget",
    "OtelAgentHarness",
    "OtelTarget",
    "HttpAgentHarness",
    "HttpTarget",
    "build_agent_harness",
    "build_target",
    "register_agent_harness_type",
    "register_target_type",
    "get_registered_agent_harness_types",
    "get_registered_types",
]
