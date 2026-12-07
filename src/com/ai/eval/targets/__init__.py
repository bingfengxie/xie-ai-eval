"""Systems under test and their registry."""

from .base import BaseTarget
from .model import DirectModelTarget
from .rag import RAGTarget
from .react_agent import ReActAgentTarget
from .registry import build_target

__all__ = [
    "BaseTarget",
    "DirectModelTarget",
    "RAGTarget",
    "ReActAgentTarget",
    "build_target",
]
