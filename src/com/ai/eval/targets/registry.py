"""Target registry: map target.type to an implementation."""

from __future__ import annotations

from ..config import TargetConfig
from ..errors import ConfigError
from .base import BaseTarget
from .model import DirectModelTarget
from .rag import RAGTarget
from .react_agent import ReActAgentTarget


def build_target(config: TargetConfig) -> BaseTarget:
    if config.type == "model":
        return DirectModelTarget(config)
    if config.type == "rag":
        return RAGTarget(config)
    if config.type == "react_agent":
        return ReActAgentTarget(config)
    raise ConfigError(f"unknown target type {config.type!r}")
