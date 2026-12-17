"""Turning attempts into per-boss and gauntlet scores.

* A boss counts as beaten if any of its k attempts won (pass@k).
* pass@1 is the mean win rate over attempts.
* Gauntlet score (0-100) = mean over bosses of (1 if beaten else best boss
  damage fraction), times 100. Bosses beaten is the headline number; the score
  separates agents that beat the same number of bosses.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any

from .types import AttemptResult


@dataclass
class BossScore:
    scenario_id: str
    attempts: int
    wins: int
    beaten: bool
    pass_at_1: float
    best_damage: float
    mean_damage: float
    best_win_time_s: float | None
    deaths: int

    @property
    def credit(self) -> float:
        return 1.0 if self.beaten else self.best_damage


@dataclass
class GauntletScore:
    bosses: list[BossScore]
    bosses_beaten: int
    bosses_total: int
    score: float
    pass_at_1: float
    mean_damage: float
    deaths: int
    total_cost_usd: float | None
    latency_p50_s: float
    invalid_steps: int

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["bosses"] = [asdict(b) | {"credit": b.credit} for b in self.bosses]
        return data


def score_boss(scenario_id: str, attempts: list[AttemptResult]) -> BossScore:
    wins = [a for a in attempts if a.won]
    n = len(attempts)
    return BossScore(
        scenario_id=scenario_id,
        attempts=n,
        wins=len(wins),
        beaten=bool(wins),
        pass_at_1=len(wins) / n if n else 0.0,
        best_damage=max((a.boss_damage_fraction for a in attempts), default=0.0),
        mean_damage=sum(a.boss_damage_fraction for a in attempts) / n if n else 0.0,
        best_win_time_s=min((a.duration_s for a in wins), default=None),
        deaths=sum(1 for a in attempts if a.outcome == "died"),
    )


def score_gauntlet(results: list[AttemptResult], order: list[str] | None = None) -> GauntletScore:
    grouped: dict[str, list[AttemptResult]] = defaultdict(list)
    for r in results:
        grouped[r.scenario_id].append(r)
    ids = order or list(grouped)
    bosses = [score_boss(i, grouped.get(i, [])) for i in ids]
    n = len(bosses)
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    lat = sorted(r.latency_p50_s for r in results)
    return GauntletScore(
        bosses=bosses,
        bosses_beaten=sum(b.beaten for b in bosses),
        bosses_total=n,
        score=round(100 * sum(b.credit for b in bosses) / n, 2) if n else 0.0,
        pass_at_1=round(sum(b.pass_at_1 for b in bosses) / n, 4) if n else 0.0,
        mean_damage=round(sum(b.mean_damage for b in bosses) / n, 4) if n else 0.0,
        deaths=sum(b.deaths for b in bosses),
        total_cost_usd=round(sum(costs), 4) if costs else None,
        latency_p50_s=lat[len(lat) // 2] if lat else 0.0,
        invalid_steps=sum(r.invalid_steps for r in results),
    )
