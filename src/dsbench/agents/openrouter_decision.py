"""Agent for decision models on OpenRouter, such as TypeSafe's Jev.

A decision model does not write text or call tools. It is shown some state (here
the prompt and screenshots) and answers typed questions about it, through
OpenRouter's Decisions API. This agent asks a fixed set of multiple-choice
questions at each step and builds one action from the answers.

The questions in a request are answered independently, so each one that depends on
the action names it ("If you roll now, which way?"). Only the answers that belong
to the chosen action are used. For the same reason a step has a single action: an
answer about a second one could not take the first into account.

The model gets the same words and screenshots as every other model. It cannot
write, so in campaigns its notes stay empty.
"""

from __future__ import annotations

import base64
from typing import Any

from ..scenarios import Scenario, campaign_scenario
from ..telemetry import jsonable
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    DIRECTIONAL,
    DPAD_DIRECTIONS,
    HELD,
    WAIT,
    ActionType,
    AgentDecision,
    Direction,
    Observation,
)
from .base import DEFAULT_DECISION_TIMEOUT_S, labelled_frames, read_act_call, user_text
from .claude import system_prompt
from .openai_compat import CHECK_TIMEOUT_S, APIError, probe_observation
from .openrouter import OpenRouterClient, OpenRouterError

# Jev rejects images under 256 pixels a side.
PROBE_SIZE = (480, 270)

# These only restate the action list in the system prompt.
ACTION_CRITERIA = {
    ActionType.MOVE: "Walk or run in a direction.",
    ActionType.ROLL: "Dodge roll with brief invincibility. Costs stamina.",
    ActionType.LIGHT_ATTACK: "Attack with the equipped weapon. Costs stamina.",
    ActionType.HEAVY_ATTACK: "A slower attack that hits harder. Costs stamina.",
    ActionType.BLOCK: "Raise the shield. Blocked hits drain stamina.",
    ActionType.PARRY: "Shield parry. A mistimed one leaves you open.",
    ActionType.USE_ITEM: "Use the quick item: the Estus Flask heals.",
    ActionType.TOGGLE_LOCK_ON: "Lock the camera onto the enemy, or release it.",
    ActionType.CAMERA: "Turn the camera.",
    ActionType.WAIT: "Do nothing.",
    ActionType.INTERACT: "The A button: doors, items, talking, bonfires, fog gates, menus.",
    ActionType.SPRINT: "Run fast. Drains stamina.",
    ActionType.DPAD: "The d-pad: switch spell, item or weapon, or move the cursor in menus.",
    ActionType.OPEN_MENU: "The Start button: the game menu.",
    ActionType.MENU_BACK: "The B button in menus: close them.",
}
DURATIONS_MS = {f"{ms}ms": ms for ms in (200, 500, 1000, 1500)}


def _directions(action: ActionType) -> list[Direction]:
    if action in (ActionType.CAMERA, ActionType.DPAD):
        return [d for d in Direction if d in DPAD_DIRECTIONS]
    # "none" is a direction of its own only for roll.
    return [d for d in Direction if d is not Direction.NONE or action is ActionType.ROLL]


def _direction_criteria(action: ActionType) -> dict[str, str | None]:
    special = {}
    if action is ActionType.ROLL:
        special = {Direction.NONE: "The way the character faces."}
    elif action is ActionType.CAMERA:
        special = {Direction.FORWARD: "Up.", Direction.BACK: "Down."}
    elif action is ActionType.DPAD:
        special = {
            Direction.FORWARD: "Up (switch spell).",
            Direction.BACK: "Down (switch item).",
        }
    return {d.value: special.get(d) for d in _directions(action)}


def make_questions(campaign: bool) -> dict[str, Any]:
    """The questions asked at every step, by id."""
    actions = CAMPAIGN_ACTIONS if campaign else BOSS_ACTIONS
    questions: dict[str, Any] = {
        "action": {
            "type": "choice",
            "instructions": (
                "Your answers to these questions replace the call to the act tool, with a "
                "single action. Which action should you perform now?"
            ),
            "criteria": {a.value: ACTION_CRITERIA[a] for a in actions},
        }
    }
    for a in actions:
        if a in DIRECTIONAL:
            questions[f"{a.value}_direction"] = {
                "type": "choice",
                "instructions": f"If your action now is {a.value}, which direction should it take?",
                "criteria": _direction_criteria(a),
            }
        if a in HELD:
            questions[f"{a.value}_duration"] = {
                "type": "choice",
                "instructions": f"If your action now is {a.value}, how long should it last?",
                "criteria": dict.fromkeys(DURATIONS_MS),
            }
    return questions


BOSS_QUESTIONS = make_questions(campaign=False)
CAMPAIGN_QUESTIONS = make_questions(campaign=True)


class DecisionClient(OpenRouterClient):
    """A client for OpenRouter's `/decisions` endpoint."""

    def create(self, request: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        return self.post("/decisions", request, timeout_s)

    def check(self, model: str) -> None:
        """Fail fast on a rejected key or a model that cannot play."""
        self.check_key()
        # The plain model list leaves decision models out.
        info = self.find_model(model, "/models?output_modalities=decisions", "decision model")
        self.require_images(model, info)


class _NoAnswer(Exception):
    """A question that was refused, left out or answered with an unknown option."""


def _choice(answers: Any, questions: dict[str, Any], question: str) -> tuple[str, str]:
    """The option chosen for a question, and a description with its probability."""
    answer = answers.get(question) if isinstance(answers, dict) else None
    if not isinstance(answer, dict):
        raise _NoAnswer(f"no answer to {question}")
    if answer.get("type") == "refusal":
        raise _NoAnswer(f"refusal ({question})")
    choice = answer.get("choice")
    if not isinstance(choice, str) or choice not in questions[question]["criteria"]:
        raise _NoAnswer(f"unknown answer to {question}: {choice!r}")
    probabilities = answer.get("probabilities")
    p = probabilities.get(choice) if isinstance(probabilities, dict) else None
    return choice, f"{choice} ({p:.0%})" if isinstance(p, int | float) else choice


def _usage_dict(usage: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    details = usage.get("input_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else 0
    cached = cached if isinstance(cached, int) else 0
    if isinstance(usage.get("input_tokens"), int):
        # Match the Claude adapter, where input_tokens excludes cached tokens.
        out["input_tokens"] = max(usage["input_tokens"] - cached, 0)
    if isinstance(usage.get("output_tokens"), int):
        out["output_tokens"] = usage["output_tokens"]
    if cached:
        out["cache_read_input_tokens"] = cached
    return out


class OpenRouterDecisionAgent:
    name = "openrouter-decision"
    tracks_cost = True  # OpenRouter reports the cost of each request
    request_errors: tuple[type[Exception], ...] = (APIError,)

    def __init__(
        self,
        model: str,
        frames_in_context: int = 2,
        decision_timeout_s: float = DEFAULT_DECISION_TIMEOUT_S,
        client: Any = None,
    ):
        if not model:
            raise ValueError(
                "the openrouter-decision agent needs --model, e.g. 'typesafe/jev-1.14'"
            )
        self.model = model
        self.frames_in_context = max(1, frames_in_context)
        self.decision_timeout_s = decision_timeout_s
        self.scenario: Scenario | None = None
        if client is None:
            client = DecisionClient(timeout_s=decision_timeout_s)
            client.check(model)
            self.client = client
            self.probe()
        self.client = client

    def probe(self) -> None:
        """Ask the questions once about a blank screen before the run.

        Decision models differ in the requests they accept, and the runner would
        otherwise turn every rejected one into a WAIT and waste the run.
        """
        self.scenario = campaign_scenario(60.0)  # the campaign has every question
        request = self.build_request(probe_observation(PROBE_SIZE))
        self.scenario = None
        response = self.client.create(request, timeout_s=CHECK_TIMEOUT_S)
        if not isinstance(response.get("answers"), dict):
            raise OpenRouterError(f"{self.model} did not answer the test questions")

    def describe(self) -> dict[str, Any]:
        return {
            "agent": self.name,
            "model": self.model,
            "frames_in_context": self.frames_in_context,
            "decision_timeout_s": self.decision_timeout_s,
        }

    def reset(self, scenario: Scenario) -> None:
        self.scenario = scenario

    @property
    def campaign(self) -> bool:
        return self.scenario is not None and self.scenario.mode == "campaign"

    @property
    def questions(self) -> dict[str, Any]:
        return CAMPAIGN_QUESTIONS if self.campaign else BOSS_QUESTIONS

    def build_request(self, obs: Observation) -> dict[str, Any]:
        # Text and images must be top-level items: most models read no others.
        state: list[Any] = [system_prompt(self.campaign, obs.assist)]
        for label, frame in labelled_frames(obs, self.frames_in_context):
            b64 = base64.standard_b64encode(frame).decode("ascii")
            state.append(label)
            state.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
            )
        state.append(user_text(obs, self.scenario, notes=""))
        return {"model": self.model, "state": state, "questions": self.questions}

    def act(self, obs: Observation) -> AgentDecision:
        request = self.build_request(obs)
        response = self.client.create(request)
        decision = self.parse_response(response)
        decision.trace = self.trace(request, response)
        return decision

    def trace(self, request: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
        """The exchange as recorded in traces/ (screenshots are left out)."""
        state = request["state"]
        return {
            "system": state[0],
            "tools": request["questions"],
            "prompt": state[-1],
            "frames_sent": sum(1 for item in state if isinstance(item, dict)),
            "response_id": response.get("id"),
            "model": response.get("model"),
            "provider": response.get("provider"),
            # True if the provider read only the beginning of the state.
            "truncated": response.get("truncated"),
            "usage": jsonable(response.get("usage")),
            "content": jsonable(response.get("answers")),
        }

    def parse_response(self, response: dict[str, Any]) -> AgentDecision:
        raw_usage = response.get("usage")
        raw_usage = raw_usage if isinstance(raw_usage, dict) else {}
        usage = _usage_dict(raw_usage)
        raw_cost = raw_usage.get("cost")
        cost = float(raw_cost) if isinstance(raw_cost, int | float) else None
        served_by = response.get("model")
        if isinstance(served_by, str) and served_by != self.model:
            usage["served_by"] = served_by

        answers, questions = response.get("answers"), self.questions
        try:
            kind, note = _choice(answers, questions, "action")
            action: dict[str, Any] = {"type": kind}
            if f"{kind}_direction" in questions:
                action["direction"], text = _choice(answers, questions, f"{kind}_direction")
                note += f", {text}"
            if f"{kind}_duration" in questions:
                duration, text = _choice(answers, questions, f"{kind}_duration")
                action["duration_ms"] = DURATIONS_MS[duration]
                note += f", {text}"
        except _NoAnswer as exc:
            return AgentDecision([WAIT], usage=usage, cost_usd=cost, error=str(exc))
        call = {"thought": note, "actions": [action]}
        return read_act_call(call, self.campaign, "", usage, cost)[0]
