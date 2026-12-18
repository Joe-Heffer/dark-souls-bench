"""Scenario definitions: one boss fight, starting from a fixed checkpoint save."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .types import Action

DEFAULT_SCENARIOS = Path(__file__).resolve().parents[2] / "scenarios" / "gauntlet.yaml"


@dataclass
class MockParams:
    """Tuning for the simulated fight used in tests and dry runs."""

    boss_hp: float = 400.0
    boss_damage: float = 90.0
    boss_reach: float = 3.0
    windup_s: float = 0.8
    gap_s: tuple[float, float] = (1.0, 2.5)


@dataclass
class Scenario:
    id: str
    name: str
    order: int
    save_file: str
    time_limit_s: float = 300.0
    estus: int = 5
    brief: str = ""
    entry_actions: list[Action] = field(default_factory=list)
    mock: MockParams = field(default_factory=MockParams)
    mode: str = "boss"  # "boss" (one fight from a checkpoint) or "campaign" (New Game)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Scenario:
        mock = dict(data.get("mock") or {})
        if "gap_s" in mock:
            mock["gap_s"] = tuple(mock["gap_s"])
        return cls(
            id=data["id"],
            name=data["name"],
            order=int(data.get("order", 0)),
            save_file=data.get("save_file", f"{data['id']}.sl2"),
            time_limit_s=float(data.get("time_limit_s", 300)),
            estus=int(data.get("estus", 5)),
            brief=data.get("brief", "").strip(),
            entry_actions=[Action.from_dict(a) for a in data.get("entry_actions") or []],
            mock=MockParams(**mock),
        )


def load_scenarios(
    path: str | Path = DEFAULT_SCENARIOS, only: list[str] | None = None
) -> list[Scenario]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    scenarios = sorted((Scenario.from_dict(s) for s in raw["scenarios"]), key=lambda s: s.order)
    if only:
        wanted = set(only)
        unknown = wanted - {s.id for s in scenarios}
        if unknown:
            raise ValueError(f"unknown scenario id(s): {', '.join(sorted(unknown))}")
        scenarios = [s for s in scenarios if s.id in wanted]
    return scenarios


CAMPAIGN_BRIEF = (
    "A new Knight has just been created and the game is starting. Play Dark Souls "
    "Remastered from the beginning: explore, light bonfires, and find and defeat as "
    "many bosses as you can before time runs out. Dying sends you back to the last "
    "bonfire you rested at; it does not end the run."
)


def campaign_scenario(budget_s: float) -> Scenario:
    """The pseudo-scenario agents receive at the start of a campaign."""
    return Scenario(
        id="campaign",
        name="New Game",
        order=0,
        save_file="",
        time_limit_s=budget_s,
        estus=0,
        brief=CAMPAIGN_BRIEF,
        mode="campaign",
    )
