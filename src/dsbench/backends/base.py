"""The interface every game backend implements."""

from __future__ import annotations

from typing import Protocol

from ..scenarios import Scenario
from ..types import Action, GameState


class GameBackend(Protocol):
    def load_checkpoint(self, scenario: Scenario, attempt: int) -> None:
        """Put the game at the start of the scenario's boss fight, ready to play."""

    def read_state(self) -> GameState:
        """Return the current fight state."""

    def observe(self) -> bytes | None:
        """Return the current screen as JPEG bytes (or None if unavailable)."""

    def act(self, actions: list[Action]) -> None:
        """Perform the actions in order. Blocks until they finish."""

    def elapse(self, seconds: float) -> None:
        """Account for wall-clock time spent by the agent deciding.

        The real game keeps running on its own, so this is a no-op there. The
        simulator advances its clock so that slow agents are punished in the
        same way.
        """

    def now(self) -> float:
        """Seconds on the backend's clock (game time for the simulator)."""

    def close(self) -> None:
        """Release resources and restore anything the backend changed."""
