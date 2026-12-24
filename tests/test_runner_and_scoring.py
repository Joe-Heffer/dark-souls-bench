import json

import pytest

from dsbench.agents import make_agent
from dsbench.backends.mock import MockBackend
from dsbench.report import build_report
from dsbench.results import RunRecorder, load_run
from dsbench.runner import run_attempt, run_gauntlet
from dsbench.scoring import (
    attempt_score,
    bootstrap_interval,
    pass_rate_interval,
    score_gauntlet,
    wilson_interval,
)
from dsbench.types import Action, AgentDecision, AttemptResult


def _attempt(sid, outcome, dmg, n=1):
    return AttemptResult(sid, n, outcome, dmg, 10.0, 5, 0.1, 0.2)


def test_scoring_pass_at_k_and_partial_credit():
    results = [
        _attempt("a", "died", 0.5, 1),
        _attempt("a", "won", 1.0, 2),
        _attempt("b", "died", 0.3, 1),
        _attempt("b", "timeout", 0.6, 2),
    ]
    assert attempt_score(results[0]) == pytest.approx(0.25)
    assert attempt_score(results[1]) == 1.0
    s = score_gauntlet(results, order=["a", "b", "c"])
    assert s.bosses_beaten == 1
    assert s.bosses_total == 3
    # Boss a: mean(0.25, 1.0) = 0.625 -> 62.5
    # Boss b: mean(0.15, 0.30) = 0.225 -> 22.5
    # Boss c: 0.0
    assert s.bosses[0].score == 62.5
    assert s.bosses[1].score == 22.5
    assert s.bosses[2].score == 0.0
    assert s.score == round((62.5 + 22.5 + 0.0) / 3, 2)
    assert s.pass_at_1 == round((0.5 + 0 + 0) / 3, 4)
    assert s.score == pytest.approx(100 * (s.pass_at_1 + s.mean_damage) / 2, abs=0.02)
    assert s.score_ci is None  # boss c has 0 attempts
    assert s.deaths == 2

    s_ab = score_gauntlet(results, order=["a", "b"])
    assert s_ab.score_ci is not None
    assert s_ab.score_ci[0] <= s_ab.score <= s_ab.score_ci[1]


def test_scripted_beats_random_on_mock(scenarios):
    picks = [s for s in scenarios if s.id in {"asylum_demon", "taurus_demon", "bell_gargoyles"}]
    scores = {}
    for name in ("random", "scripted"):
        res = run_gauntlet(MockBackend(render_frames=False), make_agent(name), picks, 2)
        scores[name] = score_gauntlet(res)
    assert scores["scripted"].bosses_beaten > scores["random"].bosses_beaten
    assert scores["scripted"].score > scores["random"].score


def test_timeout_and_agent_errors(easy):
    class Broken:
        name = "broken"

        def describe(self):
            return {"agent": "broken"}

        def reset(self, scenario):
            pass

        def act(self, obs):
            raise RuntimeError("boom")

    easy.time_limit_s = 3
    easy.mock.boss_damage = 0
    r = run_attempt(MockBackend(render_frames=False), Broken(), easy, 1)
    assert r.outcome == "timeout"
    assert r.invalid_steps > 0


def test_recorder_and_report(tmp_path, easy):
    rec = RunRecorder(
        tmp_path,
        "run1",
        {"agent": {"agent": "scripted"}, "backend": "mock", "scenarios": ["easy"]},
        save_frames=True,
    )
    results = run_gauntlet(MockBackend(), make_agent("scripted"), [easy], 2, recorder=rec)
    rec.finish(results)
    meta, attempts = load_run(tmp_path / "run1")
    assert len(attempts) == 2
    assert meta["backend"] == "mock"
    assert (tmp_path / "run1" / "steps" / "easy_1.jsonl").exists()
    assert any((tmp_path / "run1" / "frames").rglob("*.jpg"))
    summary = json.loads((tmp_path / "run1" / "summary.json").read_text())
    assert summary["bosses_total"] == 1
    report = build_report(tmp_path)
    assert "| 1 | scripted | mock |" in report


def _record(root, run_id, backend, results, *, finish=True):
    meta = {
        "agent": {"agent": run_id},
        "backend": backend,
        "scenarios": ["a", "b"],
        "attempts_per_boss": 1,
    }
    rec = RunRecorder(root, run_id, meta)
    for r in results:
        rec.record_attempt(r)
    if finish:
        rec.finish(results)
    return rec


def test_report_does_not_rank_unfinished_runs(tmp_path):
    _record(tmp_path, "whole", "dsr", [_attempt("a", "won", 1.0), _attempt("b", "died", 0.5)])
    _record(tmp_path, "partial", "dsr", [_attempt("a", "won", 1.0)], finish=False)
    _record(tmp_path, "stopped", "dsr", [], finish=False).close("interrupted")
    ranked, unfinished = build_report(tmp_path).split("## Unfinished runs")
    assert "whole" in ranked
    assert "partial" not in ranked
    assert "| partial | dsr | gauntlet | running | 1/2 | 1 | `partial` |" in unfinished
    assert "| stopped | dsr | gauntlet | interrupted | 0/2 | 0 | `stopped` |" in unfinished


def test_report_ranks_the_simulator_separately(tmp_path):
    _record(tmp_path, "sim", "mock", [_attempt("a", "won", 1.0), _attempt("b", "won", 1.0)])
    _record(tmp_path, "game", "dsr", [_attempt("a", "died", 0.2), _attempt("b", "died", 0.1)])
    real, simulated = build_report(tmp_path).split("## Boss gauntlet · simulator")
    assert "| 1 | game | dsr |" in real
    assert "| 1 | sim | mock |" in simulated
    assert "game" not in simulated


def test_report_still_ranks_runs_from_before_status_was_recorded(tmp_path):
    rec = _record(tmp_path, "old", "dsr", [_attempt("a", "won", 1.0)])
    path = rec.dir / "run.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    del meta["status"]
    path.write_text(json.dumps(meta), encoding="utf-8")
    assert "| 1 | old | dsr |" in build_report(tmp_path)
    (rec.dir / "summary.json").unlink()
    assert "| old | dsr | gauntlet | unfinished |" in build_report(tmp_path)


def test_harness_errors_are_reported_but_not_scored():
    s = score_gauntlet([_attempt("a", "won", 1.0, 1), _attempt("a", "error", 0.0, 2)])
    assert s.pass_at_1 == 1.0
    assert s.mean_damage == 1.0
    assert (s.attempts, s.errors) == (1, 1)

    only_errors = score_gauntlet([_attempt("a", "error", 0.4)])
    assert only_errors.bosses_beaten == 0
    assert only_errors.score == 0
    assert only_errors.pass_at_1_ci is None


def test_wilson_interval():
    assert wilson_interval(1 / 3, 3) == pytest.approx((0.061, 0.792), abs=0.001)
    low, high = wilson_interval(0.0, 3)
    assert low == 0.0
    assert high == pytest.approx(0.562, abs=0.001)
    assert wilson_interval(0.0, 0) is None


def test_pass_rate_interval_pools_equal_attempts():
    assert pass_rate_interval([(1, 3), (2, 3)]) == wilson_interval(0.5, 6)
    assert pass_rate_interval([(1, 3), (0, 0)]) is None


def test_bootstrap_interval():
    groups = [[0.1, 0.5, 0.9], [0.2, 0.2, 0.8]]
    low, high = bootstrap_interval(groups)
    assert low < 0.45 < high
    assert bootstrap_interval(groups) == (low, high)
    assert bootstrap_interval([[0.5]]) is None


def test_history_and_steps_record_interruptions(tmp_path, easy):
    class Greedy:
        name = "greedy"
        frames_in_context = 3

        def __init__(self):
            self.seen = []

        def describe(self):
            return {"agent": "greedy"}

        def reset(self, scenario):
            pass

        def act(self, obs):
            self.seen.append(obs)
            return AgentDecision([Action.make("move", "forward", 1500)] * 4)

    easy.mock.boss_damage = 100  # a quarter of the player's health
    agent = Greedy()
    rec = RunRecorder(tmp_path, "run1", {"scenarios": ["easy"]})
    r = run_attempt(MockBackend(), agent, easy, 1, recorder=rec)
    assert r.interrupted_steps > 0
    assert "cut short: hit" in agent.seen[-1].history[-1]
    assert agent.seen[0].motion_frames == []
    assert [f.age_s for f in agent.seen[1].motion_frames] == pytest.approx([0.3, 0.15])
    steps = (tmp_path / "run1" / "steps" / "easy_1.jsonl").read_text().splitlines()
    assert any(json.loads(s)["interrupted"] == "hit" for s in steps)
