"""Environment protocol, registry and default no-op implementation."""

from .base import (
    Environment,
    bind_environment,
    current_environment,
    reset_environment,
)
from .noop import NoopEnvironment
from .registry import (
    build_environment,
    get_registered_environment_types,
    register_environment_type,
)

__all__ = [
    "Environment",
    "NoopEnvironment",
    "bind_environment",
    "build_environment",
    "current_environment",
    "get_registered_environment_types",
    "register_environment_type",
    "reset_environment",
]
