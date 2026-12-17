"""The interface every agent implements."""

from __future__ import annotations

from typing import Any, Protocol

from ..scenarios import Scenario
from ..types import AgentDecision, Observation


class Agent(Protocol):
    name: str

    def describe(self) -> dict[str, Any]:
        """Static metadata recorded with results (model, settings)."""

    def reset(self, scenario: Scenario) -> None:
        """Called at the start of every attempt."""

    def act(self, observation: Observation) -> AgentDecision:
        """Choose the next actions (one to four) from the observation."""
