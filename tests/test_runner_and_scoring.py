import json

from dsbench.agents import make_agent
from dsbench.backends.mock import MockBackend
from dsbench.report import build_report
from dsbench.results import RunRecorder, load_run
from dsbench.runner import run_attempt, run_gauntlet
from dsbench.scoring import score_gauntlet
from dsbench.types import AttemptResult


def _attempt(sid, outcome, dmg, n=1):
    return AttemptResult(sid, n, outcome, dmg, 10.0, 5, 0.1, 0.2)


def test_scoring_pass_at_k_and_partial_credit():
    results = [
        _attempt("a", "died", 0.5, 1),
        _attempt("a", "won", 1.0, 2),
        _attempt("b", "died", 0.3, 1),
        _attempt("b", "timeout", 0.6, 2),
    ]
    s = score_gauntlet(results, order=["a", "b", "c"])
    assert s.bosses_beaten == 1
    assert s.bosses_total == 3
    assert s.score == round(100 * (1 + 0.6 + 0) / 3, 2)
    assert s.pass_at_1 == round((0.5 + 0 + 0) / 3, 4)
    assert s.deaths == 2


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
