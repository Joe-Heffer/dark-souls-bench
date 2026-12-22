from types import SimpleNamespace

import pytest

from dsbench.agents.claude import ACT_TOOL, FALLBACK_BETA, ClaudeAgent, estimate_cost
from dsbench.backends.mock import MockBackend
from dsbench.runner import run_attempt
from dsbench.types import ActionType, GameState, Observation


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def tool_response(actions, model="claude-opus-5-5"):
    return SimpleNamespace(
        model=model,
        stop_reason="tool_use",
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=100,
            cache_read_input_tokens=500,
            cache_creation_input_tokens=0,
        ),
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(
                type="tool_use", name="act", input={"thought": "attack", "actions": actions}
            ),
        ],
    )


def obs(step=1, frame=b"\xff\xd8jpeg"):
    return Observation(
        step=step,
        elapsed_s=1.0,
        time_limit_s=300,
        state=GameState(400, 400, 100, 300),
        frame_jpeg=frame,
        history=["t=0.0s wait -> ..."],
    )


def test_request_shape(easy):
    client = FakeClient(
        [tool_response([{"type": "light_attack", "direction": "none", "duration_ms": 200}])]
    )
    agent = ClaudeAgent(client=client, frames_in_context=2)
    agent.reset(easy)
    for i in range(3):
        decision = agent.act(obs(i + 1, frame=bytes([0xFF, 0xD8, i])))
    req = client.calls[-1]
    assert req["model"] == "claude-opus-5-5"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"] == {"effort": "low"}
    assert req["tool_choice"] == {"type": "auto"}
    assert req["tools"] == [ACT_TOOL]
    assert ACT_TOOL["strict"] is True
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert req["betas"] == [FALLBACK_BETA]
    assert req["fallbacks"] == "default"
    content = req["messages"][0]["content"]
    assert sum(1 for c in content if c["type"] == "image") == 2  # rolling window
    assert "Easy Boss" in content[-1]["text"]
    assert "Player HP: 100%" in content[-1]["text"]
    assert decision.actions[0].type is ActionType.LIGHT_ATTACK
    assert decision.note == "attack"
    assert decision.cost_usd
    assert decision.cost_usd > 0


def test_no_hud_and_no_fallbacks(easy):
    client = FakeClient(
        [tool_response([{"type": "wait", "direction": "none", "duration_ms": 200}])]
    )
    agent = ClaudeAgent(client=client, use_fallbacks=False)
    agent.reset(easy)
    o = obs()
    o.show_hud = False
    agent.act(o)
    req = client.calls[0]
    assert "betas" not in req
    assert "fallbacks" not in req
    assert "Player HP" not in req["messages"][0]["content"][-1]["text"]


def test_bad_responses_become_wait(easy):
    refusal = SimpleNamespace(
        model="claude-opus-5-5",
        stop_reason="refusal",
        content=[],
        usage=None,
        stop_details=SimpleNamespace(category="cyber"),
    )
    no_tool = SimpleNamespace(
        model="claude-opus-5-5",
        stop_reason="end_turn",
        usage=None,
        content=[SimpleNamespace(type="text", text="hmm")],
    )
    bad = tool_response([{"type": "jump", "direction": "none", "duration_ms": 1}])
    agent = ClaudeAgent(client=FakeClient([refusal]))
    for resp, err in ((refusal, "refusal"), (no_tool, "no act tool call"), (bad, "invalid")):
        d = agent.parse_response(resp)
        assert d.actions[0].type is ActionType.WAIT
        assert err in d.error


def test_cost_estimate():
    assert estimate_cost("claude-opus-5-5", {"input_tokens": 1_000_000}) == 4.0
    assert estimate_cost("unknown-model", {"input_tokens": 1}) is None


def test_runs_on_mock(easy):
    client = FakeClient(
        [
            tool_response([{"type": "toggle_lock_on", "direction": "none", "duration_ms": 100}]),
            tool_response(
                [
                    {"type": "move", "direction": "forward", "duration_ms": 300},
                    {"type": "light_attack", "direction": "none", "duration_ms": 100},
                    {"type": "roll", "direction": "back", "duration_ms": 100},
                ]
            ),
        ]
    )
    r = run_attempt(MockBackend(), ClaudeAgent(client=client), easy, 1)
    assert r.outcome == "won"
    assert r.input_tokens > 0
    assert r.cost_usd > 0


def test_haiku_requests_carry_no_fallbacks(easy):
    client = FakeClient(
        [tool_response([{"type": "wait", "direction": "none", "duration_ms": 200}])]
    )
    agent = ClaudeAgent(model="claude-haiku-5-5", client=client)
    agent.reset(easy)
    agent.act(obs())
    req = client.calls[0]
    assert "fallbacks" not in req
    assert "betas" not in req
    assert agent.describe()["fallbacks"] is False


def test_missing_api_key_fails_fast(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        ClaudeAgent()
