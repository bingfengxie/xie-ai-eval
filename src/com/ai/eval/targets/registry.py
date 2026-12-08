"""Target registry: map target.type strings to factory callables."""

from __future__ import annotations

from typing import Callable

from ..config import TargetConfig
from ..errors import ConfigError
from .base import BaseTarget

# Registry: target type string -> factory function
# A factory receives a TargetConfig and returns a BaseTarget instance.
_TARGET_TYPES: dict[str, Callable[[TargetConfig], BaseTarget]] = {}


def register_target_type(name: str, factory: Callable[[TargetConfig], BaseTarget]) -> None:
    """Register a new Target type.

    Third-party packages can call this at import time to add their own
    Target implementations, e.g.::

        register_target_type("custom", lambda cfg: CustomTarget(cfg))
    """
    _TARGET_TYPES[name] = factory


def get_registered_types() -> list[str]:
    """Return the list of currently registered target types (for diagnostics)."""
    return sorted(_TARGET_TYPES.keys())


def build_target(config: TargetConfig) -> BaseTarget:
    """Instantiate a Target from its config.type field.

    ``otel`` / ``http`` sub-configs are flattened into ``config.options``
    before calling the registered factory, so Target implementations only
    need to read ``config.options``.
    """
    config.options = config.effective_options()
    factory = _TARGET_TYPES.get(config.type)
    if factory is None:
        known = ", ".join(get_registered_types()) or "(none registered)"
        raise ConfigError(
            f"unknown target type {config.type!r}; known types: {known}"
        )
    return factory(config)
