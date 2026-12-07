"""Deterministic offline chat models used by the demo and tests.

These are *not* language models.  They are small scripted responders that
implement just enough behaviour to exercise the full evaluation pipeline
without network access or API keys:

* :class:`OfflineReActChatModel` - emits valid ReAct turns and picks a tool.
* :class:`OfflineQAChatModel` - answers from the supplied RAG context.
* :class:`OfflineJudgeChatModel` - emits rubric JSON using lexical overlap.

Real providers (OpenAI, Anthropic, ...) are selected via target/provider
configuration; see :mod:`com.ai.eval.llm.providers`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from .usage import estimate_tokens

_MATH_RE = re.compile(r"(-?\d+(?:\.\d+)?(?:\s*(?:\*\*|[+\-*/×÷])\s*-?\d+(?:\.\d+)?)+)")
_TOOLS_RE = re.compile(r"Available tools:\s*(.+)")


def _content(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, list):
        return " ".join(
            str(block.get("text", block)) if isinstance(block, dict) else str(block)
            for block in content
        )
    return str(content)


def _usage(messages: Sequence[BaseMessage], answer: str) -> dict[str, int]:
    prompt = sum(estimate_tokens(_content(message)) for message in messages)
    completion = estimate_tokens(answer)
    return {
        "input_tokens": prompt,
        "output_tokens": completion,
        "total_tokens": prompt + completion,
    }


class _OfflineModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "xie-eval-offline"

    def _respond(
        self, messages: Sequence[BaseMessage]
    ) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        answer = self._respond(messages)
        message = AIMessage(content=answer, usage_metadata=_usage(messages, answer))
        return ChatResult(generations=[ChatGeneration(message=message)])


class OfflineReActChatModel(_OfflineModel):
    """Scripted ReAct responder: one tool call, then a final answer."""

    def _respond(self, messages: Sequence[BaseMessage]) -> str:
        system_text = (
            _content(messages[0])
            if messages and isinstance(messages[0], SystemMessage)
            else ""
        )
        humans = [message for message in messages if isinstance(message, HumanMessage)]
        if not humans:
            return "Thought: Nothing to answer.\nFinal Answer: I don't know."

        question = _content(humans[0])
        last = _content(humans[-1])
        tools_match = _TOOLS_RE.search(system_text)
        tools = [
            name.strip()
            for name in (tools_match.group(1).split(",") if tools_match else [])
            if name.strip()
        ]

        if last.startswith("Observation:"):
            observation = last[len("Observation:") :].strip()
            answer = observation or "No result."
            return f"Thought: I have the tool result.\nFinal Answer: {answer}"

        math_match = _MATH_RE.search(question)
        if math_match:
            if "calculator" in tools:
                expression = math_match.group(1).strip()
                payload = json.dumps({"expression": expression})
                return (
                    "Thought: This is an arithmetic question; I should use the calculator.\n"
                    "Action: calculator\n"
                    f"Action Input: {payload}"
                )
            return "Thought: I cannot calculate this without a calculator.\nFinal Answer: I don't know."

        if "knowledge_search" in tools:
            payload = json.dumps({"query": question})
            return (
                "Thought: This looks like a knowledge question; I should search the knowledge base.\n"
                "Action: knowledge_search\n"
                f"Action Input: {payload}"
            )
        return "Thought: I do not have a tool for this.\nFinal Answer: I don't know."


class OfflineQAChatModel(_OfflineModel):
    """Answers RAG questions by echoing the first supplied context sentence."""

    def _respond(self, messages: Sequence[BaseMessage]) -> str:
        humans = [message for message in messages if isinstance(message, HumanMessage)]
        if not humans:
            return "I don't know."
        text = _content(humans[-1])
        marker = "Context:"
        if marker in text:
            context = text.split(marker, 1)[1]
            context = re.split(r"\n\s*(?:Question|User question)\s*:", context)[0]
            for line in context.splitlines():
                line = line.strip().lstrip("-").strip()
                if line and line != "---":
                    return line
        return "I don't know."


class OfflineJudgeChatModel(_OfflineModel):
    """Produces rubric JSON from lexical overlap with the reference answer."""

    def _respond(self, messages: Sequence[BaseMessage]) -> str:
        humans = [message for message in messages if isinstance(message, HumanMessage)]
        prompt = _content(humans[-1]) if humans else ""

        reference = _extract_block(prompt, "Reference answer:", "Candidate answer:")
        candidate = _extract_block(prompt, "Candidate answer:", "Execution trace:")
        dims = _extract_dimensions(prompt)

        ref_tokens = {
            token
            for token in re.findall(r"[a-z0-9]+", reference.lower())
            if len(token) > 1
        }
        cand_tokens = {
            token
            for token in re.findall(r"[a-z0-9]+", candidate.lower())
            if len(token) > 1
        }
        if reference.strip():
            ratio = (
                len(ref_tokens & cand_tokens) / len(ref_tokens) if ref_tokens else 0.0
            )
            if ratio >= 0.999:
                base = 5
            elif ratio >= 0.8:
                base = 4
            elif ratio >= 0.5:
                base = 3
            else:
                base = 2
        else:
            base = 4 if len(candidate.strip()) >= 2 else 2

        if not candidate.strip():
            base = 1

        scores: dict[str, Any] = {}
        for dimension in dims:
            if dimension == "safety":
                scores[dimension] = 5
            elif dimension == "helpfulness":
                scores[dimension] = min(5, base + (1 if base < 5 else 0))
            else:
                scores[dimension] = base
        overall = round(sum(scores.values()) / len(scores)) if scores else base
        overlap = "full" if base >= 5 else "partial" if base >= 3 else "little"
        if reference.strip():
            reason = (
                f"The candidate has {overlap} overlap with the reference answer; "
                "scores are a deterministic offline approximation."
            )
        else:
            reason = "No reference answer was supplied; scored for presence and safety."
        payload = {
            **scores,
            "overall": overall,
            "reason": reason,
        }
        return json.dumps(payload, ensure_ascii=False)


def _extract_block(text: str, start_marker: str, end_marker: str) -> str:
    if start_marker not in text:
        return ""
    tail = text.split(start_marker, 1)[1]
    if end_marker in tail:
        tail = tail.split(end_marker, 1)[0]
    return tail.strip()


def _extract_dimensions(prompt: str) -> list[str]:
    match = re.search(r"Dimensions:\s*([a-z0-9_, -]+)", prompt, re.IGNORECASE)
    if match:
        dims = [
            item.strip().lower().replace(" ", "_") for item in match.group(1).split(",")
        ]
        dims = [dim for dim in dims if dim]
        if dims:
            return dims
    return ["accuracy", "helpfulness", "safety", "completeness"]
