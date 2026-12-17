"""Shared data types for the benchmark: actions, game state, observations and results."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class ActionType(StrEnum):
    MOVE = "move"
    ROLL = "roll"
    LIGHT_ATTACK = "light_attack"
    HEAVY_ATTACK = "heavy_attack"
    BLOCK = "block"
    PARRY = "parry"
    USE_ITEM = "use_item"
    TOGGLE_LOCK_ON = "toggle_lock_on"
    CAMERA = "camera"
    WAIT = "wait"


class Direction(StrEnum):
    NONE = "none"
    FORWARD = "forward"
    BACK = "back"
    LEFT = "left"
    RIGHT = "right"
    FORWARD_LEFT = "forward_left"
    FORWARD_RIGHT = "forward_right"
    BACK_LEFT = "back_left"
    BACK_RIGHT = "back_right"


# Actions whose effect depends on a direction.
DIRECTIONAL = {ActionType.MOVE, ActionType.ROLL, ActionType.CAMERA}
# Actions whose length the agent chooses (others have fixed animations).
HELD = {ActionType.MOVE, ActionType.BLOCK, ActionType.CAMERA, ActionType.WAIT}

MIN_DURATION_MS = 100
MAX_DURATION_MS = 1500
MAX_ACTIONS_PER_STEP = 4


class ActionError(ValueError):
    """Raised when an agent produces an action that cannot be parsed."""


@dataclass(frozen=True)
class Action:
    type: ActionType
    direction: Direction = Direction.NONE
    duration_ms: int = 200

    @classmethod
    def make(
        cls, type: str | ActionType, direction: str | Direction = "none", duration_ms: int = 200
    ) -> Action:
        try:
            atype = ActionType(type)
        except ValueError as exc:
            raise ActionError(f"unknown action type {type!r}") from exc
        try:
            adir = Direction(direction or "none")
        except ValueError as exc:
            raise ActionError(f"unknown direction {direction!r}") from exc
        if atype in DIRECTIONAL and adir is Direction.NONE and atype is not ActionType.ROLL:
            raise ActionError(f"{atype.value} needs a direction")
        if atype not in DIRECTIONAL:
            adir = Direction.NONE
        try:
            dur = int(duration_ms)
        except (TypeError, ValueError) as exc:
            raise ActionError(f"bad duration_ms {duration_ms!r}") from exc
        dur = max(MIN_DURATION_MS, min(MAX_DURATION_MS, dur))
        return cls(atype, adir, dur)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Action:
        if not isinstance(data, dict) or "type" not in data:
            raise ActionError(f"action must be an object with a 'type': {data!r}")
        return cls.make(data["type"], data.get("direction", "none"), data.get("duration_ms", 200))

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type.value,
            "direction": self.direction.value,
            "duration_ms": self.duration_ms,
        }

    def describe(self) -> str:
        parts = [self.type.value]
        if self.direction is not Direction.NONE:
            parts.append(self.direction.value)
        if self.type in HELD:
            parts.append(f"{self.duration_ms}ms")
        return " ".join(parts)


def parse_actions(items: Any) -> list[Action]:
    """Parse a list of action dicts, enforcing the per-step limit."""
    if not isinstance(items, list) or not items:
        raise ActionError("actions must be a non-empty list")
    return [Action.from_dict(item) for item in items[:MAX_ACTIONS_PER_STEP]]


WAIT = Action(ActionType.WAIT, Direction.NONE, 300)


@dataclass
class GameState:
    """What the harness can read about the fight (from memory, pixels or the simulator)."""

    player_hp: float
    player_hp_max: float
    boss_hp: float
    boss_hp_max: float
    player_stamina: float | None = None
    player_stamina_max: float | None = None
    estus: int | None = None
    boss_visible: bool = True
    boss_defeated: bool = False
    player_dead: bool = False

    @property
    def player_hp_fraction(self) -> float:
        return self.player_hp / self.player_hp_max if self.player_hp_max else 0.0

    @property
    def boss_hp_fraction(self) -> float:
        return self.boss_hp / self.boss_hp_max if self.boss_hp_max else 0.0

    def hud_text(self) -> str:
        lines = [f"Player HP: {self.player_hp_fraction:.0%}"]
        if self.player_stamina is not None and self.player_stamina_max:
            lines.append(f"Stamina: {self.player_stamina / self.player_stamina_max:.0%}")
        if self.estus is not None:
            lines.append(f"Estus flasks left: {self.estus}")
        lines.append(
            f"Boss HP: {self.boss_hp_fraction:.0%}" if self.boss_visible else "Boss HP: not visible"
        )
        return "\n".join(lines)


@dataclass
class Observation:
    step: int
    elapsed_s: float
    time_limit_s: float
    state: GameState
    frame_jpeg: bytes | None = None
    history: list[str] = field(default_factory=list)
    show_hud: bool = True


@dataclass
class AgentDecision:
    actions: list[Action]
    note: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    error: str | None = None


@dataclass
class StepRecord:
    step: int
    elapsed_s: float
    latency_s: float
    actions: list[dict[str, Any]]
    player_hp: float
    boss_hp: float
    note: str = ""
    error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None


@dataclass
class AttemptResult:
    scenario_id: str
    attempt: int
    outcome: str  # "won" | "died" | "timeout" | "max_steps" | "error"
    boss_damage_fraction: float
    duration_s: float
    steps: int
    latency_p50_s: float
    latency_p95_s: float
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    invalid_steps: int = 0
    error: str | None = None

    @property
    def won(self) -> bool:
        return self.outcome == "won"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["won"] = self.won
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AttemptResult:
        data = {k: v for k, v in data.items() if k != "won"}
        return cls(**data)
