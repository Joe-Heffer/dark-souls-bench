"""The interface every game backend implements."""

from __future__ import annotations

from typing import Any, Protocol

from ..scenarios import Scenario
from ..types import Action, GameEvent, GameState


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

    def drain_events(self) -> list[GameEvent]:
        """Return and forget what has happened since the last call, for the logs.

        Collecting events must not slow the game or change what the agent sees.
        """

    def describe(self) -> dict[str, Any]:
        """Settings recorded with results. No personal paths."""

    def close(self) -> None:
        """Release resources and restore anything the backend changed."""


class CampaignBackend(Protocol):
    """A backend that can play from New Game instead of from a boss checkpoint."""

    def start_new_game(self) -> None:
        """Start a New Game with the standard character and hand over control."""

    def read_state(self) -> GameState:
        """Current state; `bosses_defeated` and `deaths` are running totals."""

    def observe(self) -> bytes | None:
        """Return the current screen as JPEG bytes (or None if unavailable)."""

    def act(self, actions: list[Action]) -> None:
        """Perform the actions in order. Blocks until they finish."""

    def elapse(self, seconds: float) -> None:
        """Account for wall-clock time spent by the agent deciding."""

    def now(self) -> float:
        """Seconds on the backend's clock."""

    def drain_events(self) -> list[GameEvent]:
        """Return and forget what has happened since the last call, for the logs.

        Collecting events must not slow the game or change what the agent sees.
        """

    def describe(self) -> dict[str, Any]:
        """Settings recorded with results. No personal paths."""

    def close(self) -> None:
        """Release resources and restore anything the backend changed."""
