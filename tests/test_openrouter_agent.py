import io
import json
import urllib.error

import pytest

from dsbench.agents import make_agent
from dsbench.agents.base import DecisionTimeout
from dsbench.agents.openrouter import (
    ACT_TOOL,
    OpenRouterAgent,
    OpenRouterClient,
    OpenRouterError,
)
from dsbench.backends.mock import MockBackend
from dsbench.cli import main
from dsbench.runner import run_attempt
from dsbench.types import ActionType, Frame, GameState, Observation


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
    o = obs()
    o.motion_frames = [Frame(b"older", 0.4), Frame(b"newer", 0.2)]
    decision = agent.act(o)
    req = client.calls[-1]
    assert req["model"] == "vendor/model"
    assert req["tools"] == [ACT_TOOL]
    assert req["tool_choice"] == "required"
    assert req["usage"] == {"include": True}
    assert req["reasoning"] == {"effort": "high"}
    assert req["messages"][0]["role"] == "system"
    content = req["messages"][1]["content"]
    assert sum(1 for c in content if c["type"] == "image_url") == 2  # frames_in_context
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
    checked = []
    monkeypatch.setattr(OpenRouterClient, "check", lambda self, model: checked.append(model))
    agent = make_agent("openrouter", model="vendor/model", effort="low")
    assert agent.describe()["model"] == "vendor/model"
    assert checked == ["vendor/model"]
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

    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        seen["body"] = json.loads(req.data)
        seen["timeout"] = timeout
        return io.BytesIO(b'{"choices": [{"message": {}}]}')

    monkeypatch.setattr("dsbench.agents.openrouter.urllib.request.urlopen", fake_urlopen)
    body = OpenRouterClient(api_key="secret", timeout_s=7).create({"model": "m"})
    assert seen["timeout"] == 7
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["auth"] == "Bearer secret"
    assert seen["body"] == {"model": "m"}
    assert body["choices"]


MODELS = {
    "data": [
        {
            "id": "vendor/model",
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools", "tool_choice"],
        },
        {
            "id": "vendor/text-only",
            "architecture": {"input_modalities": ["text"]},
            "supported_parameters": ["tools"],
        },
        {
            "id": "vendor/no-tools",
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["max_tokens"],
        },
    ]
}


def fake_send(key_ok=True):
    def send(self, path, request=None):
        if path == "/key":
            if not key_ok:
                raise OpenRouterError("HTTP 401: no auth")
            return {"data": {}}
        assert path == "/models"
        return MODELS

    return send


def test_check_accepts_capable_model(monkeypatch):
    monkeypatch.setattr(OpenRouterClient, "_send", fake_send())
    OpenRouterClient(api_key="k").check("vendor/model")


@pytest.mark.parametrize(
    ("model", "message"),
    [
        ("vendor/modle", "did you mean vendor/model"),
        ("nobody/zzz", "not an OpenRouter model id"),
        ("vendor/text-only", "does not take images"),
        ("vendor/no-tools", "does not support tool calls"),
    ],
)
def test_check_rejects_bad_models(monkeypatch, model, message):
    monkeypatch.setattr(OpenRouterClient, "_send", fake_send())
    with pytest.raises(OpenRouterError, match=message):
        OpenRouterClient(api_key="k").check(model)


def test_check_rejects_bad_key(monkeypatch):
    monkeypatch.setattr(OpenRouterClient, "_send", fake_send(key_ok=False))
    with pytest.raises(OpenRouterError, match="rejected OPENROUTER_API_KEY"):
        OpenRouterClient(api_key="k").check("vendor/model")


def test_check_passes_other_errors_on(monkeypatch):
    def send(self, path, request=None):
        raise OpenRouterError("request failed: offline")

    monkeypatch.setattr(OpenRouterClient, "_send", send)
    with pytest.raises(OpenRouterError, match="offline"):
        OpenRouterClient(api_key="k").check("vendor/model")


def test_cli_fails_before_the_run(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(OpenRouterClient, "_send", fake_send())
    with pytest.raises(OpenRouterError, match="did you mean"):
        main(["run", "--agent", "openrouter", "--model", "vendor/modle", "--out", str(tmp_path)])
    assert not any(tmp_path.iterdir())  # no results folder for a run that never started


@pytest.mark.parametrize("exc", [TimeoutError(), urllib.error.URLError(TimeoutError())])
def test_client_timeout(monkeypatch, exc):
    def fake_urlopen(req, timeout):
        raise exc

    monkeypatch.setattr("dsbench.agents.openrouter.urllib.request.urlopen", fake_urlopen)
    with pytest.raises(DecisionTimeout):
        OpenRouterClient(api_key="k").create({})


def test_padded_reply_does_not_outlast_the_deadline(monkeypatch):
    clock = iter(range(100))
    monkeypatch.setattr("dsbench.agents.openrouter.time.monotonic", lambda: next(clock))

    class Padded(io.BytesIO):
        def read1(self, *args):
            return b" "

    monkeypatch.setattr(
        "dsbench.agents.openrouter.urllib.request.urlopen", lambda req, timeout: Padded()
    )
    with pytest.raises(DecisionTimeout):
        OpenRouterClient(api_key="k", timeout_s=5).create({})
