"""Run the reference LangChain ReAct agent outside the evaluation pipeline.

This is the same agent the evaluator tests exercise, exposed here so you can
inspect the Thought / Action / Observation trace directly.

Usage:
    uv run python examples/simple_react_agent.py
    uv run python examples/simple_react_agent.py "What is 19 * 21?"
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from com.ai.eval.config import RetrieverConfig, TargetConfig
from com.ai.eval.domain import EvalSample
from com.ai.eval.targets.react_agent import ReActAgentTarget


async def main(question: str) -> None:
    examples_dir = Path(__file__).resolve().parent
    config = TargetConfig(
        type="react_agent",
        name="simple-react-agent",
        provider="offline",  # replace with openai/anthropic for a real model
        model="offline-react",
        tools=["calculator", "knowledge_search"],
        max_steps=6,
        retriever=RetrieverConfig(
            knowledge_base=str(examples_dir / "knowledge" / "acme_kb.jsonl"),
            top_k=1,
            min_score=0.05,
        ),
    )
    agent = ReActAgentTarget(config)
    result = await agent.run(EvalSample(id="demo", input=question))

    print(f"Question: {question}")
    print(f"Status:   {result.status}")
    print(f"Answer:   {result.output}")
    print(f"Tokens:   {result.total_tokens}")
    print("\nTrace:")
    for step in result.trace.steps:
        print(
            f"  [{step.index}] {step.type:<9} {step.name or '-':<18} {str(step.output)[:100]}"
        )
    if result.trace.tool_calls:
        print("\nTool calls:")
        for call in result.trace.tool_calls:
            print(f"  - {call.name}({call.arguments}) -> {call.output or call.error}")


if __name__ == "__main__":
    query = sys.argv[1] if len(sys.argv) > 1 else "What is 21 * 2?"
    asyncio.run(main(query))
