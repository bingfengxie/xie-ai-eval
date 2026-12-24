"""Agent harness registry: map harness type strings to factory callables."""

from __future__ import annotations

from typing import Any, Callable

from ..config import AgentHarnessConfig
from ..errors import ConfigError
from .base import AgentHarness

# Registry: target type string -> factory function
# A factory receives a AgentHarnessConfig and returns a AgentHarness instance.
_AGENT_HARNESS_TYPES: dict[str, Callable[[AgentHarnessConfig], AgentHarness]] = {}


def register_agent_harness_type(name: str, factory: Callable[[AgentHarnessConfig], AgentHarness]) -> None:
    """Register a new AgentHarness type.

    Third-party packages can call this at import time to add their own
    AgentHarness implementations, e.g.::

        register_agent_harness_type("custom", lambda cfg: CustomAgentHarness(cfg))
    """
    _AGENT_HARNESS_TYPES[name] = factory


def get_registered_agent_harness_types() -> list[str]:
    """Return the list of currently registered agent harness types (for diagnostics)."""
    return sorted(_AGENT_HARNESS_TYPES.keys())


def build_agent_harness(
    config: AgentHarnessConfig, *, store: Any | None = None
) -> AgentHarness:
    """Instantiate an AgentHarness from its config.type field.

    ``otel`` / ``http`` sub-configs are flattened into ``config.options``
    before calling the registered factory, so AgentHarness implementations only
    need to read ``config.options``.  When ``store`` is supplied it is passed
    through the private ``_store`` option so collector AgentHarnesses can query
    received OTLP traces from the same database as the evaluation run.
    """
    config.options = config.effective_options()
    injected = store is not None
    if injected:
        # Let collector targets reuse the platform store during construction.
        config.options["_store"] = store
    factory = _AGENT_HARNESS_TYPES.get(config.type)
    if factory is None:
        known = ", ".join(get_registered_agent_harness_types()) or "(none registered)"
        raise ConfigError(
            f"unknown agent harness type {config.type!r}; known types: {known}"
        )
    try:
        agent_harness = factory(config)
    finally:
        if injected:
            config.options.pop("_store", None)
    if store is not None:
        attach = getattr(agent_harness, "attach_store", None)
        if callable(attach):
            attach(store)
    return agent_harness


# Temporary compatibility aliases (removed in the contract ticket).
build_target = build_agent_harness
register_target_type = register_agent_harness_type
get_registered_types = get_registered_agent_harness_types
TARGET_TYPES = _AGENT_HARNESS_TYPES
