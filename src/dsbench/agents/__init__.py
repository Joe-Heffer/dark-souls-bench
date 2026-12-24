"""Agents that play the game: model adapters and non-LLM baselines."""

from __future__ import annotations

from typing import Any

from .base import DEFAULT_DECISION_TIMEOUT_S, Agent


def make_agent(name: str, **kwargs: Any) -> Agent:
    timeout_s = kwargs.get("decision_timeout_s") or DEFAULT_DECISION_TIMEOUT_S
    if name == "random":
        from .random_agent import RandomAgent

        return RandomAgent(seed=kwargs.get("seed", 0))
    if name == "scripted":
        from .scripted import ScriptedAgent

        return ScriptedAgent()
    if name == "claude":
        from .claude import ClaudeAgent

        return ClaudeAgent(
            model=kwargs.get("model") or "claude-opus-5-5",
            effort=kwargs.get("effort") or "low",
            frames_in_context=kwargs.get("frames_in_context", 2),
            use_fallbacks=kwargs.get("use_fallbacks", True),
            decision_timeout_s=timeout_s,
            thinking_summaries=kwargs.get("thinking_summaries", False),
        )
    if name == "openrouter":
        from .openrouter import OpenRouterAgent

        return OpenRouterAgent(
            model=kwargs.get("model") or "",
            effort=kwargs.get("effort"),
            frames_in_context=kwargs.get("frames_in_context", 2),
            decision_timeout_s=timeout_s,
        )
    if name == "openrouter-decision":
        from .openrouter_decision import OpenRouterDecisionAgent

        return OpenRouterDecisionAgent(
            model=kwargs.get("model") or "",
            frames_in_context=kwargs.get("frames_in_context", 2),
            decision_timeout_s=timeout_s,
        )
    if name == "openai":
        from .openai import OpenAIAgent

        return OpenAIAgent(
            model=kwargs.get("model") or "",
            effort=kwargs.get("effort"),
            frames_in_context=kwargs.get("frames_in_context", 2),
            decision_timeout_s=timeout_s,
            base_url=kwargs.get("base_url"),
        )
    from .openai_compat import PROVIDERS, ChatCompletionsAgent

    if name in PROVIDERS:
        return ChatCompletionsAgent(
            PROVIDERS[name],
            model=kwargs.get("model") or "",
            effort=kwargs.get("effort"),
            frames_in_context=kwargs.get("frames_in_context", 2),
            decision_timeout_s=timeout_s,
            base_url=kwargs.get("base_url"),
        )
    raise ValueError(f"unknown agent {name!r}")


__all__ = ["Agent", "make_agent"]
