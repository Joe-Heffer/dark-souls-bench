"""Agents for OpenAI-compatible Chat Completions APIs.

Gemini, xAI, Mistral, Groq, Together, Fireworks and DeepSeek all offer this
format, as do many self-hosted servers. The agent builds the same prompt,
screenshots and `act` tool as the Claude adapter. Requests are stateless for the
same reasons (bounded context and latency), and use only the standard library.
"""

from __future__ import annotations

import base64
import io
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from ..scenarios import Scenario
from ..telemetry import jsonable
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    CAMPAIGN_ONLY,
    WAIT,
    ActionError,
    AgentDecision,
    GameState,
    Observation,
    parse_actions,
)
from .base import DEFAULT_DECISION_TIMEOUT_S, DecisionTimeout, labelled_frames
from .claude import CAMPAIGN_PROMPT, NOTES_LIMIT, SYSTEM_PROMPT, make_act_tool

CHECK_TIMEOUT_S = 120.0  # for the checks before a run

# For APIs that stop at "high".
UP_TO_HIGH = {"xhigh": "high", "max": "high"}


@dataclass(frozen=True)
class Provider:
    """How one Chat Completions API differs from the others."""

    name: str
    base_url: str
    key_env: str
    max_tokens_field: str = "max_tokens"
    # "required" only where the provider documents it; the prompt asks for the call anyway.
    tool_choice: str = "auto"
    efforts: dict[str, str] = field(default_factory=dict)
    key_optional: bool = False


PROVIDERS = {
    p.name: p
    for p in (
        Provider(
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "GEMINI_API_KEY",
            efforts={"max": "xhigh"},
        ),
        Provider(
            "xai",
            "https://api.x.ai/v1",
            "XAI_API_KEY",
            max_tokens_field="max_completion_tokens",
            tool_choice="required",
            efforts={"max": "xhigh"},
        ),
        Provider("mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", tool_choice="required"),
        Provider(
            "groq",
            "https://api.groq.com/openai/v1",
            "GROQ_API_KEY",
            max_tokens_field="max_completion_tokens",
            efforts=UP_TO_HIGH,
        ),
        Provider("together", "https://api.together.ai/v1", "TOGETHER_API_KEY", efforts=UP_TO_HIGH),
        Provider(
            "fireworks",
            "https://api.fireworks.ai/inference/v1",
            "FIREWORKS_API_KEY",
            efforts=UP_TO_HIGH,
        ),
        Provider(
            "deepseek",
            "https://api.deepseek.com",
            "DEEPSEEK_API_KEY",
            efforts={"medium": "high", "xhigh": "high"},
        ),
        Provider("openai-compatible", "", "OPENAI_COMPATIBLE_API_KEY", key_optional=True),
    )
}


class APIError(RuntimeError):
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


class APIClient:
    """A minimal JSON-over-HTTPS client for one provider."""

    error: type[APIError] = APIError

    def __init__(
        self,
        api_key: str | None,
        base_url: str,
        timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def _send(
        self,
        path: str,
        request: dict[str, Any] | None = None,
        timeout_s: float = CHECK_TIMEOUT_S,
    ) -> dict[str, Any]:
        """GET `path`, or POST `request` to it as JSON."""
        headers = {"Content-Type": "application/json", "X-Title": "dsbench"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        http_request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=None if request is None else json.dumps(request).encode("utf-8"),
            headers=headers,
        )
        deadline = time.monotonic() + timeout_s
        try:
            with urllib.request.urlopen(http_request, timeout=timeout_s) as resp:
                body = json.loads(_read_all(resp, deadline))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise self.error(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(
                getattr(exc, "reason", None), TimeoutError
            ):
                raise DecisionTimeout(f"no reply within {timeout_s:g}s") from exc
            raise self.error(f"request failed: {exc}") from exc
        if not isinstance(body, dict):
            raise self.error("unexpected response")
        return body

    def post(
        self, path: str, request: dict[str, Any], timeout_s: float | None = None
    ) -> dict[str, Any]:
        body = self._send(path, request, timeout_s=timeout_s or self.timeout_s)
        # Some providers report failures as a 200 with an `error` object.
        if body.get("error") and not (body.get("choices") or body.get("output")):
            raise self.error(str(body["error"])[:300])
        return body

    def create(self, request: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        return self.post("/chat/completions", request, timeout_s)


def make_client(provider: Provider, base_url: str, timeout_s: float) -> APIClient:
    if not base_url:
        raise ValueError(f"the {provider.name} agent needs --base-url")
    key = os.environ.get(provider.key_env)
    if not key and not provider.key_optional:
        raise APIError(f"set {provider.key_env} to use the {provider.name} agent")
    return APIClient(key, base_url, timeout_s)


def chat_tool(campaign: bool, strict: bool) -> dict[str, Any]:
    """The `act` tool in Chat Completions format (reusing the Claude tool schema)."""
    claude = make_act_tool(CAMPAIGN_ACTIONS if campaign else BOSS_ACTIONS, with_notes=campaign)
    function = {
        "name": claude["name"],
        "description": claude["description"],
        "parameters": claude["input_schema"],
    }
    if strict:
        function["strict"] = True
    return {"type": "function", "function": function}


def probe_observation() -> Observation:
    """A blank screen, for checking the setup before a run."""
    out = io.BytesIO()
    Image.new("RGB", (64, 64)).save(out, "JPEG")
    return Observation(
        step=0,
        elapsed_s=0.0,
        time_limit_s=1.0,
        state=GameState(1, 1, 1, 1),
        frame_jpeg=out.getvalue(),
        history=[],
    )


def prompt_text(scenario: Scenario | None, notes: str, obs: Observation) -> str:
    """The text of the user turn, which follows the screenshots."""
    campaign = scenario is not None and scenario.mode == "campaign"
    sc = scenario
    lines = []
    if sc and campaign:
        lines.append(sc.brief)
        st = obs.state
        lines.append(f"Bosses defeated so far: {st.bosses_defeated}. Deaths so far: {st.deaths}.")
    elif sc:
        lines.append(f"Boss: {sc.name}. {sc.brief}".strip())
    lines.append(f"Step {obs.step}. Time {obs.elapsed_s:.1f}s of {obs.time_limit_s:.0f}s.")
    if obs.show_hud:
        lines.append(obs.state.hud_text())
    if campaign:
        lines.append(f"Your notes:\n{notes}" if notes else "You have no notes yet.")
    if obs.history:
        lines.append("Recent actions and results:\n" + "\n".join(obs.history))
    else:
        lines.append("The game is starting." if campaign else "The fight is starting.")
    lines.append("Call the act tool now.")
    return "\n\n".join(lines)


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


class ChatCompletionsAgent:
    """Plays through any OpenAI-compatible `/chat/completions` endpoint."""

    def __init__(
        self,
        provider: Provider,
        model: str,
        effort: str | None = None,
        frames_in_context: int = 2,
        max_tokens: int = 8000,
        decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
        base_url: str | None = None,
        client: Any = None,
    ):
        if not model:
            raise ValueError(f"the {provider.name} agent needs --model")
        self.provider = provider
        self.name = provider.name
        self.model = model
        self.effort = effort
        self.frames_in_context = max(1, frames_in_context)
        self.max_tokens = max_tokens
        self.decision_timeout_s = decision_timeout_s
        self.base_url = base_url or provider.base_url
        # Only token counts come back, so a cost cap could not be enforced.
        self.tracks_cost = False
        self.scenario: Scenario | None = None
        self.notes = ""
        if client is None:
            client = make_client(provider, self.base_url, decision_timeout_s)
            self.client = client
            self.check()
        self.client = client

    def check(self) -> None:
        """Send one request before the run, so that a bad setup fails at once.

        It catches a rejected key, a wrong model id, a model without images or
        tools and an unsupported parameter. The runner would otherwise turn
        every one of them into a WAIT and waste the run.
        """
        self.client.create(self.build_request(probe_observation()), timeout_s=CHECK_TIMEOUT_S)

    def describe(self) -> dict[str, Any]:
        return {
            "agent": self.name,
            "model": self.model,
            "effort": self.effort,
            "frames_in_context": self.frames_in_context,
            "decision_timeout_s": self.decision_timeout_s,
            "max_tokens": self.max_tokens,
            "base_url": self.base_url,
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
        content.append({"type": "text", "text": self.prompt_text(obs)})

        tool = chat_tool(self.campaign, strict=False)
        request: dict[str, Any] = {
            "model": self.model,
            self.provider.max_tokens_field: self.max_tokens,
            "messages": [
                {"role": "system", "content": CAMPAIGN_PROMPT if self.campaign else SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            "tools": [tool],
            "tool_choice": self.provider.tool_choice,
        }
        if self.effort:
            request["reasoning_effort"] = self.provider.efforts.get(self.effort, self.effort)
        return request

    def prompt_text(self, obs: Observation) -> str:
        return prompt_text(self.scenario, self.notes, obs)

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
            return self.decide(fn.get("arguments"), usage, cost)
        return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="no act tool call")

    def decide(self, raw: Any, usage: dict[str, int], cost: float | None) -> AgentDecision:
        """Turn the `act` arguments into a decision."""
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="invalid tool JSON")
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
