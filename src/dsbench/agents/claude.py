"""Claude adapter.

Each step is one stateless Messages API request: a cached system prompt and
tool definition, then a user turn with the scenario brief, the HUD, recent
actions and the last few frames. Keeping requests stateless bounds the
context size and latency, which matter because the game does not pause.
"""

from __future__ import annotations

import base64
import json
from collections import deque
from typing import Any

from ..scenarios import Scenario
from ..types import (
    MAX_ACTIONS_PER_STEP,
    MAX_DURATION_MS,
    MIN_DURATION_MS,
    WAIT,
    ActionError,
    ActionType,
    AgentDecision,
    Direction,
    Observation,
    parse_actions,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per million tokens: input, output, cache write (5 min), cache read.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-fable-5-2": (8.00, 40.00, 10.00, 0.20),
}

SYSTEM_PROMPT = f"""\
You are playing Dark Souls Remastered through a virtual gamepad. Your task is to
defeat the boss in front of you without dying. The game runs in real time and
does not pause while you think: the boss keeps attacking, so decide quickly.

Each turn you receive the latest screenshots (oldest first), possibly a HUD
summary, and your recent actions with their results. Reply by calling the `act`
tool once with 1 to {MAX_ACTIONS_PER_STEP} actions. They are performed in order,
then you see the game again.

Actions (directions are relative to the camera; when locked on, "forward" is
towards the boss):
* move(direction, duration_ms): walk or run in a direction.
* roll(direction): dodge roll with brief invincibility. Costs stamina.
  Direction "none" rolls the way the character faces.
* light_attack / heavy_attack: attack with the equipped weapon. Costs stamina.
  Heavy attacks are slower and hit harder.
* block(duration_ms): raise the shield. Blocked hits drain stamina.
* parry: shield parry. Mistimed parries leave you open; a successful one
  staggers the boss and the next light_attack is a riposte.
* use_item: drink an Estus Flask to heal. Takes about 1.5 s; you are vulnerable.
* toggle_lock_on: lock the camera onto the boss (or release it).
* camera(direction, duration_ms): turn the camera.
* wait(duration_ms): do nothing.

duration_ms is clamped to {MIN_DURATION_MS}-{MAX_DURATION_MS} and only matters for
move, block, camera and wait. Use direction "none" where no direction applies.

Stamina regenerates when you are not attacking, rolling or blocking. With no
stamina you cannot attack or roll. Watch the boss's wind-up animations and
roll or block before the hit lands, then punish during recovery.
"""

ACT_TOOL: dict[str, Any] = {
    "name": "act",
    "description": (
        f"Perform 1 to {MAX_ACTIONS_PER_STEP} gamepad actions in order. "
        "Extra actions beyond the limit are ignored."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["thought", "actions"],
        "properties": {
            "thought": {
                "type": "string",
                "description": "One short sentence on what you see and why you act.",
            },
            "actions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["type", "direction", "duration_ms"],
                    "properties": {
                        "type": {"type": "string", "enum": [t.value for t in ActionType]},
                        "direction": {"type": "string", "enum": [d.value for d in Direction]},
                        "duration_ms": {
                            "type": "integer",
                            "description": f"{MIN_DURATION_MS}-{MAX_DURATION_MS}",
                        },
                    },
                },
            },
        },
    },
}


def estimate_cost(model: str, usage: dict[str, int]) -> float | None:
    prices = PRICES.get(model)
    if prices is None:
        return None
    p_in, p_out, p_write, p_read = prices
    return (
        usage.get("input_tokens", 0) * p_in
        + usage.get("output_tokens", 0) * p_out
        + usage.get("cache_creation_input_tokens", 0) * p_write
        + usage.get("cache_read_input_tokens", 0) * p_read
    ) / 1_000_000


def _usage_dict(usage: Any) -> dict[str, int]:
    out = {}
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    ):
        val = getattr(usage, key, None)
        if isinstance(val, int):
            out[key] = val
    return out


class ClaudeAgent:
    name = "claude"

    def __init__(
        self,
        model: str = "claude-opus-5-5",
        effort: str = "low",
        frames_in_context: int = 2,
        max_tokens: int = 8000,
        use_fallbacks: bool = True,
        client: Any = None,
    ):
        self.model = model
        self.effort = effort
        self.frames_in_context = max(1, frames_in_context)
        self.max_tokens = max_tokens
        self.use_fallbacks = use_fallbacks
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self.client = client
        self.scenario: Scenario | None = None
        self.frames: deque[bytes] = deque(maxlen=self.frames_in_context)

    def describe(self) -> dict[str, Any]:
        return {
            "agent": self.name,
            "model": self.model,
            "effort": self.effort,
            "frames_in_context": self.frames_in_context,
            "fallbacks": self.use_fallbacks,
        }

    def reset(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.frames.clear()

    # -- request building ------------------------------------------------------------

    def build_request(self, obs: Observation) -> dict[str, Any]:
        if obs.frame_jpeg:
            self.frames.append(obs.frame_jpeg)
        content: list[dict[str, Any]] = []
        n = len(self.frames)
        for i, frame in enumerate(self.frames):
            label = "Current screen:" if i == n - 1 else f"Screen {n - 1 - i} step(s) ago:"
            content.append({"type": "text", "text": label})
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.standard_b64encode(frame).decode("ascii"),
                    },
                }
            )
        sc = self.scenario
        lines = []
        if sc:
            lines.append(f"Boss: {sc.name}. {sc.brief}".strip())
        lines.append(f"Step {obs.step}. Time {obs.elapsed_s:.1f}s of {obs.time_limit_s:.0f}s.")
        if obs.show_hud:
            lines.append(obs.state.hud_text())
        if obs.history:
            lines.append("Recent actions and results:\n" + "\n".join(obs.history))
        else:
            lines.append("The fight is starting.")
        lines.append("Call the act tool now.")
        content.append({"type": "text", "text": "\n\n".join(lines)})

        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": [
                {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
            ],
            "tools": [ACT_TOOL],
            "tool_choice": {"type": "auto"},
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort},
            "messages": [{"role": "user", "content": content}],
        }
        if self.use_fallbacks:
            request["betas"] = [FALLBACK_BETA]
            request["fallbacks"] = "default"
        return request

    # -- acting ----------------------------------------------------------------------

    def act(self, obs: Observation) -> AgentDecision:
        request = self.build_request(obs)
        if self.use_fallbacks:
            response = self.client.beta.messages.create(**request)
        else:
            response = self.client.messages.create(**request)
        return self.parse_response(response)

    def parse_response(self, response: Any) -> AgentDecision:
        usage = _usage_dict(getattr(response, "usage", None))
        served_by = getattr(response, "model", None) or self.model
        cost = estimate_cost(served_by, usage)
        if served_by != self.model:
            usage["served_by"] = served_by  # type: ignore[assignment]

        stop = getattr(response, "stop_reason", None)
        if stop == "refusal":
            details = getattr(response, "stop_details", None)
            cat = getattr(details, "category", None)
            return AgentDecision([WAIT], usage=usage, cost_usd=cost, error=f"refusal ({cat})")
        if stop == "max_tokens":
            return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="max_tokens")

        for block in getattr(response, "content", []) or []:
            if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == "act":
                raw = block.input
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except json.JSONDecodeError:
                        return AgentDecision(
                            [WAIT], usage=usage, cost_usd=cost, error="invalid tool JSON"
                        )
                try:
                    actions = parse_actions(raw.get("actions"))
                except (ActionError, AttributeError) as exc:
                    return AgentDecision(
                        [WAIT], usage=usage, cost_usd=cost, error=f"invalid actions: {exc}"
                    )
                return AgentDecision(
                    actions, note=str(raw.get("thought", ""))[:500], usage=usage, cost_usd=cost
                )
        return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="no act tool call")
