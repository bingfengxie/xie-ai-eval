"""Compatibility shim: use ``com.ai.eval.agent_harness.http_harness``."""

from com.ai.eval.agent_harness.http_harness import HttpAgentHarness, HttpTarget

__all__ = ["HttpAgentHarness", "HttpTarget"]
