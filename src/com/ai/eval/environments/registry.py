"""Environment registry: map config.type strings to Environment factories."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..config import EnvironmentConfig
from ..errors import ConfigError
from .base import Environment
from .noop import NoopEnvironment

_ENVIRONMENT_TYPES: dict[str, Callable[[EnvironmentConfig], Environment]] = {
    "noop": lambda cfg: NoopEnvironment(cfg.options),
}

def register_environment_type(
    name: str, factory: Callable[[EnvironmentConfig], Environment]
) -> None:
    _ENVIRONMENT_TYPES[name] = factory


def get_registered_environment_types() -> list[str]:
    return sorted(_ENVIRONMENT_TYPES)


def build_environment(
    config: EnvironmentConfig, *, store: Any | None = None
) -> Environment:
    key = config.type.strip().lower()
    factory = _ENVIRONMENT_TYPES.get(key)
    if factory is None:
        known = ", ".join(get_registered_environment_types())
        raise ConfigError(
            f"unknown environment type {config.type!r}; known types: {known}"
        )
    environment = factory(config)
    if store is not None:
        attach = getattr(environment, "attach_store", None)
        if callable(attach):
            attach(store)
    return environment
