"""OpenAI adapter, using the Responses API.

Current OpenAI models do not accept function tools together with reasoning on
Chat Completions, so this agent does not share that request format. Requests are
stateless (`store` is off).
"""

from __future__ import annotations

import base64
from typing import Any

from ..telemetry import jsonable
from ..types import WAIT, AgentDecision, Observation
from .base import DEFAULT_DECISION_TIMEOUT_S, labelled_frames
from .claude import CAMPAIGN_PROMPT, SYSTEM_PROMPT
from .openai_compat import (
    CHECK_TIMEOUT_S,
    ChatCompletionsAgent,
    Provider,
    chat_tool,
    probe_observation,
)

PROVIDER = Provider("openai", "https://api.openai.com/v1", "OPENAI_API_KEY")

# USD per million tokens: input, output, cache write (30 min), cache read.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "gpt-6.3-astra": (8.00, 40.00, 10.00, 0.40),
    "gpt-6.2-sol": (2.00, 10.00, 2.50, 0.10),
    "gpt-6.1-terra": (1.00, 5.00, 1.25, 0.05),
    "gpt-6-luna": (0.10, 0.50, 0.125, 0.01),
}


def _usage_dict(usage: Any) -> dict[str, int]:
    """Token counts, with input_tokens excluding cached ones as in the other adapters."""
    if not isinstance(usage, dict):
        return {}
    details = usage.get("input_tokens_details") or {}
    cached = details.get("cached_tokens") or 0
    written = details.get("cache_write_tokens") or 0
    out = {
        "input_tokens": max((usage.get("input_tokens") or 0) - cached - written, 0),
        "output_tokens": usage.get("output_tokens") or 0,
    }
    if cached:
        out["cache_read_input_tokens"] = cached
    if written:
        out["cache_creation_input_tokens"] = written
    return out


class OpenAIAgent(ChatCompletionsAgent):
    """Reuses the set-up, checks and action parsing; requests and replies differ."""

    def __init__(
        self,
        model: str,
        effort: str | None = None,
        frames_in_context: int = 2,
        max_tokens: int = 8000,
        decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
        base_url: str | None = None,
        client: Any = None,
    ):
        super().__init__(
            PROVIDER,
            model,
            effort=effort,
            frames_in_context=frames_in_context,
            max_tokens=max_tokens,
            decision_timeout_s=decision_timeout_s,
            base_url=base_url,
            client=client,
        )
        # The prices are OpenAI's own, so they say nothing about another endpoint.
        self.tracks_cost = model in PRICES and self.base_url == PROVIDER.base_url

    def check(self) -> None:
        request = self.build_request(probe_observation())
        self.client.post("/responses", request, timeout_s=CHECK_TIMEOUT_S)

    def build_request(self, obs: Observation) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for label, frame in labelled_frames(obs, self.frames_in_context):
            b64 = base64.standard_b64encode(frame).decode("ascii")
            content.append({"type": "input_text", "text": label})
            content.append({"type": "input_image", "image_url": f"data:image/jpeg;base64,{b64}"})
        content.append({"type": "input_text", "text": self.prompt_text(obs)})
        function = chat_tool(self.campaign, strict=True)["function"]
        request: dict[str, Any] = {
            "model": self.model,
            "max_output_tokens": self.max_tokens,
            "instructions": CAMPAIGN_PROMPT if self.campaign else SYSTEM_PROMPT,
            "input": [{"role": "user", "content": content}],
            "tools": [{"type": "function", **function}],
            "tool_choice": "required",
            "parallel_tool_calls": False,
            "store": False,
        }
        if self.effort:
            request["reasoning"] = {"effort": self.effort}
        return request

    def act(self, obs: Observation) -> AgentDecision:
        request = self.build_request(obs)
        response = self.client.post("/responses", request)
        decision = self.parse_response(response)
        decision.trace = self.trace(request, response)
        return decision

    def trace(self, request: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
        """The exchange as recorded in traces/ (screenshots are left out)."""
        content = request["input"][0]["content"]
        return {
            "system": request["instructions"],
            "tools": request["tools"],
            "prompt": content[-1]["text"],
            "frames_sent": sum(1 for c in content if c["type"] == "input_image"),
            "response_id": response.get("id"),
            "model": response.get("model"),
            "stop_reason": response.get("status"),
            "stop_details": jsonable(response.get("incomplete_details")),
            "usage": jsonable(response.get("usage")),
            "content": jsonable(
                [
                    {k: v for k, v in item.items() if k != "encrypted_content"}
                    for item in response.get("output") or []
                ]
            ),
            "notes": self.notes,
        }

    def cost(self, usage: dict[str, int]) -> float | None:
        if not self.tracks_cost:
            return None
        p_in, p_out, p_write, p_read = PRICES[self.model]
        return (
            usage.get("input_tokens", 0) * p_in
            + usage.get("output_tokens", 0) * p_out
            + usage.get("cache_creation_input_tokens", 0) * p_write
            + usage.get("cache_read_input_tokens", 0) * p_read
        ) / 1_000_000

    def parse_response(self, response: dict[str, Any]) -> AgentDecision:
        usage = _usage_dict(response.get("usage"))
        cost = self.cost(usage)
        served_by = response.get("model")
        if isinstance(served_by, str) and served_by != self.model:
            usage["served_by"] = served_by  # type: ignore[assignment]

        if response.get("status") == "incomplete":
            reason = (response.get("incomplete_details") or {}).get("reason")
            error = "max_tokens" if reason == "max_output_tokens" else f"refusal ({reason})"
            return AgentDecision([WAIT], usage=usage, cost_usd=cost, error=error)

        for item in response.get("output") or []:
            if item.get("type") == "function_call" and item.get("name") == "act":
                return self.decide(item.get("arguments"), usage, cost)
            if any(part.get("type") == "refusal" for part in item.get("content") or []):
                return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="refusal")
        return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="no act tool call")
