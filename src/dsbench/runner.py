"""The episode loops: one attempt at one boss, or one New Game campaign."""

from __future__ import annotations

import logging
import statistics
import time
from collections import deque
from typing import Any

from .agents.base import Agent, require_known_cost
from .backends.base import CampaignBackend, GameBackend
from .results import RunRecorder
from .scenarios import Scenario, campaign_scenario
from .types import (
    WAIT,
    Action,
    ActReport,
    AgentDecision,
    AttemptResult,
    CampaignEvent,
    CampaignResult,
    Observation,
    StepRecord,
)

log = logging.getLogger(__name__)

HISTORY_LEN = 8


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


class _Usage:
    """Running totals of agent latency, tokens, cost, timeouts and invalid replies."""

    def __init__(self) -> None:
        self.latencies: list[float] = []
        self.input_tokens = 0
        self.output_tokens = 0
        self.invalid = 0
        self.timeouts = 0
        self.interrupted = 0
        self.cost: float | None = None

    def add(self, decision: AgentDecision, latency: float) -> None:
        self.latencies.append(latency)
        if decision.timed_out:
            self.timeouts += 1
        elif decision.error:
            self.invalid += 1
        u = decision.usage
        for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            self.input_tokens += int(u.get(key, 0) or 0)
        self.output_tokens += int(u.get("output_tokens", 0) or 0)
        if decision.cost_usd is not None:
            self.cost = (self.cost or 0.0) + decision.cost_usd

    @property
    def p50(self) -> float:
        return round(_percentile(self.latencies, 50), 3)

    @property
    def p95(self) -> float:
        return round(_percentile(self.latencies, 95), 3)

    @property
    def cost_rounded(self) -> float | None:
        return round(self.cost, 4) if self.cost is not None else None


def _decide(agent: Agent, obs: Observation) -> tuple[AgentDecision, float]:
    t0 = time.monotonic()
    try:
        decision = agent.act(obs)
    except TimeoutError as exc:
        log.warning("agent timed out: %s", exc)
        decision = AgentDecision([WAIT], error=f"timeout: {exc}", timed_out=True)
    except Exception as exc:  # an agent crash costs the step, not the run
        log.exception("agent error")
        decision = AgentDecision([WAIT], error=f"{type(exc).__name__}: {exc}")
    return decision, time.monotonic() - t0


def _motion_count(agent: Agent) -> int:
    """How many frames before the current one the agent wants."""
    return max(0, int(getattr(agent, "frames_in_context", 1)) - 1)


def _describe(actions: list[Action], report: ActReport) -> str:
    """The actions that were performed, for the agent's history."""
    text = ", ".join(a.describe() for a in actions[: report.performed]) or "nothing"
    if report.interrupted:
        dropped = len(actions) - report.performed
        text += f" [cut short: {report.interrupted}; {dropped} action(s) dropped]"
    return text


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
    usage = _Usage()
    motion = _motion_count(agent)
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
                motion_frames=backend.motion_frames(motion),
            )
            if recorder:
                recorder.save_frame(scenario.id, attempt, step, obs.frame_jpeg)

            decision, latency = _decide(agent, obs)
            usage.add(decision, latency)
            if simulate_latency:
                backend.elapse(latency)

            actions = decision.actions or [WAIT]
            report = backend.act(actions)
            usage.interrupted += report.interrupted is not None

            after = backend.read_state()
            history.append(
                f"t={elapsed:5.1f}s {_describe(actions, report)}"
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
                        timed_out=decision.timed_out,
                        performed=report.performed,
                        interrupted=report.interrupted,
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
        latency_p50_s=usage.p50,
        latency_p95_s=usage.p95,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=usage.cost_rounded,
        invalid_steps=usage.invalid,
        error=error,
        timeout_steps=usage.timeouts,
        interrupted_steps=usage.interrupted,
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


def run_campaign(
    backend: CampaignBackend,
    agent: Agent,
    *,
    budget_s: float,
    recorder: RunRecorder | None = None,
    max_steps: int = 100_000,
    max_cost_usd: float | None = None,
    show_hud: bool = True,
    simulate_latency: bool = True,
) -> CampaignResult:
    """Play from New Game until the time budget, step limit or cost cap runs out.

    Deaths do not end the run. Boss kills and deaths are logged as events,
    each with the frame on screen when it was detected.
    """
    require_known_cost(agent, max_cost_usd)
    backend.start_new_game()
    agent.reset(campaign_scenario(budget_s))
    start = backend.now()
    history: deque[str] = deque(maxlen=HISTORY_LEN)
    usage = _Usage()
    motion = _motion_count(agent)
    kills = deaths = 0
    boss_times: list[float] = []
    outcome, error = "max_steps", None
    step = 0

    try:
        for step in range(1, max_steps + 1):
            state = backend.read_state()
            elapsed = backend.now() - start
            frame = backend.observe()
            motion_frames = backend.motion_frames(motion)
            for kind, total in (("boss_defeated", state.bosses_defeated), ("died", state.deaths)):
                seen = kills if kind == "boss_defeated" else deaths
                for count in range(seen + 1, total + 1):
                    log.info("  %s #%d at %.0fs (step %d)", kind, count, elapsed, step)
                    event = CampaignEvent(kind, step, round(elapsed, 2), count)
                    if recorder:
                        recorder.record_event(event, frame)
                    if kind == "boss_defeated":
                        boss_times.append(event.elapsed_s)
            kills, deaths = state.bosses_defeated, state.deaths
            if elapsed >= budget_s:
                outcome = "budget"
                break
            if max_cost_usd is not None and (usage.cost or 0.0) >= max_cost_usd:
                outcome = "max_cost"
                break

            obs = Observation(
                step=step,
                elapsed_s=elapsed,
                time_limit_s=budget_s,
                state=state,
                frame_jpeg=frame,
                history=list(history),
                show_hud=show_hud,
                motion_frames=motion_frames,
            )
            if recorder:
                recorder.save_frame("campaign", 1, step, frame)

            decision, latency = _decide(agent, obs)
            usage.add(decision, latency)
            if simulate_latency:
                backend.elapse(latency)
            actions = decision.actions or [WAIT]
            report = backend.act(actions)
            usage.interrupted += report.interrupted is not None

            after = backend.read_state()
            history.append(
                f"t={elapsed:6.1f}s {_describe(actions, report)}"
                f" -> player HP {after.player_hp_fraction:.0%}"
                + (f", boss HP {after.boss_hp_fraction:.0%}" if after.boss_visible else "")
            )
            if recorder:
                recorder.record_step(
                    "campaign",
                    1,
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
                        timed_out=decision.timed_out,
                        performed=report.performed,
                        interrupted=report.interrupted,
                    ),
                )
    except Exception as exc:
        log.exception("campaign failed")
        outcome, error = "error", f"{type(exc).__name__}: {exc}"

    return CampaignResult(
        outcome=outcome,
        bosses_defeated=kills,
        deaths=deaths,
        duration_s=round(backend.now() - start, 2),
        steps=step,
        boss_times_s=boss_times,
        latency_p50_s=usage.p50,
        latency_p95_s=usage.p95,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=usage.cost_rounded,
        invalid_steps=usage.invalid,
        error=error,
        timeout_steps=usage.timeouts,
        interrupted_steps=usage.interrupted,
    )
