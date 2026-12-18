"""Uniform random baseline: the floor any real agent should clear."""

from __future__ import annotations

import random
from typing import Any

from ..scenarios import Scenario
from ..types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    DIRECTIONAL,
    DPAD_DIRECTIONS,
    MAX_DURATION_MS,
    MIN_DURATION_MS,
    Action,
    ActionType,
    AgentDecision,
    Direction,
    Observation,
)

_DIRS = [d for d in Direction if d is not Direction.NONE]


class RandomAgent:
    name = "random"

    def __init__(self, seed: int = 0):
        self.seed = seed
        self.rng = random.Random(seed)
        self.actions = BOSS_ACTIONS

    def describe(self) -> dict[str, Any]:
        return {"agent": self.name, "seed": self.seed}

    def reset(self, scenario: Scenario) -> None:
        self.rng = random.Random(f"{self.seed}:{scenario.id}")
        self.actions = CAMPAIGN_ACTIONS if scenario.mode == "campaign" else BOSS_ACTIONS

    def act(self, observation: Observation) -> AgentDecision:
        atype = self.rng.choice(self.actions)
        if atype is ActionType.DPAD:
            direction = self.rng.choice(sorted(DPAD_DIRECTIONS))
        elif atype in DIRECTIONAL:
            direction = self.rng.choice(_DIRS)
        else:
            direction = Direction.NONE
        dur = self.rng.randint(MIN_DURATION_MS, MAX_DURATION_MS // 2)
        return AgentDecision(actions=[Action.make(atype, direction, dur)])
