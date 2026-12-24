"""OpenRouter adapter.

OpenRouter exposes many providers' models behind one OpenAI-compatible Chat
Completions endpoint, so this agent can play with any vision-capable model that
supports tool calls. It builds the same prompt, screenshots and `act` tool as the
Claude adapter, translated to the Chat Completions format. Requests are stateless
for the same reasons (bounded context and latency).

It talks to the API with the standard library, so it needs no extra dependency.
Set `OPENROUTER_API_KEY` to use it. Before the run starts it checks the key and
that the model exists and takes images and tool calls, because the runner turns
each failed step into a WAIT and a wrong model id would otherwise waste a run.
"""

from __future__ import annotations

import difflib
import os
from typing import Any

from .base import DEFAULT_DECISION_TIMEOUT_S
from .openai_compat import (
    UP_TO_HIGH,
    APIClient,
    APIError,
    ChatCompletionsAgent,
    Provider,
    chat_tool,
)

BASE_URL = "https://openrouter.ai/api/v1"
API_KEY_ENV = "OPENROUTER_API_KEY"
# OpenRouter's unified reasoning levels stop at "high".
PROVIDER = Provider(
    "openrouter",
    BASE_URL,
    API_KEY_ENV,
    tool_choice="required",
    efforts=UP_TO_HIGH,
)

ACT_TOOL = chat_tool(campaign=False, strict=True)
CAMPAIGN_ACT_TOOL = chat_tool(campaign=True, strict=True)


class OpenRouterError(APIError):
    pass


class OpenRouterClient(APIClient):
    """A client for OpenRouter's `/chat/completions` endpoint."""

    error = OpenRouterError

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
    ):
        key = api_key or os.environ.get(API_KEY_ENV)
        if not key:
            raise OpenRouterError(f"set {API_KEY_ENV} to use the openrouter agent")
        super().__init__(key, base_url, timeout_s)

    def check_key(self) -> None:
        try:
            self._send("/key")
        except OpenRouterError as exc:
            if "HTTP 401" in str(exc):
                raise OpenRouterError(f"OpenRouter rejected {API_KEY_ENV}") from exc
            raise

    def find_model(self, model: str, path: str, kind: str) -> dict[str, Any]:
        """The model's entry in the list at `path`, or an error naming close matches."""
        models = self._send(path).get("data") or []
        info = {m.get("id"): m for m in models if isinstance(m, dict)}
        if model not in info:
            close = difflib.get_close_matches(model, [str(k) for k in info], n=3)
            hint = f"; did you mean {', '.join(close)}?" if close else ""
            raise OpenRouterError(
                f"{model!r} is not an OpenRouter {kind} id (see https://openrouter.ai/models){hint}"
            )
        return info[model]

    def require_images(self, model: str, info: dict[str, Any]) -> None:
        modalities = (info.get("architecture") or {}).get("input_modalities") or []
        if "image" not in modalities:
            raise OpenRouterError(f"{model} does not take images, which the agent needs")

    def check(self, model: str) -> None:
        """Fail fast on a rejected key or a model that cannot play."""
        self.check_key()
        info = self.find_model(model, "/models", "model")
        self.require_images(model, info)
        if "tools" not in (info.get("supported_parameters") or []):
            raise OpenRouterError(f"{model} does not support tool calls, which the agent needs")


class OpenRouterAgent(ChatCompletionsAgent):
    def __init__(
        self,
        model: str,
        effort: str | None = None,
        frames_in_context: int = 2,
        max_tokens: int = 8000,
        decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
        client: Any = None,
    ):
        if not model:
            raise ValueError(
                "the openrouter agent needs --model, e.g. 'anthropic/claude-sonnet-5.6'"
            )
        if client is None:
            client = OpenRouterClient(timeout_s=decision_timeout_s)
            client.check(model)
        super().__init__(
            PROVIDER,
            model,
            effort=effort,
            frames_in_context=frames_in_context,
            max_tokens=max_tokens,
            decision_timeout_s=decision_timeout_s,
            client=client,
        )
        self.tracks_cost = True  # OpenRouter reports the cost of each request

    def describe(self) -> dict[str, Any]:
        d = super().describe()
        del d["base_url"]
        return d

    def build_request(self, obs: Any) -> dict[str, Any]:
        request = super().build_request(obs)
        request["tools"] = [CAMPAIGN_ACT_TOOL if self.campaign else ACT_TOOL]
        # Return the exact cost of each request in the usage block.
        request["usage"] = {"include": True}
        # Only route to providers that support the tool and image parameters.
        request["provider"] = {"require_parameters": True}
        effort = request.pop("reasoning_effort", None)
        if effort:
            request["reasoning"] = {"effort": effort}
        return request
