"""LangChain tools available to the demo ReAct agent."""

from __future__ import annotations

import ast
import math
from typing import Any

from langchain_core.tools import BaseTool, tool

from ..errors import ConfigError
from .knowledge import KnowledgeBase

MAX_EXPRESSION_LENGTH = 200
MAX_ABS_RESULT = 1e100


class UnsafeExpression(ValueError):
    pass


def _number(value: Any) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnsafeExpression("only numeric literals are allowed")
    return value


def safe_eval(expression: str) -> float | int:
    """Evaluate a basic arithmetic expression without using ``eval`` powers.

    Only numbers, parentheses, unary signs and arithmetic operators are
    accepted.  This prevents arbitrary code execution from model output.
    """

    if not isinstance(expression, str) or not expression.strip():
        raise UnsafeExpression("empty expression")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise UnsafeExpression("expression too long")

    normalized = expression.replace("×", "*").replace("÷", "/").replace("^", "**")
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise UnsafeExpression(f"invalid expression: {expression!r}") from exc

    def visit(node: ast.AST) -> float | int:
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant):
            return _number(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp):
            left = visit(node.left)
            right = visit(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise UnsafeExpression("division by zero")
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                if right == 0:
                    raise UnsafeExpression("division by zero")
                return left // right
            if isinstance(node.op, ast.Mod):
                if right == 0:
                    raise UnsafeExpression("division by zero")
                return left % right
            if isinstance(node.op, ast.Pow):
                if abs(right) > 1000:
                    raise UnsafeExpression("exponent too large")
                return left**right
        raise UnsafeExpression(f"unsupported syntax: {type(node).__name__}")

    result = visit(tree)
    if isinstance(result, complex) or not math.isfinite(float(result)):
        raise UnsafeExpression("result is not a finite real number")
    if abs(float(result)) > MAX_ABS_RESULT:
        raise UnsafeExpression("result too large")
    return result


def format_number(value: float | int) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)


@tool
def calculator(expression: str) -> str:
    """Evaluate basic arithmetic. Input: expression such as "12 * 7" or "2 ** 10"."""

    return format_number(safe_eval(expression))


def make_knowledge_search_tool(kb: KnowledgeBase) -> BaseTool:
    @tool("knowledge_search")
    def knowledge_search(query: str) -> str:
        """Search the internal knowledge base. Input: a natural language query."""
        hits = kb.search(query, top_k=1, min_score=0.05)
        if not hits:
            return "No relevant document found."
        return hits[0].text

    return knowledge_search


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
            available = "calculator, knowledge_search"
            raise ConfigError(f"unknown tool {name!r}; available tools: {available}")
    return built
