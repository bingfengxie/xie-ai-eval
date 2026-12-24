"""Agent access-pattern implementations and their registry."""

from .base import AgentHarness, BaseTarget
from .registry import build_target, get_registered_types, register_target_type

# Built-in implementations registered on import
from .otel_target import OtelTarget
from .http_target import HttpTarget

register_target_type("otel", lambda cfg: OtelTarget(cfg))
register_target_type("http", lambda cfg: HttpTarget(cfg))

__all__ = [
    "AgentHarness",
    "BaseTarget",
    "OtelTarget",
    "HttpTarget",
    "build_target",
    "register_target_type",
    "get_registered_types",
]
