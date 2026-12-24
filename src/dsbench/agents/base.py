"""The interface every agent implements."""

from __future__ import annotations

from typing import Any, Protocol

from ..scenarios import Scenario
from ..types import AgentDecision, Observation

DEFAULT_DECISION_TIMEOUT_S = 10.0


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
