"""The interface every game backend implements."""

from __future__ import annotations

from typing import Any, Protocol

from ..scenarios import Scenario
from ..types import Action, ActReport, Frame, GameEvent, GameState

MOTION_SPACING_S = 0.2  # aimed-for time between motion frames
MIN_SPACING_S = 0.15
MAX_SPACING_S = 1.0  # a frame from longer ago does not show motion


def pick_motion(times: list[float], now: float, count: int) -> list[int]:
    """Indices (oldest first) of up to `count` earlier frames that show recent motion.

    `times` is in ascending order. Working back from `now`, each pick is the
    newest frame at least MIN_SPACING_S before the last one. The search stops
    at a gap over MAX_SPACING_S.
    """
    picked: list[int] = []
    last = now
    for i in range(len(times) - 1, -1, -1):
        if len(picked) >= count or last - times[i] > MAX_SPACING_S:
            break
        if last - times[i] >= MIN_SPACING_S - 1e-9:
            picked.append(i)
            last = times[i]
    return picked[::-1]


class GameBackend(Protocol):
    def load_checkpoint(self, scenario: Scenario, attempt: int) -> None:
        """Put the game at the start of the scenario's boss fight, ready to play."""

    def read_state(self) -> GameState:
        """Return the current fight state."""

    def observe(self) -> bytes | None:
        """Return the current screen as JPEG bytes (or None if unavailable)."""

    def motion_frames(self, count: int) -> list[Frame]:
        """Up to `count` frames from just before the last `observe`, oldest first.

        They come from while the previous actions ran, so there may be fewer
        (none at the start of an attempt).
        """

    def act(self, actions: list[Action]) -> ActReport:
        """Perform the actions in order, blocking until they finish.

        Actions that have not started are dropped if the player takes a big hit
        or dies, or the boss is defeated, so the agent can react.
        """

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

    def motion_frames(self, count: int) -> list[Frame]:
        """Up to `count` frames from just before the last `observe`, oldest first.

        They come from while the previous actions ran, so there may be fewer
        (none at the start of an attempt).
        """

    def act(self, actions: list[Action]) -> ActReport:
        """Perform the actions in order, blocking until they finish.

        Actions that have not started are dropped if the player takes a big hit
        or dies, or the boss is defeated, so the agent can react.
        """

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
