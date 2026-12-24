"""Claude adapter.

Each step is one stateless Messages API request: a cached system prompt and
tool definition, then a user turn with the scenario brief, the HUD, recent
actions and the last few frames. Keeping requests stateless bounds the
context size and latency, which matter because the game does not pause.

In campaign mode (New Game) the model also keeps a short notes scratchpad: it
can rewrite the notes at every step and sees them on the next, which gives it some
memory across a run of hours without a growing context.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any

from ..assist import BOSS_TIPS, CAMPAIGN_TIPS
from ..scenarios import Scenario
from ..telemetry import jsonable
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    MAX_ACTIONS_PER_STEP,
    MAX_DURATION_MS,
    MIN_DURATION_MS,
    WAIT,
    ActionType,
    AgentDecision,
    Direction,
    Observation,
)
from .base import (
    DEFAULT_DECISION_TIMEOUT_S,
    NOTES_LIMIT,
    DecisionTimeout,
    labelled_frames,
    read_act_call,
    user_text,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models with no server-side refusal fallback: the `fallbacks` parameter is not sent.
NO_SERVER_FALLBACK = {"claude-haiku-5-5"}

# USD per million tokens: input, output, cache write (5 min), cache read.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-6": (4.00, 20.00, 5.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 2.50, 0.10),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-fable-5-2": (8.00, 40.00, 10.00, 0.20),
}

SYSTEM_PROMPT = f"""\
You are playing Dark Souls Remastered through a virtual gamepad. Your task is to
defeat the boss in front of you without dying. The game runs in real time and
does not pause while you think: the boss keeps attacking, so decide quickly.

Each turn you receive the current screenshot, often with one or more from a
fraction of a second earlier (oldest first) so that you can see movement,
possibly a HUD summary, and your recent actions with their results. Reply by
calling the `act` tool once with 1 to {MAX_ACTIONS_PER_STEP} actions. They are
performed in order, then you see the game again. If you take a big hit, the
actions still to come are dropped so that you can react.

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

Every action needs a type, a direction and a duration_ms, for example
{{"type": "move", "direction": "forward", "duration_ms": 800}}.
* camera needs a real direction: left, right, forward (up) or back (down).
  "none" is an error there. For move, "none" means forward.
* Use direction "none" for actions listed without one.
* duration_ms is clamped to {MIN_DURATION_MS}-{MAX_DURATION_MS} and only matters for
  move, block, camera and wait.
An action that breaks these rules is dropped, along with those after it.

Stamina regenerates when you are not attacking, rolling or blocking. With no
stamina you cannot attack or roll. Watch the boss's wind-up animations and
roll or block before the hit lands, then punish during recovery.
"""

CAMPAIGN_PROMPT = f"""\
You are playing Dark Souls Remastered through a virtual gamepad, starting from a
brand-new character. Your task is to progress through the game and defeat as
many bosses as you can within the time budget. The game runs in real time and
does not pause while you think, so decide quickly, especially near enemies.

Each turn you receive the current screenshot, often with one or more from a
fraction of a second earlier (oldest first) so that you can see movement,
possibly a HUD summary, your recent actions with their results, and the notes
you wrote last turn. Reply by calling the `act` tool once with 1 to
{MAX_ACTIONS_PER_STEP} actions and your updated notes. The actions are performed
in order, then you see the game again. If you take a big hit, die or defeat a
boss, the actions still to come are dropped so that you can react.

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

Every action needs a type, a direction and a duration_ms, for example
{{"type": "camera", "direction": "left", "duration_ms": 800}}.
* camera needs a real direction: left, right, forward (up) or back (down). dpad
  needs forward, back, left or right. "none" is an error for both. For move and
  sprint, "none" means forward.
* Use direction "none" for actions listed without one.
* duration_ms is clamped to {MIN_DURATION_MS}-{MAX_DURATION_MS} and only matters for
  move, sprint, block, camera and wait.
An action that breaks these rules is dropped, along with those after it.

Tips: rest at bonfires (interact) to refill Estus and set your respawn point.
Dying drops your souls where you died; the run continues from the last bonfire.
A boss's health bar appears at the bottom of the screen during its fight. Use
your notes to remember where you are, where you have been, and what to try next.
"""


def system_prompt(campaign: bool, assist: bool) -> str:
    """The fixed instructions, with the general tips if the run has assistance."""
    if campaign:
        return CAMPAIGN_PROMPT + (CAMPAIGN_TIPS if assist else "")
    return SYSTEM_PROMPT + (BOSS_TIPS if assist else "")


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
                    "direction": {
                        "type": "string",
                        "enum": [d.value for d in Direction],
                        "description": (
                            "Which way to move, roll or turn. Never none for "
                            + ("camera or dpad." if with_notes else "camera.")
                        ),
                    },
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
                "you are, where you have been, goals, what worked and what did not. They "
                "replace your previous notes. Send an empty string to keep those as they are."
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
        decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
        thinking_summaries: bool = False,
        client: Any = None,
    ):
        self.model = model
        self.effort = effort
        self.frames_in_context = max(1, frames_in_context)
        self.max_tokens = max_tokens
        self.decision_timeout_s = decision_timeout_s
        self.tracks_cost = model in PRICES
        self._timeouts: tuple[type[Exception], ...] = (TimeoutError,)
        self.request_errors: tuple[type[Exception], ...] = ()
        self.use_fallbacks = use_fallbacks and model not in NO_SERVER_FALLBACK
        self.thinking_summaries = thinking_summaries
        if client is None:
            if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
                # Without this the SDK raises on every step, and the runner turns
                # each failure into a WAIT, so a whole run is wasted.
                raise RuntimeError("set ANTHROPIC_API_KEY to use the claude agent")
            import anthropic

            # No retries: by the time one finished, the screenshot would be stale.
            client = anthropic.Anthropic(timeout=decision_timeout_s, max_retries=0)
            self._timeouts = (TimeoutError, anthropic.APITimeoutError)
            self.request_errors = (anthropic.APIError,)
        self.client = client
        self.scenario: Scenario | None = None
        self.notes = ""

    def describe(self) -> dict[str, Any]:
        return {
            "agent": self.name,
            "model": self.model,
            "effort": self.effort,
            "frames_in_context": self.frames_in_context,
            "fallbacks": self.use_fallbacks,
            "decision_timeout_s": self.decision_timeout_s,
            "max_tokens": self.max_tokens,
            "thinking_summaries": self.thinking_summaries,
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
        content.append({"type": "text", "text": user_text(obs, self.scenario, self.notes)})

        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": [
                {
                    "type": "text",
                    "text": system_prompt(self.campaign, obs.assist),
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
        messages = self.client.beta.messages if self.use_fallbacks else self.client.messages
        try:
            response = messages.create(**request)
        except self._timeouts as exc:
            raise DecisionTimeout(f"no reply within {self.decision_timeout_s:g}s") from exc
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
        # A fallback model may have no price here; its cost must still count
        # towards a cap, so use the requested model's price for it.
        cost = estimate_cost(served_by, usage)
        if cost is None:
            cost = estimate_cost(self.model, usage)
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
                decision, self.notes = read_act_call(raw, self.campaign, self.notes, usage, cost)
                return decision
        return AgentDecision([WAIT], usage=usage, cost_usd=cost, error="no act tool call")
