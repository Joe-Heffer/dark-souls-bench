"""Tests for campaign (New Game) mode on the simulator."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dsbench.agents import make_agent
from dsbench.agents.claude import CAMPAIGN_ACT_TOOL, NOTES_LIMIT, ClaudeAgent
from dsbench.backends import make_campaign_backend
from dsbench.backends.mock_campaign import AREA_LENGTH, MockCampaignBackend
from dsbench.cli import main, parse_duration
from dsbench.progress import Progress
from dsbench.report import build_report, fmt_progress
from dsbench.results import RunRecorder, load_campaign, load_events
from dsbench.runner import run_campaign
from dsbench.scenarios import campaign_scenario
from dsbench.types import Action, ActionError, ActionType, CampaignResult, GameState, Observation


def _run(agent_name: str, budget: float = 900, seed: int = 0, **kw):
    backend = MockCampaignBackend(seed=seed, render_frames=False)
    return run_campaign(backend, make_agent(agent_name, seed=seed), budget_s=budget, **kw)


def test_scripted_makes_progress_and_beats_random():
    scripted = _run("scripted")
    random_ = _run("random")
    assert scripted.bosses_defeated >= 1
    assert scripted.bosses_defeated > random_.bosses_defeated
    assert scripted.outcome == "budget"
    assert len(scripted.boss_times_s) == scripted.bosses_defeated
    assert scripted.boss_times_s == sorted(scripted.boss_times_s)


def test_deaths_do_not_end_the_run():
    backend = MockCampaignBackend(render_frames=False)
    backend.hp = 1
    backend.rng.random = lambda: 0.0  # every tick brings an enemy hit
    backend.act([Action.make("wait", duration_ms=500)])
    assert backend.deaths == 1
    assert backend.hp > 1
    assert backend.progress == 0
    assert backend.read_state().deaths == 1


def test_fog_gate_needs_interact_at_the_end_of_the_area():
    backend = MockCampaignBackend(render_frames=False)
    backend.rng.random = lambda: 1.0  # no enemy hits
    backend.act([Action.make("interact")])
    assert not backend.in_fight
    backend.progress = AREA_LENGTH
    backend.act([Action.make("interact")])
    assert backend.in_fight
    state = backend.read_state()
    assert state.boss_visible
    assert not state.boss_defeated  # a campaign never reports a single fight's end


def test_boss_kill_moves_on_to_the_next_area():
    backend = MockCampaignBackend(render_frames=False)
    backend.progress = AREA_LENGTH
    backend.act([Action.make("interact")])
    backend.fight.boss.hp = 1
    backend.fight.dist = 1.0
    backend.fight.locked_on = True
    backend.act([Action.make("light_attack")])
    assert backend.kills == 1
    assert backend.area == 1
    assert not backend.in_fight


def test_finished_campaign_only_passes_time():
    backend = MockCampaignBackend(render_frames=True)
    backend.area = len(backend.areas)
    t = backend.now()
    backend.act([Action.make("wait", duration_ms=1000)])
    backend.elapse(1.0)
    assert backend.now() == pytest.approx(t + 2.0)
    assert backend.observe()  # renders the "every boss defeated" screen


def test_mock_frames_render_in_both_phases():
    backend = MockCampaignBackend()
    assert backend.observe()[:2] == b"\xff\xd8"
    backend.progress = AREA_LENGTH
    backend.act([Action.make("interact")])
    assert backend.observe()[:2] == b"\xff\xd8"


def test_estus_heals_while_exploring():
    backend = MockCampaignBackend(render_frames=False)
    backend.rng.random = lambda: 1.0
    backend.hp = 100
    backend.act([Action.make("use_item")])
    assert backend.hp > 100
    assert backend.estus == 4


def test_cost_cap_stops_the_run():
    class Paid:
        name = "paid"

        def describe(self):
            return {"agent": "paid"}

        def reset(self, scenario):
            pass

        def act(self, observation):
            from dsbench.types import AgentDecision

            return AgentDecision([Action.make("wait", duration_ms=500)], cost_usd=0.4)

    backend = MockCampaignBackend(render_frames=False)
    result = run_campaign(backend, Paid(), budget_s=10_000, max_cost_usd=1.0)
    assert result.outcome == "max_cost"
    assert result.cost_usd == pytest.approx(1.2)


def test_cost_cap_needs_a_known_price():
    agent = ClaudeAgent(model="claude-unknown", client=object())
    backend = MockCampaignBackend(render_frames=False)
    with pytest.raises(ValueError, match="claude-unknown"):
        run_campaign(backend, agent, budget_s=10, max_cost_usd=1.0)


def test_cli_refuses_an_unpriced_cap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    args = ["campaign", "--agent", "claude", "--model", "claude-unknown", "--max-cost", "1"]
    with pytest.raises(SystemExit, match="no price is known"):
        main([*args, "--out", str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()


def test_death_drops_the_remaining_actions():
    backend = MockCampaignBackend(render_frames=False)
    backend.hp = 10
    backend.rng.random = lambda: 0.0  # every tick is a hit
    report = backend.act([Action.make("wait", duration_ms=500)] * 3)
    assert (report.performed, report.interrupted) == (1, "died")


def test_agent_errors_cost_a_step_not_the_run():
    class Broken:
        name = "broken"

        def describe(self):
            return {}

        def reset(self, scenario):
            pass

        def act(self, observation):
            raise RuntimeError("boom")

    result = run_campaign(MockCampaignBackend(render_frames=False), Broken(), budget_s=5)
    assert result.outcome == "budget"
    assert result.invalid_steps == result.steps - 1


def test_backend_failure_is_reported():
    class Failing(MockCampaignBackend):
        def act(self, actions):
            raise OSError("pad unplugged")

    result = run_campaign(Failing(render_frames=False), make_agent("scripted"), budget_s=60)
    assert result.outcome == "error"
    assert "pad unplugged" in (result.error or "")


def test_recorder_keeps_event_frames_and_report(tmp_path: Path):
    backend = MockCampaignBackend(seed=0)
    meta = {"mode": "campaign", "agent": {"agent": "scripted"}, "backend": "mock", "budget_s": 900}
    rec = RunRecorder(tmp_path, "run1", meta)
    result = run_campaign(backend, make_agent("scripted"), budget_s=900, recorder=rec)
    rec.finish_campaign(result)
    events = load_events(rec.dir)
    kills = [e for e in events if e.kind == "boss_defeated"]
    assert len(kills) == result.bosses_defeated >= 1
    assert all((rec.dir / e.frame).exists() for e in events if e.frame)
    assert load_campaign(rec.dir) == result
    assert json.loads((rec.dir / "summary.json").read_text())["bosses_defeated"] >= 1

    report = build_report(tmp_path)
    assert "## Campaign (New Game)" in report
    assert "simulator results, not benchmark results" in report
    assert "## Boss gauntlet" not in report
    assert "### Campaign progress" in report
    assert "### Boss kills" in report


def test_unfinished_campaign_is_listed_but_not_ranked(tmp_path: Path):
    RunRecorder(tmp_path, "run1", {"mode": "campaign", "backend": "dsr"})
    report = build_report(tmp_path)
    assert "## Campaign" not in report
    assert "| ? | dsr | campaign | running | – | – | `run1` |" in report
    assert load_campaign(tmp_path / "run1") is None
    assert load_events(tmp_path / "run1") == []


def test_cli_campaign_then_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    out = tmp_path / "results"
    assert main(["campaign", "--agent", "scripted", "--budget", "5m", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "simulator, not a benchmark result" in printed
    run_dir = next(out.iterdir())
    assert json.loads((run_dir / "run.json").read_text())["budget_s"] == 300
    assert main(["report", str(out)]) == 0
    assert "Campaign (New Game)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("90", 90), ("90s", 90), ("10m", 600), ("2h", 7200), ("1h30m", 5400), ("1.5m", 90)],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "10x", "1h30", "h"])
def test_parse_duration_rejects_nonsense(text):
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        parse_duration(text)


def test_make_campaign_backend_rejects_unknown():
    assert isinstance(make_campaign_backend("mock"), MockCampaignBackend)
    with pytest.raises(ValueError, match="unknown backend"):
        make_campaign_backend("nope")


# -- actions and agents --------------------------------------------------------------


def test_campaign_actions_parse():
    assert Action.make("dpad", "back").direction.value == "back"
    assert Action.make("sprint", "forward", 900).describe() == "sprint forward 900ms"
    assert Action.make("interact", "left").direction.value == "none"
    with pytest.raises(ActionError):
        Action.make("dpad", "forward_left")
    with pytest.raises(ActionError):
        Action.make("sprint")


def test_random_agent_uses_campaign_actions_only_in_campaigns(easy):
    from dsbench.types import CAMPAIGN_ONLY

    agent = make_agent("random", seed=1)
    agent.reset(easy)
    st = GameState(1, 1, 1, 1)
    boss_types = {agent.act(Observation(i, 0, 1, st)).actions[0].type for i in range(300)}
    assert not boss_types & CAMPAIGN_ONLY
    agent.reset(campaign_scenario(60))
    camp_types = {agent.act(Observation(i, 0, 1, st)).actions[0].type for i in range(300)}
    assert camp_types & CAMPAIGN_ONLY


def _claude_response(payload):
    return SimpleNamespace(
        model="claude-haiku-5-5",
        stop_reason="tool_use",
        usage=SimpleNamespace(input_tokens=100, output_tokens=10),
        content=[SimpleNamespace(type="tool_use", name="act", input=payload)],
    )


class _Client:
    def __init__(self, payload):
        self.payload = payload
        self.calls: list[dict] = []
        create = self._create
        self.messages = SimpleNamespace(create=create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))

    def _create(self, **kw):
        self.calls.append(kw)
        return _claude_response(self.payload)


def test_claude_campaign_request_and_notes():
    long_notes = "n" * (NOTES_LIMIT + 50)
    client = _Client(
        {
            "thought": "go",
            "notes": long_notes,
            "actions": [{"type": "interact", "direction": "none", "duration_ms": 200}],
        }
    )
    agent = ClaudeAgent(model="claude-haiku-5-5", client=client)
    agent.reset(campaign_scenario(600))
    state = GameState(1, 1, 0, 1, boss_visible=False, bosses_defeated=2, deaths=3)
    d = agent.act(Observation(1, 0.0, 600, state, b"\xff\xd8x"))
    assert d.actions[0].type is ActionType.INTERACT
    assert agent.notes == long_notes[:NOTES_LIMIT]
    req = client.calls[0]
    assert req["tools"] == [CAMPAIGN_ACT_TOOL]
    assert "notes" in CAMPAIGN_ACT_TOOL["input_schema"]["required"]
    text = req["messages"][0]["content"][-1]["text"]
    assert "Bosses defeated so far: 2. Deaths so far: 3." in text
    assert "no notes yet" in text
    agent.act(Observation(2, 1.0, 600, state, b"\xff\xd8y"))
    assert (
        "Your notes:\n" + long_notes[:NOTES_LIMIT]
        in client.calls[1]["messages"][0]["content"][-1]["text"]
    )


def test_claude_rejects_campaign_actions_in_boss_fights(easy):
    client = _Client(
        {"thought": "x", "actions": [{"type": "interact", "direction": "none", "duration_ms": 1}]}
    )
    agent = ClaudeAgent(client=client)
    agent.reset(easy)
    d = agent.act(Observation(1, 0.0, 60, GameState(1, 1, 1, 1)))
    assert d.error
    assert "campaign-only" in d.error
    assert "interact" not in str(client.calls[0]["tools"][0]["input_schema"])


def test_progress_counts_encounters_damage_and_lives():
    def state(boss: float | None = None, deaths: int = 0, kills: int = 0) -> GameState:
        return GameState(
            1, 1, boss or 0.0, 1,
            boss_visible=boss is not None, deaths=deaths, bosses_defeated=kills,
        )  # fmt: skip

    p = Progress()
    p.state(state(0.1), 0)  # one stray reading counts for nothing
    p.state(state(), 1)
    assert (p.encounters, p.best_damage) == (0, 0.0)
    p.state(state(1.0), 2)
    p.state(state(0.6), 3)
    p.state(state(0.6), 4)
    p.state(state(), 5)  # a dropout, not a new encounter
    p.state(state(0.6), 6)
    p.state(state(0.6), 7)
    assert p.encounters == 1
    p.state(state(deaths=1), 100)
    p.state(state(1.0, deaths=1), 101)
    p.state(state(1.0, deaths=1), 102)
    assert p.encounters == 2
    assert p.best_damage == pytest.approx(0.4)
    p.moved(True)
    p.moved(False)
    assert p.to_dict(150) == {
        "boss_encounters": 2,
        "best_boss_damage": 0.4,
        "longest_life_s": 100,
        "deaths_per_hour": 24.0,
        "blocked_move_share": 0.5,
    }
    p.state(state(deaths=1, kills=1), 120)
    assert p.best_damage == 1.0


def test_progress_with_nothing_to_report():
    empty = Progress().to_dict(0)
    assert empty["deaths_per_hour"] is None
    assert empty["blocked_move_share"] is None
    assert set(fmt_progress({}).values()) == {"–"}


def test_campaign_run_records_progress():
    result = run_campaign(MockCampaignBackend(), make_agent("scripted"), budget_s=900)
    assert result.progress["best_boss_damage"] == 1.0
    assert result.progress["boss_encounters"] >= result.bosses_defeated
    assert result.progress["blocked_move_share"] is not None


def test_campaign_result_round_trip():
    r = CampaignResult("budget", 1, 2, 60.0, 10, [30.0], 0.1, 0.2)
    assert CampaignResult.from_dict(r.to_dict()) == r
