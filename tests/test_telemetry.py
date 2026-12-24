import json
from types import SimpleNamespace

import pytest

from dsbench import cli
from dsbench.agents import make_agent
from dsbench.agents.claude import ClaudeAgent
from dsbench.agents.openrouter import OpenRouterAgent
from dsbench.backends.dsr.gamepad import GamepadController
from dsbench.backends.mock import MockBackend
from dsbench.backends.mock_campaign import MockCampaignBackend
from dsbench.results import RunRecorder, load_campaign, load_events, load_run
from dsbench.runner import run_attempt, run_campaign
from dsbench.telemetry import Metrics, jsonable
from dsbench.types import Action, AgentDecision, AttemptResult, GameState

WAIT_INPUT = {
    "thought": "look",
    "actions": [{"type": "wait", "direction": "none", "duration_ms": 200}],
}


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def recorder(tmp_path, **kwargs):
    return RunRecorder(tmp_path, "run1", {"backend": "mock"}, **kwargs)


def claude_response():
    return SimpleNamespace(
        id="msg_1",
        _request_id="req_1",
        model="claude-opus-5-5",
        stop_reason="tool_use",
        usage=SimpleNamespace(
            input_tokens=10, output_tokens=5, output_tokens_details={"thinking_tokens": 3}
        ),
        content=[
            SimpleNamespace(type="thinking", thinking="The boss winds up.", signature="x" * 99),
            SimpleNamespace(type="tool_use", name="act", input=WAIT_INPUT),
        ],
    )


def claude_agent(**kwargs):
    calls = []

    def create(**request):
        calls.append(request)
        return claude_response()

    messages = SimpleNamespace(create=create)
    client = SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))
    return ClaudeAgent(client=client, **kwargs), calls


def test_attempt_records_steps_events_and_metrics(tmp_path, easy):
    rec = recorder(tmp_path, save_frames=True)
    result = run_attempt(MockBackend(), make_agent("scripted"), easy, 1, recorder=rec)
    run = tmp_path / "run1"

    steps = rows(run / "steps" / "easy_1.jsonl")
    assert len(steps) == result.steps - 1  # the last step only sees that the fight is over
    first = steps[0]
    assert (first["run_id"], first["scenario_id"], first["attempt"]) == ("run1", "easy", 1)
    assert first["state_before"]["estus"] == 5
    assert first["elapsed_s"] <= first["decided_at_s"] <= first["acted_at_s"]
    assert (run / first["frame"]).stat().st_size == first["frame_bytes"]
    assert steps[-1]["state_after"]["boss_defeated"] == result.won

    events = rows(run / "game_events" / "easy_1.jsonl")
    actions = [e for e in events if e["kind"] == "action"]
    assert [a["type"] for a in actions[:2]] == ["toggle_lock_on", "move"]
    hits = [e for e in events if e["kind"] == "player_attack" and e["outcome"] == "hit"]
    assert sum(h["damage"] for h in hits) >= easy.mock.boss_hp
    assert all(0 <= e["elapsed_s"] <= result.duration_s for e in events)

    m = result.metrics
    assert result.won
    assert m["damage_dealt"] == pytest.approx(1.0)
    assert m["game_events"]["action"] == len(actions)
    assert m["actions_total"] == len(actions) == sum(s["performed"] for s in steps)
    assert (run / "final_frames" / "easy_1.jpg").exists()
    assert load_run(run)[1] == [result]


def test_events_say_whether_the_agent_was_thinking(tmp_path, easy, monkeypatch):
    monkeypatch.setattr("dsbench.runner._decide", lambda agent, obs: (agent.act(obs), 10.0))
    rec = recorder(tmp_path)
    run_attempt(MockBackend(), make_agent("scripted"), easy, 1, recorder=rec)
    events = rows(tmp_path / "run1" / "game_events" / "easy_1.jsonl")
    assert {e["phase"] for e in events if e["kind"] == "boss_attack"} >= {"think"}
    assert {e["phase"] for e in events if e["kind"] == "action"} == {"act"}


def test_recording_does_not_change_the_fight(tmp_path, easy):
    def play(rec):
        r = run_attempt(
            MockBackend(), make_agent("random"), easy, 1, recorder=rec, simulate_latency=False
        )
        return r.outcome, r.boss_damage_fraction, r.duration_s, r.steps

    assert play(None) == play(recorder(tmp_path, save_frames=True))


def test_campaign_records_events_on_one_clock(tmp_path):
    rec = recorder(tmp_path)
    result = run_campaign(MockCampaignBackend(), make_agent("scripted"), budget_s=600, recorder=rec)
    rec.finish_campaign(result)
    run = tmp_path / "run1"
    events = rows(run / "game_events" / "campaign_1.jsonl")
    kinds = {e["kind"] for e in events}
    assert {"action", "fight_started", "boss_attack", "died"} <= kinds
    starts = [e["elapsed_s"] for e in events if e["kind"] == "action"]
    assert starts == sorted(starts)
    assert starts[-1] <= result.duration_s
    assert result.metrics["game_events"]["died"] == result.deaths
    assert result.metrics["damage_taken"] >= result.deaths
    assert load_campaign(run) == result
    expected = result.deaths + result.bosses_defeated + len(result.milestones)
    assert len(load_events(run)) == expected


def test_claude_traces(tmp_path, easy):
    agent, calls = claude_agent(thinking_summaries=True)
    run_attempt(MockBackend(), agent, easy, 1, recorder=recorder(tmp_path), max_steps=3)
    run = tmp_path / "run1"
    traces = rows(run / "traces" / "easy_1.jsonl")
    assert len(traces) == 3
    t = traces[0]
    assert (t["response_id"], t["request_id"]) == ("msg_1", "req_1")
    assert t["content"][0] == {"type": "thinking", "thinking": "The boss winds up."}
    assert t["content"][1]["input"] == WAIT_INPUT
    assert t["usage"]["output_tokens_details"] == {"thinking_tokens": 3}
    assert "Boss: Easy Boss" in t["prompt"]
    assert "system" not in t
    # The fixed prompt is stored once, whatever the number of steps.
    (prompt,) = (run / "prompts").iterdir()
    assert prompt.stem == t["prompt_id"]
    assert json.loads(prompt.read_text(encoding="utf-8"))["system"] == calls[0]["system"]
    assert calls[0]["thinking"] == {"type": "adaptive", "display": "summarized"}


def test_openrouter_trace(easy):
    message = {
        "reasoning": "hmm",
        "reasoning_details": [{"data": "blob"}],
        "tool_calls": [{"function": {"name": "act", "arguments": json.dumps(WAIT_INPUT)}}],
    }
    response = {
        "id": "gen-1",
        "provider": "SomeHost",
        "model": "a/b",
        "usage": {"prompt_tokens": 5, "cost": 0.1},
        "choices": [{"finish_reason": "tool_calls", "message": message}],
    }
    agent = OpenRouterAgent("a/b", client=SimpleNamespace(create=lambda request: response))
    agent.reset(easy)
    backend = MockBackend()
    backend.load_checkpoint(easy, 1)
    obs = SimpleNamespace(
        step=1,
        elapsed_s=0.0,
        time_limit_s=9.0,
        state=backend.read_state(),
        frame_jpeg=b"jpeg",
        motion_frames=[],
        history=[],
        show_hud=True,
        assist=True,
        feedback=[],
    )
    trace = agent.act(obs).trace
    assert (trace["response_id"], trace["provider"]) == ("gen-1", "SomeHost")
    assert trace["content"]["reasoning"] == "hmm"
    assert "reasoning_details" not in trace["content"]
    assert trace["frames_sent"] == 1


def test_agent_exceptions_and_failed_actions_keep_a_trace(tmp_path, easy, monkeypatch):
    agent, _ = claude_agent()

    class Overloaded(Exception):
        status_code = 529

    def fail(obs):
        raise Overloaded("busy")

    monkeypatch.setattr(agent, "act", fail)
    rec = recorder(tmp_path)
    r = run_attempt(MockBackend(), agent, easy, 1, recorder=rec, max_steps=1)
    (t,) = rows(tmp_path / "run1" / "traces" / "easy_1.jsonl")
    assert (t["exception"], t["message"], t["status_code"]) == ("Overloaded", "busy", 529)
    assert r.metrics["errors"] == {"Overloaded": 1}

    class Unplugged(MockBackend):
        def act(self, actions):
            raise RuntimeError("no pad")

    agent, _ = claude_agent()
    r = run_attempt(Unplugged(), agent, easy, 2, recorder=rec)
    assert r.outcome == "error"
    (t,) = rows(tmp_path / "run1" / "traces" / "easy_2.jsonl")
    assert t["response_id"] == "msg_1"


def state(hp, boss=1.0, **kwargs):
    return GameState(hp, 1.0, boss, 1.0, **kwargs)


def test_metrics_add_up_health_changes():
    m = Metrics()
    for s in (
        state(1.0, estus=5),
        state(0.995, estus=5),  # jitter
        state(0.6, estus=5),
        state(0.9, 0.7, estus=4),
        state(0.9, 0.0, estus=4, boss_visible=False),  # bar hidden, not emptied
        state(0.9, 0.5, estus=4),
        state(1.0, 1.0, estus=5, deaths=1),  # died between readings
        state(0.0, 1.0, estus=5, deaths=1),
    ):
        m.state(s)
    d = m.to_dict()
    assert d["damage_taken"] == pytest.approx(0.4 + 0.9 + 1.0)
    assert d["damage_taken_steps"] == 3
    assert d["healing"] == pytest.approx(0.3)
    assert d["damage_dealt"] == pytest.approx(0.5)
    assert d["estus_used"] == 1
    assert d["lowest_player_hp"] == 0.0


def test_metrics_group_errors_and_tokens():
    m = Metrics()
    for error in ("refusal (cyber)", "invalid actions: a", "invalid actions: b"):
        m.decision(AgentDecision([], error=error, usage={"output_tokens": 2}), 0.5)
    m.decision(AgentDecision([], usage={"output_tokens": 1, "served_by": "other"}), 0.5)
    d = m.to_dict()
    assert d["errors"] == {"refusal": 1, "invalid actions": 2}
    assert d["tokens"] == {"output_tokens": 7}
    assert d["fallback_models"] == {"other": 1}
    assert d["think_s"] == 2.0


def test_jsonable_handles_sdk_models():
    anthropic_types = pytest.importorskip("anthropic.types")
    block = anthropic_types.ThinkingBlock(type="thinking", thinking="hm", signature="sig")
    assert jsonable([block]) == [{"type": "thinking", "thinking": "hm"}]


def test_results_from_before_metrics_still_load():
    old = AttemptResult("a", 1, "won", 1.0, 1.0, 1, 0.1, 0.1).to_dict()
    del old["metrics"]
    assert AttemptResult.from_dict(old).metrics == {}


def test_gamepad_reports_each_action():
    class Pad:
        def __getattr__(self, name):
            return lambda *a, **k: None

    seen = []
    pad = GamepadController(Pad(), sleep=lambda s: None)
    actions = [Action.make("roll", "back"), Action.make("wait")]
    pad.perform_all(actions, lambda i, a, t0, t1: seen.append((i, a, t1 >= t0)))
    assert seen == [(0, actions[0], True), (1, actions[1], True)]


@pytest.mark.parametrize(
    ("error", "status"), [(KeyboardInterrupt, "interrupted"), (RuntimeError, "failed")]
)
def test_run_json_describes_the_run_and_how_it_ended(tmp_path, monkeypatch, error, status):
    args = ["run", "--agent", "scripted", "--only", "asylum_demon", "--attempts", "1"]
    assert cli.main([*args, "--out", str(tmp_path / "ok")]) == 0
    (path,) = (tmp_path / "ok").glob("*/run.json")
    meta = json.loads(path.read_text(encoding="utf-8"))
    assert meta["status"] == "finished"
    assert meta["finished_at"] >= meta["started_at"]
    assert meta["environment"]["python"]
    assert meta["scenario_definitions"][0]["id"] == "asylum_demon"
    assert meta["backend_settings"]["seed"] == 0

    def stop(*a, **k):
        raise error

    monkeypatch.setattr(cli, "run_gauntlet", stop)
    with pytest.raises(error):
        cli.main([*args, "--out", str(tmp_path / "bad")])
    (path,) = (tmp_path / "bad").glob("*/run.json")
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == status
