"""The episode loops: one attempt at one boss, or one New Game campaign."""

from __future__ import annotations

import logging
import statistics
import time
from collections import deque
from dataclasses import asdict
from typing import Any

from .agents.base import Agent, require_known_cost
from .assist import HISTORY_LEN, UNASSISTED_HISTORY_LEN, Coach
from .backends.base import CampaignBackend, GameBackend
from .progress import Progress
from .results import RunRecorder
from .scenarios import Scenario, campaign_scenario
from .telemetry import Metrics, exception_trace, utc_now
from .types import (
    WAIT,
    Action,
    ActReport,
    AgentDecision,
    AttemptResult,
    CampaignEvent,
    CampaignResult,
    Frame,
    GameEvent,
    GameState,
    Observation,
    StepRecord,
)

log = logging.getLogger(__name__)

# A run stops after this many failed API calls with no reply from the model between them.
MAX_REQUEST_FAILURES = 20


class RequestsFailingError(RuntimeError):
    """The model's API keeps failing, so carrying on would not test the model."""


class RequestFailures:
    """Counts failed API calls in a row, across the attempts of a run."""

    def __init__(self) -> None:
        self.consecutive = 0
        self.last = ""

    def add(self, decision: AgentDecision) -> None:
        if decision.request_failed:
            self.consecutive += 1
            self.last = decision.error or ""
        elif not decision.timed_out:  # a timeout says nothing either way
            self.consecutive = 0

    @property
    def tripped(self) -> bool:
        return self.consecutive >= MAX_REQUEST_FAILURES

    def error(self) -> RequestsFailingError:
        return RequestsFailingError(
            f"{self.consecutive} API calls in a row failed; the last error was {self.last}"
        )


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
        self.replies = 0
        self.request_failures = 0
        self.cost: float | None = None

    def add(self, decision: AgentDecision, latency: float) -> None:
        self.latencies.append(latency)
        if decision.request_failed:
            self.request_failures += 1
        elif not decision.timed_out:
            self.replies += 1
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
        decision = AgentDecision(
            [WAIT], error=f"timeout: {exc}", timed_out=True, trace=exception_trace(exc)
        )
    except Exception as exc:  # an agent crash costs the step, not the run
        log.exception("agent error")
        decision = AgentDecision(
            [WAIT],
            error=f"{type(exc).__name__}: {exc}",
            trace=exception_trace(exc),
            request_failed=isinstance(exc, getattr(agent, "request_errors", ())),
        )
    return decision, time.monotonic() - t0


def _motion_count(agent: Agent) -> int:
    """How many frames before the current one the agent wants."""
    return max(0, int(getattr(agent, "frames_in_context", 1)) - 1)


def _describe(actions: list[Action], report: ActReport, decision: AgentDecision) -> str:
    """The actions that were performed, for the agent's history."""
    if decision.timed_out:
        return "waited [you took too long to answer]"
    if decision.error:
        reason = f"your reply could not be used: {decision.rejected}"
        return f"waited [{reason if decision.rejected else 'no usable reply'}]"
    text = ", ".join(a.describe() for a in actions[: report.performed]) or "nothing"
    if report.interrupted:
        dropped = len(actions) - report.performed
        text += f" [cut short: {report.interrupted}; {dropped} action(s) dropped]"
    if decision.rejected:
        text += f" [the actions after these could not be used: {decision.rejected}]"
    return text


class _Episode:
    """Plays and records the steps of one attempt or campaign."""

    def __init__(
        self,
        backend: GameBackend | CampaignBackend,
        agent: Agent,
        scenario_id: str,
        attempt: int,
        recorder: RunRecorder | None,
        simulate_latency: bool,
        *,
        campaign: bool,
        assist: bool,
        failures: RequestFailures,
    ):
        self.failures = failures
        self.assist = assist
        self.coach = Coach(campaign)
        self.history: deque[str] = deque(maxlen=HISTORY_LEN if assist else UNASSISTED_HISTORY_LEN)
        self.backend = backend
        self.agent = agent
        self.scenario_id = scenario_id
        self.attempt = attempt
        self.recorder = recorder
        self.simulate_latency = simulate_latency
        self.usage = _Usage()
        self.metrics = Metrics()
        self.start = backend.now()
        backend.drain_events()  # anything from before the clock started

    def elapsed(self) -> float:
        return self.backend.now() - self.start

    def observe(self, motion: int) -> tuple[bytes | None, list[Frame], float]:
        """The screen, up to `motion` earlier frames, and the time taken to capture them."""
        t0 = time.monotonic()
        frame = self.backend.observe()
        motion_frames = self.backend.motion_frames(motion)
        seconds = time.monotonic() - t0
        self.metrics.observe_s += seconds
        return frame, motion_frames, seconds

    def coaching(self, frame: bytes | None) -> dict[str, Any]:
        """The parts of the next observation that show the agent whether it is stuck."""
        change = self.coach.look(frame)
        if self.assist and self.coach.blocked and self.history:
            self.history[-1] += " (the view barely changed)"
        return {
            "history": list(self.history),
            "assist": self.assist,
            "feedback": self.coach.hints() if self.assist else [],
            "view_change": None if change is None else round(change, 3),
        }

    def _log_events(self, step: int, phase: str, events: list[GameEvent]) -> None:
        self.metrics.game_events(events)
        if self.recorder:
            self.recorder.record_game_events(
                self.scenario_id, self.attempt, step, phase, events, self.start
            )

    def play_step(self, obs: Observation, observe_s: float) -> tuple[str, GameState]:
        """Ask the agent, perform its actions and record both.

        Returns what was done, in words for the agent's history, and the new state.
        """
        rec, sid, n = self.recorder, self.scenario_id, self.attempt
        frame_file = rec.save_frame(sid, n, obs.step, obs.frame_jpeg) if rec else None

        decision, latency = _decide(self.agent, obs)
        self.usage.add(decision, latency)
        self.failures.add(decision)
        self.metrics.decision(decision, latency)
        if self.simulate_latency:
            self.backend.elapse(latency)
        decided_at = self.elapsed()
        thinking_events = self.backend.drain_events()

        actions = decision.actions or [WAIT]
        t0 = time.monotonic()
        report: ActReport | None = None
        try:
            report = self.backend.act(actions)
        finally:
            # Logged after acting, so that writing files never delays the agent's
            # move, and even if acting failed, so that a paid answer is not lost.
            act_s = time.monotonic() - t0
            acted_at = self.elapsed()
            # If acting failed there is no report: count what was asked for.
            self.metrics.acted(actions[: report.performed] if report else actions, act_s)
            if rec:
                rec.record_trace(sid, n, obs.step, decision.trace)
            self._log_events(obs.step, "think", thinking_events)
            self._log_events(obs.step, "act", self.backend.drain_events())

        self.usage.interrupted += report.interrupted is not None
        after = self.backend.read_state()
        self.metrics.state(after)
        self.coach.acted(actions[: report.performed], after, report.interrupted)
        if rec:
            rec.record_step(
                sid,
                n,
                StepRecord(
                    step=obs.step,
                    elapsed_s=round(obs.elapsed_s, 3),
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
                    recorded_at=utc_now(),
                    decided_at_s=round(decided_at, 3),
                    acted_at_s=round(acted_at, 3),
                    observe_s=round(observe_s, 4),
                    act_s=round(act_s, 3),
                    state_before=asdict(obs.state),
                    state_after=asdict(after),
                    frame=frame_file,
                    frame_bytes=len(obs.frame_jpeg or b""),
                    rejected=decision.rejected,
                    feedback=obs.feedback,
                    view_change=obs.view_change,
                ),
            )
        return _describe(actions, report, decision), after

    def save_final_frame(self) -> None:
        if not self.recorder:
            return
        try:
            self.recorder.save_final_frame(self.scenario_id, self.attempt, self.backend.observe())
        except Exception as exc:  # a missing picture must not cost the result
            log.warning("could not save the final frame: %s", exc)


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
    assist: bool = True,
    failures: RequestFailures | None = None,
) -> AttemptResult:
    backend.load_checkpoint(scenario, attempt)
    agent.reset(scenario)
    episode = _Episode(
        backend,
        agent,
        scenario.id,
        attempt,
        recorder,
        simulate_latency,
        campaign=False,
        assist=assist,
        failures=failures or RequestFailures(),
    )
    start_boss = backend.read_state()
    boss_max = start_boss.boss_hp_max or 1.0

    usage, metrics = episode.usage, episode.metrics
    motion = _motion_count(agent)
    lowest_boss_hp = start_boss.boss_hp
    outcome, error = "max_steps", None
    step = 0

    try:
        for step in range(1, max_steps + 1):
            state = backend.read_state()
            metrics.state(state)
            elapsed = episode.elapsed()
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

            frame, motion_frames, observe_s = episode.observe(motion)
            obs = Observation(
                step=step,
                elapsed_s=elapsed,
                time_limit_s=scenario.time_limit_s,
                state=state,
                frame_jpeg=frame,
                show_hud=show_hud,
                motion_frames=motion_frames,
                **episode.coaching(frame),
            )
            done, after = episode.play_step(obs, observe_s)
            if episode.failures.tripped:
                raise episode.failures.error()
            episode.history.append(
                f"t={elapsed:5.1f}s {done}"
                f" -> player HP {after.player_hp_fraction:.0%},"
                f" boss HP {after.boss_hp_fraction:.0%}"
            )
    except Exception as exc:
        log.exception("attempt failed")
        outcome, error = "error", f"{type(exc).__name__}: {exc}"

    duration = episode.elapsed()
    if outcome != "error" and usage.request_failures and not usage.replies:
        # The model never played, so this says nothing about it.
        outcome, error = "error", f"every API call failed: {episode.failures.last}"
    if outcome != "error":
        episode.save_final_frame()
    result = AttemptResult(
        scenario_id=scenario.id,
        attempt=attempt,
        outcome=outcome,
        boss_damage_fraction=round(max(0.0, min(1.0, 1 - lowest_boss_hp / boss_max)), 4),
        duration_s=round(duration, 2),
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
        metrics=metrics.to_dict(),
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
    """Play every attempt, or raise RequestsFailingError once the API stops answering.

    The attempts played until then have already been recorded.
    """
    results = []
    failures = RequestFailures()
    for scenario in scenarios:
        for i in range(1, attempts + 1):
            log.info("%s attempt %d/%d", scenario.name, i, attempts)
            r = run_attempt(
                backend, agent, scenario, i, recorder=recorder, failures=failures, **kwargs
            )
            log.info(
                "  -> %s, boss damage %.0f%%, %.0fs",
                r.outcome,
                r.boss_damage_fraction * 100,
                r.duration_s,
            )
            results.append(r)
            if failures.tripped:
                raise failures.error()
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
    assist: bool = True,
    failures: RequestFailures | None = None,
) -> CampaignResult:
    """Play from New Game until the time budget, step limit or cost cap runs out.

    Deaths do not end the run. Boss kills and deaths are logged as events,
    as are the milestones,
    each with the frame on screen when it was detected.
    """
    require_known_cost(agent, max_cost_usd)
    backend.start_new_game()
    agent.reset(campaign_scenario(budget_s))
    episode = _Episode(
        backend,
        agent,
        "campaign",
        1,
        recorder,
        simulate_latency,
        campaign=True,
        assist=assist,
        failures=failures or RequestFailures(),
    )
    usage, metrics = episode.usage, episode.metrics
    motion = _motion_count(agent)
    kills = deaths = 0
    boss_times: list[float] = []
    milestones: dict[str, float] = {}
    progress = Progress()
    outcome, error = "max_steps", None
    step = 0

    try:
        for step in range(1, max_steps + 1):
            state = backend.read_state()
            metrics.state(state)
            elapsed = episode.elapsed()
            progress.state(state, elapsed)
            frame, motion_frames, observe_s = episode.observe(motion)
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
            # A kill shows that a boss was reached, even if its health bar was not seen.
            reached = {
                "bonfire_lit": state.bonfire_lit,
                "boss_reached": state.boss_reached or kills > 0,
            }
            for kind, done_now in reached.items():
                if done_now and kind not in milestones:
                    log.info("  %s at %.0fs (step %d)", kind, elapsed, step)
                    milestones[kind] = round(elapsed, 2)
                    if recorder:
                        event = CampaignEvent(kind, step, milestones[kind], 1)
                        recorder.record_event(event, frame)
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
                show_hud=show_hud,
                motion_frames=motion_frames,
                **episode.coaching(frame),
            )
            exploring = not state.boss_visible  # in a fight the camera follows the boss
            if exploring and episode.coach.travelled and obs.view_change is not None:
                progress.moved(episode.coach.blocked)
            done, after = episode.play_step(obs, observe_s)
            if episode.failures.tripped:
                raise episode.failures.error()
            episode.history.append(
                f"t={elapsed:6.1f}s {done}"
                f" -> player HP {after.player_hp_fraction:.0%}"
                + (f", boss HP {after.boss_hp_fraction:.0%}" if after.boss_visible else "")
            )
    except Exception as exc:
        log.exception("campaign failed")
        outcome, error = "error", f"{type(exc).__name__}: {exc}"

    duration = episode.elapsed()
    if outcome != "error":
        episode.save_final_frame()
    return CampaignResult(
        outcome=outcome,
        bosses_defeated=kills,
        deaths=deaths,
        duration_s=round(duration, 2),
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
        metrics=metrics.to_dict(),
        milestones=milestones,
        progress=progress.to_dict(duration),
    )
