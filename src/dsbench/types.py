"""Shared data types for the benchmark: actions, game state, observations and results."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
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
    # Campaign (New Game) only: exploring, talking and menus.
    INTERACT = "interact"
    SPRINT = "sprint"
    DPAD = "dpad"
    OPEN_MENU = "open_menu"
    MENU_BACK = "menu_back"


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
DIRECTIONAL = {
    ActionType.MOVE,
    ActionType.ROLL,
    ActionType.CAMERA,
    ActionType.SPRINT,
    ActionType.DPAD,
}
# Actions whose length the agent chooses (others have fixed animations).
HELD = {
    ActionType.MOVE,
    ActionType.BLOCK,
    ActionType.CAMERA,
    ActionType.WAIT,
    ActionType.SPRINT,
}
# Actions only offered in campaign mode, so boss-fight results stay comparable.
CAMPAIGN_ONLY = {
    ActionType.INTERACT,
    ActionType.SPRINT,
    ActionType.DPAD,
    ActionType.OPEN_MENU,
    ActionType.MENU_BACK,
}
BOSS_ACTIONS = [t for t in ActionType if t not in CAMPAIGN_ONLY]
CAMPAIGN_ACTIONS = list(ActionType)
# D-pad presses use the four main directions: forward = up, back = down.
DPAD_DIRECTIONS = {Direction.FORWARD, Direction.BACK, Direction.LEFT, Direction.RIGHT}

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
        if atype is ActionType.DPAD and adir not in DPAD_DIRECTIONS:
            raise ActionError("dpad needs forward, back, left or right")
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


def parse_usable_actions(items: Any, allowed: list[ActionType]) -> tuple[list[Action], str | None]:
    """The actions up to the first one that cannot be used, and what was wrong with it.

    Later actions are left out too, as they were planned to follow the bad one.
    Raises ActionError if there is nothing to perform.
    """
    if not isinstance(items, list) or not items:
        raise ActionError("actions must be a non-empty list")
    actions: list[Action] = []
    for item in items[:MAX_ACTIONS_PER_STEP]:
        # The prompts say that "none" means forward for these two.
        if (
            isinstance(item, dict)
            and item.get("type") in ("move", "sprint")
            and item.get("direction", "none") in ("none", None)
        ):
            item = item | {"direction": "forward"}
        try:
            action = Action.from_dict(item)
            if action.type not in allowed:
                raise ActionError(f"campaign-only action in a boss fight: {action.type.value}")
        except ActionError as exc:
            if not actions:
                raise
            return actions, str(exc)
        actions.append(action)
    return actions, None


# Losing this fraction of full health while actions run drops the rest of them.
HIT_INTERRUPT_FRACTION = 0.15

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
    # Campaign mode: running totals since New Game.
    bosses_defeated: int = 0
    deaths: int = 0
    # Campaign mode: milestones, which stay True once reached.
    bonfire_lit: bool = False
    boss_reached: bool = False

    @property
    def player_hp_fraction(self) -> float:
        return self.player_hp / self.player_hp_max if self.player_hp_max else 0.0

    @property
    def boss_hp_fraction(self) -> float:
        return self.boss_hp / self.boss_hp_max if self.boss_hp_max else 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GameState:
        return cls(**_known(cls, data))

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
class Frame:
    """A screenshot from shortly before the current one, to show motion."""

    jpeg: bytes
    age_s: float  # seconds before the current screenshot


@dataclass
class ActReport:
    """What a backend did with a step's actions."""

    performed: int  # actions started, including one that was cut short
    interrupted: str | None = None  # why the rest were dropped: "hit", "died", "boss_defeated"


@dataclass
class Observation:
    step: int
    elapsed_s: float
    time_limit_s: float
    state: GameState
    frame_jpeg: bytes | None = None
    history: list[str] = field(default_factory=list)
    show_hud: bool = True
    motion_frames: list[Frame] = field(default_factory=list)  # oldest first
    assist: bool = True  # whether to give the agent the general tips (see assist.py)
    feedback: list[str] = field(default_factory=list)  # signs that the agent is stuck
    view_change: float | None = None  # since the last step's screenshot; for the logs


@dataclass
class AgentDecision:
    actions: list[Action]
    note: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    error: str | None = None
    timed_out: bool = False
    request_failed: bool = False  # the API call failed, so the model was not heard from
    # What was wrong with an action that could not be used. The agent is told.
    rejected: str | None = None
    # What was asked and answered, for analysis only (written to traces/). A
    # "system" and "tools" entry is stored once per run rather than every step.
    trace: dict[str, Any] = field(default_factory=dict)


@dataclass
class GameEvent:
    """Something the backend saw happen between two observations."""

    kind: str  # "action" from every backend; others depend on the backend
    t: float  # on the backend's clock (`now()`), when it began
    data: dict[str, Any] = field(default_factory=dict)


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
    timed_out: bool = False
    performed: int | None = None  # how many of `actions` were started
    interrupted: str | None = None
    recorded_at: str = ""  # UTC wall-clock time at the end of the step
    decided_at_s: float = 0.0  # game clock, like elapsed_s: when the agent had answered
    acted_at_s: float = 0.0  # game clock: when the actions had finished
    observe_s: float = 0.0  # wall-clock time taken to capture the screen
    act_s: float = 0.0  # wall-clock time taken to perform the actions
    state_before: dict[str, Any] = field(default_factory=dict)  # what the agent decided from
    state_after: dict[str, Any] = field(default_factory=dict)
    frame: str | None = None  # frame file relative to the run (with --save-frames)
    frame_bytes: int = 0
    rejected: str | None = None  # why some of the agent's actions could not be used
    feedback: list[str] = field(default_factory=list)  # what the agent was told about being stuck
    view_change: float | None = None  # since the last step's screenshot (see assist.py)


def _known(cls: type[Any], data: dict[str, Any]) -> dict[str, Any]:
    """Only the keys that are fields of `cls`, so rows may carry extra columns."""
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


@dataclass
class CampaignEvent:
    """Something that happened during a campaign: a boss kill, a death or a milestone."""

    kind: str  # "boss_defeated" | "died" | "bonfire_lit" | "boss_reached"
    step: int
    elapsed_s: float
    count: int  # running total of this kind, including this one
    frame: str | None = None  # frame file saved with the event, relative to the run

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CampaignEvent:
        return cls(**_known(cls, data))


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
    timeout_steps: int = 0
    interrupted_steps: int = 0
    metrics: dict[str, Any] = field(default_factory=dict)  # see telemetry.Metrics

    @property
    def won(self) -> bool:
        return self.outcome == "won"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["won"] = self.won
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AttemptResult:
        return cls(**_known(cls, data))


@dataclass
class CampaignResult:
    """The outcome of one New Game run."""

    outcome: str  # "budget" | "max_steps" | "max_cost" | "error"
    bosses_defeated: int
    deaths: int
    duration_s: float
    steps: int
    boss_times_s: list[float]  # elapsed time at each boss kill
    latency_p50_s: float
    latency_p95_s: float
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    invalid_steps: int = 0
    error: str | None = None
    timeout_steps: int = 0
    interrupted_steps: int = 0
    metrics: dict[str, Any] = field(default_factory=dict)  # see telemetry.Metrics
    milestones: dict[str, float] = field(default_factory=dict)  # when each was reached
    progress: dict[str, Any] = field(default_factory=dict)  # see progress.Progress

    @property
    def rank_key(self) -> tuple[int, int, float]:
        """Sorts best first: bosses, then who got there sooner.

        Milestones only separate runs that defeated no boss.
        """
        if self.bosses_defeated:
            return -self.bosses_defeated, 0, sum(self.boss_times_s)
        return 0, -len(self.milestones), sum(self.milestones.values())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CampaignResult:
        return cls(**_known(cls, data))
