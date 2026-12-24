"""Turning attempts into per-boss and gauntlet scores.

* Score (0-100%), the headline, is 100 times the mean over bosses of the average
  attempt score: 1 for a win, half the boss HP removed otherwise. Equivalently,
  100 * (pass@1 + mean_damage) / 2. It is k-invariant and has a bootstrap CI.
* pass@1 is the mean over bosses of the share of attempts won.
* Mean damage is the mean over bosses of the average share of boss HP removed
  (1 for a win).
* Bosses beaten (pass@k) counts bosses beaten in any attempt; it rises with k
  and only compares between runs with the same k.

Attempts that ended in a harness error say nothing about the agent. They are
counted, but left out of every rate.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any

from .types import AttemptResult

Interval = tuple[float, float]

Z95 = 1.959964
BOOTSTRAP_RESAMPLES = 2000


def attempt_score(attempt: AttemptResult) -> float:
    """Score a single valid attempt on [0, 1]: 1 for a win, half the damage fraction otherwise."""
    return 1.0 if attempt.won else 0.5 * attempt.boss_damage_fraction


def wilson_interval(rate: float, n: float) -> Interval | None:
    """95% Wilson score interval for a success rate over `n` trials."""
    if n <= 0:
        return None
    z2 = Z95 * Z95
    centre = rate + z2 / (2 * n)
    half = Z95 * math.sqrt(rate * (1 - rate) / n + z2 / (4 * n * n))
    scale = 1 + z2 / n
    return round(max(0.0, (centre - half) / scale), 4), round(min(1.0, (centre + half) / scale), 4)


def pass_rate_interval(wins_and_attempts: list[tuple[int, int]]) -> Interval | None:
    """95% interval for the mean of the per-boss win rates.

    A Wilson interval over all attempts. Bosses differ in difficulty, which only
    makes the mean less variable than this assumes, so it errs on the wide side.
    `n` allows for bosses with different numbers of attempts; it is the total
    when they are equal. None if a boss has no attempts.
    """
    if not wins_and_attempts or any(n == 0 for _, n in wins_and_attempts):
        return None
    bosses = len(wins_and_attempts)
    rate = sum(w / n for w, n in wins_and_attempts) / bosses
    return wilson_interval(rate, bosses**2 / sum(1 / n for _, n in wins_and_attempts))


def bootstrap_interval(groups: list[list[float]]) -> Interval | None:
    """95% percentile bootstrap interval for the mean of the group means.

    Attempts are resampled within each boss. The seed is fixed, so a report is
    reproducible. None unless every boss has at least two attempts.
    """
    if not groups or any(len(g) < 2 for g in groups):
        return None
    rng = random.Random(0)
    means = sorted(
        sum(sum(rng.choices(g, k=len(g))) / len(g) for g in groups) / len(groups)
        for _ in range(BOOTSTRAP_RESAMPLES)
    )
    tail = int(BOOTSTRAP_RESAMPLES * 0.025)
    return round(means[tail], 4), round(means[-tail - 1], 4)


@dataclass
class BossScore:
    scenario_id: str
    attempts: int  # without harness errors
    wins: int
    beaten: bool
    score: float
    pass_at_1: float
    best_damage: float
    mean_damage: float
    best_win_time_s: float | None
    deaths: int
    errors: int
    pass_at_1_ci: Interval | None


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
    attempts: int
    errors: int
    timeout_steps: int
    score_ci: Interval | None
    pass_at_1_ci: Interval | None
    mean_damage_ci: Interval | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _valid(attempts: list[AttemptResult]) -> list[AttemptResult]:
    return [a for a in attempts if a.outcome != "error"]


def score_boss(scenario_id: str, attempts: list[AttemptResult]) -> BossScore:
    valid = _valid(attempts)
    wins = [a for a in valid if a.won]
    n = len(valid)
    rate = len(wins) / n if n else 0.0
    mean_score = sum(attempt_score(a) for a in valid) / n if n else 0.0
    return BossScore(
        scenario_id=scenario_id,
        attempts=n,
        wins=len(wins),
        beaten=bool(wins),
        score=round(100 * mean_score, 2),
        pass_at_1=rate,
        best_damage=max((a.boss_damage_fraction for a in valid), default=0.0),
        mean_damage=sum(a.boss_damage_fraction for a in valid) / n if n else 0.0,
        best_win_time_s=min((a.duration_s for a in wins), default=None),
        deaths=sum(1 for a in valid if a.outcome == "died"),
        errors=len(attempts) - n,
        pass_at_1_ci=wilson_interval(rate, n),
    )


def score_gauntlet(
    results: list[AttemptResult], order: list[str] | None = None, *, bootstrap: bool = True
) -> GauntletScore:
    """Score a run. `bootstrap=False` leaves out bootstrap CIs, which are slow to compute."""
    grouped: dict[str, list[AttemptResult]] = defaultdict(list)
    for r in results:
        grouped[r.scenario_id].append(r)
    ids = order or list(grouped)
    bosses = [score_boss(i, grouped.get(i, [])) for i in ids]
    n = len(bosses)
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    lat = sorted(r.latency_p50_s for r in _valid(results))
    damage = [[a.boss_damage_fraction for a in _valid(grouped.get(i, []))] for i in ids]
    attempt_scores = [[attempt_score(a) for a in _valid(grouped.get(i, []))] for i in ids]
    raw_score_ci = bootstrap_interval(attempt_scores) if bootstrap else None
    score_ci = (
        (round(raw_score_ci[0] * 100, 2), round(raw_score_ci[1] * 100, 2))
        if raw_score_ci is not None
        else None
    )
    return GauntletScore(
        bosses=bosses,
        bosses_beaten=sum(b.beaten for b in bosses),
        bosses_total=n,
        score=round(sum(b.score for b in bosses) / n, 2) if n else 0.0,
        pass_at_1=round(sum(b.pass_at_1 for b in bosses) / n, 4) if n else 0.0,
        mean_damage=round(sum(b.mean_damage for b in bosses) / n, 4) if n else 0.0,
        deaths=sum(b.deaths for b in bosses),
        total_cost_usd=round(sum(costs), 4) if costs else None,
        latency_p50_s=lat[len(lat) // 2] if lat else 0.0,
        invalid_steps=sum(r.invalid_steps for r in results),
        attempts=sum(b.attempts for b in bosses),
        errors=sum(b.errors for b in bosses),
        timeout_steps=sum(r.timeout_steps for r in results),
        score_ci=score_ci,
        pass_at_1_ci=pass_rate_interval([(b.wins, b.attempts) for b in bosses]),
        mean_damage_ci=bootstrap_interval(damage) if bootstrap else None,
    )
