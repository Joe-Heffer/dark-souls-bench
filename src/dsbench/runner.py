"""The episode loop: one attempt at one boss."""

from __future__ import annotations

import logging
import statistics
import time
from collections import deque
from typing import Any

from .agents.base import Agent
from .backends.base import GameBackend
from .results import RunRecorder
from .scenarios import Scenario
from .types import WAIT, AgentDecision, AttemptResult, Observation, StepRecord

log = logging.getLogger(__name__)

HISTORY_LEN = 8


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


def run_attempt(
    backend: GameBackend,
    agent: Agent,
    scenario: Scenario,
    attempt: int,
    *,
    recorder: RunRecorder | None = None,
    max_steps: int = 2000,
    show_hud: bool = True,
    simulate_latency: bool = True,
) -> AttemptResult:
    backend.load_checkpoint(scenario, attempt)
    agent.reset(scenario)
    start = backend.now()
    start_boss = backend.read_state()
    boss_max = start_boss.boss_hp_max or 1.0

    history: deque[str] = deque(maxlen=HISTORY_LEN)
    latencies: list[float] = []
    in_tok = out_tok = invalid = 0
    cost: float | None = None
    lowest_boss_hp = start_boss.boss_hp
    outcome, error = "max_steps", None
    step = 0

    try:
        for step in range(1, max_steps + 1):
            state = backend.read_state()
            elapsed = backend.now() - start
            if state.boss_visible:
                lowest_boss_hp = min(lowest_boss_hp, state.boss_hp)
            if state.boss_defeated:
                outcome, lowest_boss_hp = "won", 0.0
                break
            if state.player_dead:
                outcome = "died"
                break
            if elapsed >= scenario.time_limit_s:
                outcome = "timeout"
                break

            obs = Observation(
                step=step,
                elapsed_s=elapsed,
                time_limit_s=scenario.time_limit_s,
                state=state,
                frame_jpeg=backend.observe(),
                history=list(history),
                show_hud=show_hud,
            )
            if recorder:
                recorder.save_frame(scenario.id, attempt, step, obs.frame_jpeg)

            t0 = time.monotonic()
            try:
                decision = agent.act(obs)
            except Exception as exc:  # an agent crash costs the step, not the run
                log.exception("agent error")
                decision = AgentDecision([WAIT], error=f"{type(exc).__name__}: {exc}")
            latency = time.monotonic() - t0
            latencies.append(latency)
            if simulate_latency:
                backend.elapse(latency)

            actions = decision.actions or [WAIT]
            backend.act(actions)

            if decision.error:
                invalid += 1
            in_tok += int(decision.usage.get("input_tokens", 0) or 0)
            in_tok += int(decision.usage.get("cache_read_input_tokens", 0) or 0)
            in_tok += int(decision.usage.get("cache_creation_input_tokens", 0) or 0)
            out_tok += int(decision.usage.get("output_tokens", 0) or 0)
            if decision.cost_usd is not None:
                cost = (cost or 0.0) + decision.cost_usd

            after = backend.read_state()
            history.append(
                f"t={elapsed:5.1f}s {', '.join(a.describe() for a in actions)}"
                f" -> player HP {after.player_hp_fraction:.0%},"
                f" boss HP {after.boss_hp_fraction:.0%}"
            )
            if recorder:
                recorder.record_step(
                    scenario.id,
                    attempt,
                    StepRecord(
                        step=step,
                        elapsed_s=round(elapsed, 3),
                        latency_s=round(latency, 3),
                        actions=[a.to_dict() for a in actions],
                        player_hp=after.player_hp,
                        boss_hp=after.boss_hp,
                        note=decision.note,
                        error=decision.error,
                        usage=decision.usage,
                        cost_usd=decision.cost_usd,
                    ),
                )
    except Exception as exc:
        log.exception("attempt failed")
        outcome, error = "error", f"{type(exc).__name__}: {exc}"

    result = AttemptResult(
        scenario_id=scenario.id,
        attempt=attempt,
        outcome=outcome,
        boss_damage_fraction=round(max(0.0, min(1.0, 1 - lowest_boss_hp / boss_max)), 4),
        duration_s=round(backend.now() - start, 2),
        steps=step,
        latency_p50_s=round(_percentile(latencies, 50), 3),
        latency_p95_s=round(_percentile(latencies, 95), 3),
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=round(cost, 4) if cost is not None else None,
        invalid_steps=invalid,
        error=error,
    )
    if recorder:
        recorder.record_attempt(result)
    return result


def run_gauntlet(
    backend: GameBackend,
    agent: Agent,
    scenarios: list[Scenario],
    attempts: int,
    *,
    recorder: RunRecorder | None = None,
    **kwargs: Any,
) -> list[AttemptResult]:
    results = []
    for scenario in scenarios:
        for i in range(1, attempts + 1):
            log.info("%s attempt %d/%d", scenario.name, i, attempts)
            r = run_attempt(backend, agent, scenario, i, recorder=recorder, **kwargs)
            log.info(
                "  -> %s, boss damage %.0f%%, %.0fs",
                r.outcome,
                r.boss_damage_fraction * 100,
                r.duration_s,
            )
            results.append(r)
    return results
