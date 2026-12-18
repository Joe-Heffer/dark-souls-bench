"""A simple hand-written strategy.

It reads only the HUD values the real harness can also measure, so it runs on
both backends. It is a reference point, not a strong player: lock on, close
in, hit twice, roll away, heal when low. In a campaign it simply heads
forward and presses interact until a boss bar appears, then fights.
"""

from __future__ import annotations

from typing import Any

from ..scenarios import Scenario
from ..types import Action, AgentDecision, Observation


class ScriptedAgent:
    name = "scripted"

    def describe(self) -> dict[str, Any]:
        return {"agent": self.name}

    def reset(self, scenario: Scenario) -> None:
        self.locked = False
        self.cycle = 0
        self.campaign = scenario.mode == "campaign"

    def act(self, observation: Observation) -> AgentDecision:
        s = observation.state
        if self.campaign and not s.boss_visible:
            self.locked = False  # lock on afresh when the next boss appears
            if s.player_hp_fraction < 0.4 and (s.estus is None or s.estus > 0):
                return AgentDecision([Action.make("use_item")], note="heal")
            return AgentDecision(
                [Action.make("sprint", "forward", 1500), Action.make("interact")],
                note="head onwards",
            )
        if not self.locked:
            self.locked = True
            return AgentDecision([Action.make("toggle_lock_on")], note="lock on")
        if s.player_hp_fraction < 0.4 and (s.estus is None or s.estus > 0):
            return AgentDecision(
                [Action.make("roll", "back"), Action.make("use_item")], note="heal"
            )
        if (
            s.player_stamina is not None
            and s.player_stamina_max
            and s.player_stamina / s.player_stamina_max < 0.45
        ):
            return AgentDecision([Action.make("move", "back", 600)], note="recover stamina")
        self.cycle += 1
        return AgentDecision(
            [
                Action.make("move", "forward", 500),
                Action.make("light_attack"),
                Action.make("light_attack"),
                Action.make("roll", "back"),
            ],
            note=f"attack cycle {self.cycle}",
        )
