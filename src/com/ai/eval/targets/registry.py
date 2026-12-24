"""Compatibility shim: use ``com.ai.eval.agent_harness.registry``."""

from com.ai.eval.agent_harness.registry import (
    build_agent_harness,
    build_target,
    get_registered_agent_harness_types,
    get_registered_types,
    register_agent_harness_type,
    register_target_type,
)

__all__ = [
    "build_agent_harness",
    "build_target",
    "register_agent_harness_type",
    "register_target_type",
    "get_registered_agent_harness_types",
    "get_registered_types",
]
