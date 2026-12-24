"""Diagnostics of how far a campaign got. They take no part in the ranking.

Everything here comes from the health bars read off the screen, the death and
kill counters, and how much the view changed after the agent tried to move.
"""

from __future__ import annotations

from typing import Any

from .types import GameState

# A boss bar that goes and returns within this time, with no death or kill in
# between, is the same encounter: pixel readings can drop out for a moment.
SAME_ENCOUNTER_S = 30.0


class Progress:
    """Call `state` once per step, and `moved` after each attempt to move or turn."""

    def __init__(self) -> None:
        self.encounters = 0
        self.best_damage = 0.0
        self.moves = self.blocked_moves = 0
        self.longest_life_s = 0.0
        self._life_start = 0.0
        self._kills = self._deaths = 0
        self._previous: float | None = None  # boss damage at the last reading, if visible
        self._last_seen: float | None = None  # when the current encounter's bar was last seen

    def state(self, s: GameState, elapsed_s: float) -> None:
        killed, died = s.bosses_defeated > self._kills, s.deaths > self._deaths
        self._kills, self._deaths = s.bosses_defeated, s.deaths
        if killed:
            # A kill counts as an encounter even if the bar was never read twice.
            if self._last_seen is None:
                self.encounters += 1
            self.best_damage = 1.0
        if died:
            self.longest_life_s = max(self.longest_life_s, elapsed_s - self._life_start)
            self._life_start = elapsed_s
        if killed or died:
            self._previous = self._last_seen = None
            return
        damage = 1 - s.boss_hp_fraction if s.boss_visible else None
        # Two readings in a row are needed, so that one misread bar counts for nothing.
        if damage is not None and self._previous is not None:
            if self._last_seen is None or elapsed_s - self._last_seen > SAME_ENCOUNTER_S:
                self.encounters += 1
            self._last_seen = elapsed_s
            self.best_damage = max(self.best_damage, min(damage, self._previous))
        self._previous = damage

    def moved(self, blocked: bool) -> None:
        self.moves += 1
        self.blocked_moves += blocked

    def to_dict(self, duration_s: float) -> dict[str, Any]:
        longest = max(self.longest_life_s, duration_s - self._life_start)
        return {
            "boss_encounters": self.encounters,
            "best_boss_damage": round(max(0.0, min(1.0, self.best_damage)), 4),
            "longest_life_s": round(longest, 2),
            "deaths_per_hour": (
                round(self._deaths * 3600 / duration_s, 2) if duration_s > 0 else None
            ),
            "blocked_move_share": (
                round(self.blocked_moves / self.moves, 4) if self.moves else None
            ),
        }
