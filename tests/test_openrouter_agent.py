import json

import pytest

from dsbench.agents import make_agent
from dsbench.agents.openrouter import (
    ACT_TOOL,
    OpenRouterAgent,
    OpenRouterClient,
    OpenRouterError,
)
from dsbench.backends.mock import MockBackend
from dsbench.cli import main
from dsbench.runner import run_attempt
from dsbench.types import ActionType, GameState, Observation


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, request):
        self.calls.append(request)
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def tool_response(actions, **extra):
    return {
        "model": "vendor/model",
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "tool_calls": [
                        {
                            "function": {
                                "name": "act",
                                "arguments": json.dumps({"thought": "attack", "actions": actions}),
                            }
                        }
                    ]
                },
            }
        ],
        "usage": {
            "prompt_tokens": 1500,
            "completion_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 500},
            "cost": 0.0123,
        },
        **extra,
    }


def obs(step=1, frame=b"\xff\xd8jpeg"):
    return Observation(
        step=step,
        elapsed_s=1.0,
        time_limit_s=300,
        state=GameState(400, 400, 100, 300),
        frame_jpeg=frame,
        history=["t=0.0s wait -> ..."],
    )


ATTACK = [{"type": "light_attack", "direction": "none", "duration_ms": 200}]


def test_request_shape(easy):
    client = FakeClient([tool_response(ATTACK)])
    agent = OpenRouterAgent("vendor/model", effort="xhigh", frames_in_context=2, client=client)
    agent.reset(easy)
    for i in range(3):
        decision = agent.act(obs(i + 1, frame=bytes([0xFF, 0xD8, i])))
    req = client.calls[-1]
    assert req["model"] == "vendor/model"
    assert req["tools"] == [ACT_TOOL]
    assert req["tool_choice"] == "required"
    assert req["usage"] == {"include": True}
    assert req["reasoning"] == {"effort": "high"}
    assert req["messages"][0]["role"] == "system"
    content = req["messages"][1]["content"]
    assert sum(1 for c in content if c["type"] == "image_url") == 2  # rolling window
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "Easy Boss" in content[-1]["text"]
    assert decision.actions[0].type is ActionType.LIGHT_ATTACK
    assert decision.note == "attack"
    assert decision.cost_usd == 0.0123
    assert decision.usage["input_tokens"] == 1000  # excludes cached tokens
    assert decision.usage["cache_read_input_tokens"] == 500
    assert "served_by" not in decision.usage


def test_no_reasoning_by_default(easy):
    client = FakeClient([tool_response(ATTACK)])
    agent = OpenRouterAgent("vendor/model", client=client)
    agent.reset(easy)
    agent.act(obs())
    assert "reasoning" not in client.calls[0]


def test_bad_responses_become_wait(easy):
    agent = OpenRouterAgent("vendor/model", client=FakeClient([{}]))
    agent.reset(easy)
    filtered = {"choices": [{"finish_reason": "content_filter", "message": {}}]}
    truncated = {"choices": [{"finish_reason": "length", "message": {}}]}
    no_tool = {"choices": [{"finish_reason": "stop", "message": {"content": "hmm"}}]}
    bad_json = tool_response(ATTACK)
    bad_json["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = "{oops"
    bad_action = tool_response([{"type": "jump", "direction": "none", "duration_ms": 1}])
    for resp, err in (
        ({}, "no choices"),
        (filtered, "refusal"),
        (truncated, "max_tokens"),
        (no_tool, "no act tool call"),
        (bad_json, "invalid tool JSON"),
        (bad_action, "invalid actions"),
    ):
        d = agent.parse_response(resp)
        assert d.actions[0].type is ActionType.WAIT
        assert err in d.error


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
    r = run_attempt(MockBackend(), OpenRouterAgent("vendor/model", client=client), easy, 1)
    assert r.outcome == "won"
    assert r.cost_usd > 0


def test_factory_and_model_required(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    agent = make_agent("openrouter", model="vendor/model", effort="low")
    assert agent.describe()["model"] == "vendor/model"
    with pytest.raises(ValueError, match="--model"):
        make_agent("openrouter")


def test_cli_requires_model(capsys):
    with pytest.raises(SystemExit):
        main(["run", "--agent", "openrouter"])
    assert "--model" in capsys.readouterr().err


def test_client_needs_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(OpenRouterError, match="OPENROUTER_API_KEY"):
        OpenRouterClient()


def test_client_posts_json(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self, *args):
            return b'{"choices": [{"message": {}}]}'

    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["body"] = json.loads(req.data)
        return Resp()

    monkeypatch.setattr("dsbench.agents.openrouter.urllib.request.urlopen", fake_urlopen)
    body = OpenRouterClient(api_key="secret").create({"model": "m"})
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["auth"] == "Bearer secret"
    assert seen["body"] == {"model": "m"}
    assert body["choices"]
