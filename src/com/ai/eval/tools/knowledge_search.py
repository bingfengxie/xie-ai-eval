"""Knowledge-base search tool for the ReAct agent."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from ..retrieval import KnowledgeBase


def make_knowledge_search_tool(kb: KnowledgeBase) -> BaseTool:
    @tool("knowledge_search")
    def knowledge_search(query: str) -> str:
        """Search the internal knowledge base. Input: a natural language query."""
        hits = kb.search(query, top_k=1, min_score=0.05)
        if not hits:
            return "No relevant document found."
        return hits[0].text

    return knowledge_search
