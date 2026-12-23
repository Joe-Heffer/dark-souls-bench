"""Claude adapter.

Each step is one stateless Messages API request: a cached system prompt and
tool definition, then a user turn with the scenario brief, the HUD, recent
actions and the last few frames. Keeping requests stateless bounds the
context size and latency, which matter because the game does not pause.

In campaign mode (New Game) the model also keeps a short notes scratchpad: it
rewrites the notes every step and sees them on the next, which gives it some
memory across a run of hours without a growing context.
"""

from __future__ import annotations

import base64
import json
import os
from collections import deque
from typing import Any

from ..scenarios import Scenario
from ..telemetry import jsonable
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    CAMPAIGN_ONLY,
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
# Models with no server-side refusal fallback: the `fallbacks` parameter is not sent.
NO_SERVER_FALLBACK = {"claude-haiku-5-5"}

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

CAMPAIGN_PROMPT = f"""\
You are playing Dark Souls Remastered through a virtual gamepad, starting from a
brand-new character. Your task is to progress through the game and defeat as
many bosses as you can within the time budget. The game runs in real time and
does not pause while you think, so decide quickly, especially near enemies.

Each turn you receive the latest screenshots (oldest first), possibly a HUD
summary, your recent actions with their results, and the notes you wrote last
turn. Reply by calling the `act` tool once with 1 to {MAX_ACTIONS_PER_STEP}
actions and your updated notes. The actions are performed in order, then you
see the game again.

Actions (directions are relative to the camera; when locked on, "forward" is
towards the target):
* move(direction, duration_ms): walk or run in a direction.
* sprint(direction, duration_ms): run fast. Drains stamina.
* roll(direction): dodge roll with brief invincibility. Costs stamina.
  Direction "none" rolls the way the character faces.
* light_attack / heavy_attack: attack with the equipped weapon. Costs stamina.
* block(duration_ms): raise the shield. Blocked hits drain stamina.
* parry: shield parry; a successful one lets the next light_attack riposte.
* use_item: use the selected quick item (the Estus Flask heals).
* toggle_lock_on: lock the camera onto the nearest enemy (or release it).
* camera(direction, duration_ms): turn the camera.
* interact: the A button. Opens doors, picks up items, talks, lights and rests
  at bonfires, goes through fog gates, and confirms in menus.
* dpad(direction): the d-pad. forward = up (switch spell), back = down (switch
  item), left/right switch weapons. Moves the cursor in menus.
* open_menu: the Start button (game menu).
* menu_back: the B button in menus (closes them; outside menus it rolls).
* wait(duration_ms): do nothing.

duration_ms is clamped to {MIN_DURATION_MS}-{MAX_DURATION_MS} and only matters for
move, sprint, block, camera and wait. Use direction "none" where no direction
applies.

Tips: rest at bonfires (interact) to refill Estus and set your respawn point.
Dying drops your souls where you died; the run continues from the last bonfire.
A boss's health bar appears at the bottom of the screen during its fight. Use
your notes to remember where you are, where you have been, and what to try next.
"""


NOTES_LIMIT = 600


def make_act_tool(actions: list[ActionType], with_notes: bool = False) -> dict[str, Any]:
    """The `act` tool, offering the given actions (and a notes field for campaigns)."""
    properties: dict[str, Any] = {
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
                    "type": {"type": "string", "enum": [t.value for t in actions]},
                    "direction": {"type": "string", "enum": [d.value for d in Direction]},
                    "duration_ms": {
                        "type": "integer",
                        "description": f"{MIN_DURATION_MS}-{MAX_DURATION_MS}",
                    },
                },
            },
        },
    }
    required = ["thought", "actions"]
    if with_notes:
        properties["notes"] = {
            "type": "string",
            "description": (
                f"Your notes for future turns, at most {NOTES_LIMIT} characters: where "
                "you are, goals, what worked. They replace your previous notes."
            ),
        }
        required.append("notes")
    return {
        "name": "act",
        "description": (
            f"Perform 1 to {MAX_ACTIONS_PER_STEP} gamepad actions in order. "
            "Extra actions beyond the limit are ignored."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": required,
            "properties": properties,
        },
    }


ACT_TOOL = make_act_tool(BOSS_ACTIONS)
CAMPAIGN_ACT_TOOL = make_act_tool(CAMPAIGN_ACTIONS, with_notes=True)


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
        thinking_summaries: bool = False,
        client: Any = None,
    ):
        self.model = model
        self.effort = effort
        self.frames_in_context = max(1, frames_in_context)
        self.max_tokens = max_tokens
        self.use_fallbacks = use_fallbacks and model not in NO_SERVER_FALLBACK
        self.thinking_summaries = thinking_summaries
        if client is None:
            if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
                # Without this the SDK raises on every step, and the runner turns
                # each failure into a WAIT, so a whole run is wasted.
                raise RuntimeError("set ANTHROPIC_API_KEY to use the claude agent")
            import anthropic

            client = anthropic.Anthropic()
        self.client = client
        self.scenario: Scenario | None = None
        self.frames: deque[bytes] = deque(maxlen=self.frames_in_context)
        self.notes = ""

    def describe(self) -> dict[str, Any]:
        return {
            "agent": self.name,
            "model": self.model,
            "effort": self.effort,
            "frames_in_context": self.frames_in_context,
            "fallbacks": self.use_fallbacks,
            "max_tokens": self.max_tokens,
            "thinking_summaries": self.thinking_summaries,
        }

    def reset(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.frames.clear()
        self.notes = ""

    @property
    def campaign(self) -> bool:
        return self.scenario is not None and self.scenario.mode == "campaign"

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
            "system": [
                {
                    "type": "text",
                    "text": CAMPAIGN_PROMPT if self.campaign else SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "tools": [CAMPAIGN_ACT_TOOL if self.campaign else ACT_TOOL],
            "tool_choice": {"type": "auto"},
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort},
            "messages": [{"role": "user", "content": content}],
        }
        if self.thinking_summaries:
            # Without this, thinking blocks come back with empty text.
            request["thinking"]["display"] = "summarized"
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
        decision = self.parse_response(response)
        decision.trace = self.trace(request, response)
        return decision

    def trace(self, request: dict[str, Any], response: Any) -> dict[str, Any]:
        """The exchange as recorded in traces/ (screenshots are left out)."""
        content = request["messages"][0]["content"]
        return {
            "system": request["system"],
            "tools": request["tools"],
            "prompt": content[-1]["text"],
            "frames_sent": sum(1 for c in content if c["type"] == "image"),
            "response_id": getattr(response, "id", None),
            "request_id": getattr(response, "_request_id", None),
            "model": getattr(response, "model", None),
            "stop_reason": getattr(response, "stop_reason", None),
            "stop_details": jsonable(getattr(response, "stop_details", None)),
            "usage": jsonable(getattr(response, "usage", None)),
            "content": jsonable(getattr(response, "content", None)),
            "notes": self.notes,
        }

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
