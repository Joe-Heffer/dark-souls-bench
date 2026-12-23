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

import base64
import difflib
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from ..scenarios import Scenario
from ..telemetry import jsonable
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    CAMPAIGN_ONLY,
    WAIT,
    ActionError,
    AgentDecision,
    Observation,
    parse_actions,
)
from .base import DEFAULT_DECISION_TIMEOUT_S, DecisionTimeout, labelled_frames
from .claude import CAMPAIGN_PROMPT, NOTES_LIMIT, SYSTEM_PROMPT, make_act_tool

BASE_URL = "https://openrouter.ai/api/v1"
API_KEY_ENV = "OPENROUTER_API_KEY"
CHECK_TIMEOUT_S = 120.0  # for the checks before a run

# OpenRouter's unified reasoning levels; the harness's two highest map to "high".
REASONING_EFFORT = {
    "low": "low",
    "medium": "medium",
    "high": "high",
    "xhigh": "high",
    "max": "high",
}


def make_tool(with_notes: bool) -> dict[str, Any]:
    """The `act` tool in Chat Completions format (reusing the Claude tool schema)."""
    claude = make_act_tool(CAMPAIGN_ACTIONS if with_notes else BOSS_ACTIONS, with_notes=with_notes)
    return {
        "type": "function",
        "function": {
            "name": claude["name"],
            "description": claude["description"],
            "strict": True,
            "parameters": claude["input_schema"],
        },
    }


ACT_TOOL = make_tool(with_notes=False)
CAMPAIGN_ACT_TOOL = make_tool(with_notes=True)


class OpenRouterError(RuntimeError):
    pass


def _read_all(resp: Any, deadline: float) -> bytes:
    """Read a response body, giving up at `deadline` (on the monotonic clock).

    The socket timeout alone is not enough: it restarts whenever any data
    arrives, and a slow reply can be padded with whitespace to keep it alive.
    """
    chunks = []
    while chunk := resp.read1(65536):
        chunks.append(chunk)
        if time.monotonic() > deadline:
            raise TimeoutError("reply took too long")
    return b"".join(chunks)


class OpenRouterClient:
    """A minimal client for OpenRouter's `/chat/completions` endpoint."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = BASE_URL,
        timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
    ):
        key = api_key or os.environ.get(API_KEY_ENV)
        if not key:
            raise OpenRouterError(f"set {API_KEY_ENV} to use the openrouter agent")
        self.api_key = key
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def _send(
        self,
        path: str,
        request: dict[str, Any] | None = None,
        timeout_s: float = CHECK_TIMEOUT_S,
    ) -> dict[str, Any]:
        """GET `path`, or POST `request` to it as JSON."""
        http_request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=None if request is None else json.dumps(request).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "X-Title": "dsbench",
            },
        )
        deadline = time.monotonic() + timeout_s
        try:
            with urllib.request.urlopen(http_request, timeout=timeout_s) as resp:
                body = json.loads(_read_all(resp, deadline))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise OpenRouterError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(
                getattr(exc, "reason", None), TimeoutError
            ):
                raise DecisionTimeout(f"no reply within {timeout_s:g}s") from exc
            raise OpenRouterError(f"request failed: {exc}") from exc
        if not isinstance(body, dict):
            raise OpenRouterError("unexpected response")
        return body

    def create(self, request: dict[str, Any]) -> dict[str, Any]:
        body = self._send("/chat/completions", request, timeout_s=self.timeout_s)
        # OpenRouter reports upstream failures as a 200 with an `error` object.
        if "error" in body and not body.get("choices"):
            raise OpenRouterError(str(body["error"])[:300])
        return body

    def check(self, model: str) -> None:
        """Fail fast on a rejected key or a model that cannot play."""
        try:
            self._send("/key")
        except OpenRouterError as exc:
            if "HTTP 401" in str(exc):
                raise OpenRouterError(f"OpenRouter rejected {API_KEY_ENV}") from exc
            raise
        models = self._send("/models").get("data") or []
        info = {m.get("id"): m for m in models if isinstance(m, dict)}
        if model not in info:
            close = difflib.get_close_matches(model, [str(k) for k in info], n=3)
            hint = f"; did you mean {', '.join(close)}?" if close else ""
            raise OpenRouterError(
                f"{model!r} is not an OpenRouter model id (see https://openrouter.ai/models){hint}"
            )
        m = info[model]
        modalities = (m.get("architecture") or {}).get("input_modalities") or []
        if "image" not in modalities:
            raise OpenRouterError(f"{model} does not take images, which the agent needs")
        if "tools" not in (m.get("supported_parameters") or []):
            raise OpenRouterError(f"{model} does not support tool calls, which the agent needs")


def _usage_dict(usage: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    if not isinstance(usage, dict):
        return out
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    details = usage.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    cached = details.get("cached_tokens")
    written = details.get("cache_write_tokens")
    cached = cached if isinstance(cached, int) else 0
    written = written if isinstance(written, int) else 0
    if isinstance(prompt, int):
        # Match the Claude adapter, where input_tokens excludes cached tokens.
        out["input_tokens"] = max(prompt - cached - written, 0)
    if isinstance(completion, int):
        out["output_tokens"] = completion
    if cached:
        out["cache_read_input_tokens"] = cached
    if written:
        out["cache_creation_input_tokens"] = written
    return out


class OpenRouterAgent:
    name = "openrouter"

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
        self.model = model
        self.effort = effort
        self.frames_in_context = max(1, frames_in_context)
        self.max_tokens = max_tokens
        self.decision_timeout_s = decision_timeout_s
        if client is None:
            client = OpenRouterClient(timeout_s=decision_timeout_s)
            client.check(model)
        self.client = client
        self.scenario: Scenario | None = None
        self.notes = ""

    def describe(self) -> dict[str, Any]:
        return {
            "agent": self.name,
            "model": self.model,
            "effort": self.effort,
            "frames_in_context": self.frames_in_context,
            "decision_timeout_s": self.decision_timeout_s,
            "max_tokens": self.max_tokens,
        }

    def reset(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.notes = ""

    @property
    def campaign(self) -> bool:
        return self.scenario is not None and self.scenario.mode == "campaign"

    # -- request building ------------------------------------------------------------

    def build_request(self, obs: Observation) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for label, frame in labelled_frames(obs, self.frames_in_context):
            content.append({"type": "text", "text": label})
            b64 = base64.standard_b64encode(frame).decode("ascii")
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
            )
        sc = self.scenario
        lines = []
        if sc and self.campaign:
            lines.append(sc.brief)
            st = obs.state
            lines.append(
                f"Bosses defeated so far: {st.bosses_defeated}. Deaths so far: {st.deaths}."
            )
        elif sc:
            lines.append(f"Boss: {sc.name}. {sc.brief}".strip())
        lines.append(f"Step {obs.step}. Time {obs.elapsed_s:.1f}s of {obs.time_limit_s:.0f}s.")
        if obs.show_hud:
            lines.append(obs.state.hud_text())
        if self.campaign:
            lines.append(f"Your notes:\n{self.notes}" if self.notes else "You have no notes yet.")
        if obs.history:
            lines.append("Recent actions and results:\n" + "\n".join(obs.history))
        else:
            lines.append("The game is starting." if self.campaign else "The fight is starting.")
        lines.append("Call the act tool now.")
        content.append({"type": "text", "text": "\n\n".join(lines)})

        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [
                {"role": "system", "content": CAMPAIGN_PROMPT if self.campaign else SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            "tools": [CAMPAIGN_ACT_TOOL if self.campaign else ACT_TOOL],
            "tool_choice": "required",
            # Return the exact cost of each request in the usage block.
            "usage": {"include": True},
            # Only route to providers that support the tool and image parameters.
            "provider": {"require_parameters": True},
        }
        if self.effort:
            request["reasoning"] = {"effort": REASONING_EFFORT[self.effort]}
        return request

    # -- acting ----------------------------------------------------------------------

    def act(self, obs: Observation) -> AgentDecision:
        request = self.build_request(obs)
        response = self.client.create(request)
        decision = self.parse_response(response)
        decision.trace = self.trace(request, response)
        return decision

    def trace(self, request: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
        """The exchange as recorded in traces/ (screenshots are left out)."""
        content = request["messages"][1]["content"]
        choice = (response.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        return {
            "system": request["messages"][0]["content"],
            "tools": request["tools"],
            "prompt": content[-1]["text"],
            "frames_sent": sum(1 for c in content if c["type"] == "image_url"),
            "response_id": response.get("id"),
            "model": response.get("model"),
            "provider": response.get("provider"),
            "stop_reason": choice.get("finish_reason"),
            "native_stop_reason": choice.get("native_finish_reason"),
            "usage": jsonable(response.get("usage")),
            # `reasoning_details` repeats `reasoning` or holds encrypted blobs.
            "content": jsonable({k: v for k, v in message.items() if k != "reasoning_details"}),
            "notes": self.notes,
        }

    def parse_response(self, response: dict[str, Any]) -> AgentDecision:
        usage = _usage_dict(response.get("usage"))
        raw_cost = (response.get("usage") or {}).get("cost")
        cost = float(raw_cost) if isinstance(raw_cost, int | float) else None
        served_by = response.get("model")
        if isinstance(served_by, str) and served_by != self.model:
            usage["served_by"] = served_by  # type: ignore[assignment]

        choices = response.get("choices") or []
        if not choices:
            return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="no choices")
        choice = choices[0]
        finish = choice.get("finish_reason")
        if finish == "content_filter":
            return AgentDecision(
                [WAIT], usage=usage, cost_usd=cost, error="refusal (content_filter)"
            )
        if finish == "length":
            return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="max_tokens")

        for call in (choice.get("message") or {}).get("tool_calls") or []:
            fn = call.get("function") or {}
            if fn.get("name") != "act":
                continue
            raw: Any = fn.get("arguments")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except json.JSONDecodeError:
                    return AgentDecision(
                        [WAIT], usage=usage, cost_usd=cost, error="invalid tool JSON"
                    )
            try:
                actions = parse_actions(raw.get("actions"))
                if not self.campaign and any(a.type in CAMPAIGN_ONLY for a in actions):
                    raise ActionError("campaign-only action in a boss fight")
            except (ActionError, AttributeError) as exc:
                return AgentDecision(
                    [WAIT], usage=usage, cost_usd=cost, error=f"invalid actions: {exc}"
                )
            if self.campaign and isinstance(raw.get("notes"), str):
                self.notes = raw["notes"][:NOTES_LIMIT]
            return AgentDecision(
                actions, note=str(raw.get("thought", ""))[:500], usage=usage, cost_usd=cost
            )
        return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="no act tool call")
