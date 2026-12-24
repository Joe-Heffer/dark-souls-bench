"""The interface every agent implements."""

from __future__ import annotations

from typing import Any, Protocol

from ..scenarios import Scenario
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    WAIT,
    ActionError,
    AgentDecision,
    Observation,
    parse_usable_actions,
)

DEFAULT_DECISION_TIMEOUT_S = 10.0
NOTES_LIMIT = 1500


class DecisionTimeout(TimeoutError):
    """A model took longer than the agent's deadline to answer."""


def labelled_frames(obs: Observation, limit: int) -> list[tuple[str, bytes]]:
    """The screenshots to show a model, oldest first, each with a caption."""
    if not obs.frame_jpeg:
        return []
    earlier = obs.motion_frames[-(limit - 1) :] if limit > 1 else []
    return [(f"Screen {f.age_s:.1f}s earlier:", f.jpeg) for f in earlier] + [
        ("Current screen:", obs.frame_jpeg)
    ]


def user_text(obs: Observation, scenario: Scenario | None, notes: str) -> str:
    """The words sent with the screenshots, the same for every model."""
    campaign = scenario is not None and scenario.mode == "campaign"
    lines = []
    if scenario and campaign:
        st = obs.state
        lines.append(scenario.brief)
        lines.append(f"Bosses defeated so far: {st.bosses_defeated}. Deaths so far: {st.deaths}.")
    elif scenario:
        lines.append(f"Boss: {scenario.name}. {scenario.brief}".strip())
    lines.append(f"Step {obs.step}. Time {obs.elapsed_s:.1f}s of {obs.time_limit_s:.0f}s.")
    if obs.show_hud:
        lines.append(obs.state.hud_text())
    if campaign:
        lines.append(f"Your notes:\n{notes}" if notes else "You have no notes yet.")
    if obs.history:
        lines.append("Recent actions and results, oldest first:\n" + "\n".join(obs.history))
    else:
        lines.append("The game is starting." if campaign else "The fight is starting.")
    if obs.feedback:
        lines.append("You may be stuck:\n" + "\n".join(f"* {f}" for f in obs.feedback))
    lines.append("Call the act tool now.")
    return "\n\n".join(lines)


def read_act_call(
    raw: Any, campaign: bool, notes: str, usage: dict[str, Any], cost_usd: float | None
) -> tuple[AgentDecision, str]:
    """Turn the input of an `act` call into a decision and the notes to keep."""
    if not isinstance(raw, dict):
        return AgentDecision(
            [WAIT], usage=usage, cost_usd=cost_usd, error="invalid actions: not an object"
        ), notes
    # Notes are kept even if the actions are unusable: the model still wrote them.
    new_notes = raw.get("notes")
    if campaign and isinstance(new_notes, str) and new_notes.strip():
        notes = new_notes[:NOTES_LIMIT]
    thought = str(raw.get("thought", ""))[:500]
    try:
        actions, rejected = parse_usable_actions(
            raw.get("actions"), CAMPAIGN_ACTIONS if campaign else BOSS_ACTIONS
        )
        error = None
    except ActionError as exc:
        actions, rejected, error = [WAIT], str(exc), f"invalid actions: {exc}"
    return AgentDecision(
        actions, note=thought, usage=usage, cost_usd=cost_usd, error=error, rejected=rejected
    ), notes


def require_known_cost(agent: Agent, max_cost_usd: float | None) -> None:
    """Refuse a cost cap that could never trigger."""
    if max_cost_usd is not None and not getattr(agent, "tracks_cost", True):
        model = agent.describe().get("model")
        raise ValueError(
            f"no price is known for {model!r}, so a cost cap would never trigger; "
            "run without a cap, or use an agent and model that report cost"
        )


class Agent(Protocol):
    """An agent may also set two optional attributes.

    `frames_in_context` (default 1) is how many screenshots it wants per step,
    the current one included. `tracks_cost` (default True) is False if it spends
    money but cannot say how much.
    """

    name: str

    def describe(self) -> dict[str, Any]:
        """Static metadata recorded with results (model, settings)."""

    def reset(self, scenario: Scenario) -> None:
        """Called at the start of every attempt."""

    def act(self, observation: Observation) -> AgentDecision:
        """Choose the next actions (one to four) from the observation."""
