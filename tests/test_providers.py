import io
import json

import pytest

from dsbench.agents import make_agent
from dsbench.agents.base import require_known_cost, user_text
from dsbench.agents.claude import system_prompt
from dsbench.agents.openai import OpenAIAgent
from dsbench.agents.openai_compat import PROVIDERS, APIClient, APIError, ChatCompletionsAgent
from dsbench.cli import main
from dsbench.types import ActionType, GameState, Observation

ATTACK = json.dumps(
    {
        "thought": "attack",
        "actions": [{"type": "light_attack", "direction": "none", "duration_ms": 200}],
    }
)


def obs():
    return Observation(
        step=1,
        elapsed_s=1.0,
        time_limit_s=300,
        state=GameState(400, 400, 100, 300),
        frame_jpeg=b"\xff\xd8jpeg",
        history=[],
    )


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, request, timeout_s=None):
        self.calls.append(("/chat/completions", request))
        return self.response

    def post(self, path, request, timeout_s=None):
        self.calls.append((path, request))
        return self.response


def fake_urlopen(monkeypatch, reply):
    seen = []

    def urlopen(req, timeout):
        seen.append((req.full_url, req.get_header("Authorization"), json.loads(req.data)))
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return seen


@pytest.mark.parametrize("name", sorted(PROVIDERS))
def test_each_provider_checks_then_uses_its_endpoint(monkeypatch, easy, name):
    provider = PROVIDERS[name]
    monkeypatch.setenv(provider.key_env, "secret")
    call = {"function": {"name": "act", "arguments": ATTACK}}
    choice = {"finish_reason": "tool_calls", "message": {"tool_calls": [call]}}
    seen = fake_urlopen(monkeypatch, {"choices": [choice]})
    base = "http://localhost:11434/v1" if name == "openai-compatible" else None
    agent = make_agent(name, model="m", effort="max", base_url=base)
    agent.reset(easy)
    assert agent.act(obs()).actions[0].type is ActionType.LIGHT_ATTACK
    assert len(seen) == 2  # the check before the run, then the step
    url, auth, body = seen[-1]
    assert url == f"{base or provider.base_url}/chat/completions"
    assert auth == "Bearer secret"
    assert body[provider.max_tokens_field] == 8000
    assert body["tool_choice"] == provider.tool_choice
    assert body["reasoning_effort"] == provider.efforts.get("max", "max")
    with pytest.raises(ValueError, match="no price"):
        require_known_cost(agent, 1.0)


def test_key_is_required_except_for_compatible_servers(monkeypatch):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    with pytest.raises(APIError, match="MISTRAL_API_KEY"):
        make_agent("mistral", model="m")
    seen = fake_urlopen(monkeypatch, {"choices": []})
    make_agent("openai-compatible", model="m", base_url="http://localhost:8000/v1")
    assert seen[0][1] is None


def test_error_body_fails_the_check(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    fake_urlopen(monkeypatch, {"error": {"message": "no such model"}})
    with pytest.raises(APIError, match="no such model"):
        make_agent("groq", model="m")


def test_missing_model_or_base_url():
    with pytest.raises(ValueError, match="--model"):
        ChatCompletionsAgent(PROVIDERS["xai"], "", client=object())
    with pytest.raises(ValueError, match="--base-url"):
        make_agent("openai-compatible", model="m")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--agent", "gemini"], "needs --model"),
        (["--agent", "openai-compatible", "--model", "m"], "needs --base-url"),
        (["--agent", "scripted", "--base-url", "http://x"], "does not take --base-url"),
    ],
)
def test_cli_argument_errors(capsys, args, message):
    with pytest.raises(SystemExit):
        main(["run", *args])
    assert message in capsys.readouterr().err


def openai_reply(**extra):
    return {
        "model": "gpt-6-luna",
        "status": "completed",
        "output": [
            {"type": "reasoning", "encrypted_content": "blob"},
            {"type": "function_call", "name": "act", "arguments": ATTACK},
        ],
        "usage": {
            "input_tokens": 1500,
            "output_tokens": 100,
            "input_tokens_details": {"cached_tokens": 500},
        },
        **extra,
    }


def test_openai_request_and_cost(easy):
    client = FakeClient(openai_reply())
    agent = OpenAIAgent("gpt-6-luna", effort="low", client=client)
    agent.reset(easy)
    decision = agent.act(obs())
    path, req = client.calls[-1]
    assert path == "/responses"
    assert req["store"] is False
    assert req["reasoning"] == {"effort": "low"}
    assert req["tools"][0]["name"] == "act"
    assert req["tools"][0]["strict"] is True
    assert [c["type"] for c in req["input"][0]["content"]] == [
        "input_text",
        "input_image",
        "input_text",
    ]
    assert decision.actions[0].type is ActionType.LIGHT_ATTACK
    assert decision.usage["input_tokens"] == 1000
    assert decision.cost_usd == pytest.approx((1000 * 0.1 + 100 * 0.5 + 500 * 0.01) / 1e6)
    assert "encrypted_content" not in decision.trace["content"][0]
    require_known_cost(agent, 1.0)


def test_openai_failures_become_wait(easy):
    agent = OpenAIAgent("gpt-unknown", client=FakeClient({}))
    agent.reset(easy)
    assert not agent.tracks_cost
    refusal = [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]
    for reply, error in (
        ({"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}, "max_"),
        ({"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}, "refusal"),
        ({"output": refusal}, "refusal"),
        ({"output": []}, "no act tool call"),
    ):
        decision = agent.parse_response(reply)
        assert decision.actions[0].type is ActionType.WAIT
        assert error in decision.error
        assert decision.cost_usd is None


def test_openai_checks_before_the_run(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    seen = fake_urlopen(monkeypatch, openai_reply())
    agent = make_agent("openai", model="gpt-6-luna")
    assert isinstance(agent, OpenAIAgent)
    assert seen[0][0] == "https://api.openai.com/v1/responses"
    assert isinstance(agent.client, APIClient)


@pytest.mark.parametrize("assist", [True, False])
def test_other_providers_get_the_same_assistance(easy, assist):
    step = obs()
    step.assist = assist
    step.feedback = ["The view barely changed."]
    for agent in (
        ChatCompletionsAgent(PROVIDERS["xai"], "m", client=FakeClient({})),
        OpenAIAgent("gpt-6-luna", client=FakeClient({})),
    ):
        agent.reset(easy)
        request = agent.build_request(step)
        system = request.get("instructions") or request["messages"][0]["content"]
        assert system == system_prompt(False, assist)
        content = (request.get("input") or request["messages"][1:])[0]["content"]
        assert content[-1]["text"] == user_text(step, easy, "")
