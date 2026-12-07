"""Tool registry used by agent targets."""

from __future__ import annotations

from langchain_core.tools import BaseTool

from ..errors import ConfigError
from ..retrieval import KnowledgeBase
from .calculator import calculator
from .knowledge_search import make_knowledge_search_tool

AVAILABLE_TOOLS = ("calculator", "knowledge_search")


def build_tools(names: list[str], kb: KnowledgeBase | None = None) -> list[BaseTool]:
    """Instantiate the configured tools, failing fast on unknown names."""

    built: list[BaseTool] = []
    for name in names:
        if name == "calculator":
            built.append(calculator)
        elif name == "knowledge_search":
            if kb is None:
                raise ConfigError(
                    "tool knowledge_search requires target.retriever.knowledge_base"
                )
            built.append(make_knowledge_search_tool(kb))
        else:
            raise ConfigError(
                f"unknown tool {name!r}; available tools: {', '.join(AVAILABLE_TOOLS)}"
            )
    return built
