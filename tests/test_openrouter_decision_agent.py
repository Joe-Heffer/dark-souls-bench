import io
import json

import pytest
from PIL import Image

from dsbench.agents import make_agent
from dsbench.agents.base import user_text
from dsbench.agents.claude import system_prompt
from dsbench.agents.openrouter import OpenRouterError
from dsbench.agents.openrouter_decision import (
    BOSS_QUESTIONS,
    CAMPAIGN_QUESTIONS,
    DecisionClient,
    OpenRouterDecisionAgent,
)
from dsbench.backends.mock import MockBackend
from dsbench.cli import main
from dsbench.runner import run_attempt
from dsbench.scenarios import campaign_scenario
from dsbench.types import (
    BOSS_ACTIONS,
    CAMPAIGN_ACTIONS,
    WAIT,
    Action,
    Frame,
    GameState,
    Observation,
)

MODEL = "typesafe/jev-1.14"


class FakeClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, request):
        self.calls.append(request)
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def reply(**choices):
    return {
        "id": "gen-dec-1",
        "model": MODEL,
        "provider": "TypeSafe",
        "answers": {
            q: {"type": "choice", "choice": c, "probabilities": {c: 0.75}, "confidence": 0.7}
            for q, c in choices.items()
        },
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 70,
            "input_tokens_details": {"cached_tokens": 400},
            "cost": 0.00004,
        },
    }


MOVE = reply(action="move", move_direction="forward", move_duration="500ms", roll_direction="left")


def make(scenario, *responses):
    agent = OpenRouterDecisionAgent(MODEL, client=FakeClient(*responses))
    agent.reset(scenario)
    return agent


def obs(**kwargs):
    return Observation(
        step=1,
        elapsed_s=1.0,
        time_limit_s=300,
        state=GameState(400, 400, 100, 300),
        frame_jpeg=b"\xff\xd8now",
        motion_frames=[Frame(b"older", 0.4), Frame(b"newer", 0.2)],
        history=["t=0.0s wait -> ..."],
        **kwargs,
    )


@pytest.mark.parametrize("campaign", [True, False])
@pytest.mark.parametrize("assist", [True, False])
def test_request_has_the_same_words_as_other_models(easy, campaign, assist):
    scenario = campaign_scenario(600) if campaign else easy
    agent = make(scenario, MOVE)
    o = obs(assist=assist, feedback=["Look around."])
    agent.act(o)
    request = agent.client.calls[0]
    assert set(request) == {"model", "state", "questions"}
    assert request["model"] == MODEL
    system, *frames, text = request["state"]
    assert system == system_prompt(campaign, assist)
    assert text == user_text(o, scenario, "")
    assert frames[0::2] == ["Screen 0.2s earlier:", "Current screen:"]
    assert all(f["image_url"]["url"].startswith("data:image/jpeg;base64,") for f in frames[1::2])
    assert request["questions"] is (CAMPAIGN_QUESTIONS if campaign else BOSS_QUESTIONS)


@pytest.mark.parametrize(
    ("scenario", "allowed", "questions"),
    [
        (None, BOSS_ACTIONS, BOSS_QUESTIONS),
        (campaign_scenario(60), CAMPAIGN_ACTIONS, CAMPAIGN_QUESTIONS),
    ],
)
def test_every_possible_answer_is_a_valid_action(easy, scenario, allowed, questions):
    agent = make(scenario or easy, MOVE)
    assert list(questions["action"]["criteria"]) == [a.value for a in allowed]
    for kind in questions["action"]["criteria"]:
        directions = questions.get(f"{kind}_direction", {"criteria": [None]})["criteria"]
        durations = questions.get(f"{kind}_duration", {"criteria": [None]})["criteria"]
        for direction in directions:
            for duration in durations:
                choices = {"action": kind}
                if direction:
                    choices[f"{kind}_direction"] = direction
                if duration:
                    choices[f"{kind}_duration"] = duration
                d = agent.parse_response(reply(**choices))
                assert d.error is None
                assert d.rejected is None
                want = Action.make(kind, direction or "none", int((duration or "200ms")[:-2]))
                assert d.actions == [want]


def test_decision_and_trace(easy):
    d = make(easy, MOVE).act(obs())
    assert [a.describe() for a in d.actions] == ["move forward 500ms"]
    assert d.note == "move (75%), forward (75%), 500ms (75%)"
    assert d.cost_usd == 0.00004
    assert d.usage == {"input_tokens": 600, "output_tokens": 70, "cache_read_input_tokens": 400}
    assert d.trace["tools"] is BOSS_QUESTIONS
    assert d.trace["frames_sent"] == 2
    assert d.trace["content"] == MOVE["answers"]
    assert "base64" not in json.dumps(d.trace)


def test_served_by_is_recorded(easy):
    d = make(easy, MOVE | {"model": f"{MODEL}-20261014"}).act(obs())
    assert d.usage["served_by"] == f"{MODEL}-20261014"


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({}, "no answer to action"),
        ({"answers": {"action": {"type": "refusal"}}}, "refusal (action)"),
        (reply(action="jump"), "unknown answer to action: 'jump'"),
        (reply(action="interact"), "unknown answer to action"),  # campaign only
        (reply(action="move", move_duration="500ms"), "no answer to move_direction"),
        (reply(action="block"), "no answer to block_duration"),
    ],
)
def test_unusable_answers_wait(easy, response, error):
    d = make(easy, response).act(obs())
    assert d.actions == [WAIT]
    assert error in d.error


def test_runs_on_mock(easy):
    agent = make(
        easy,
        reply(action="toggle_lock_on"),
        MOVE,
        reply(action="light_attack"),
        reply(action="light_attack"),
        reply(action="roll", roll_direction="back"),
        MOVE,
        reply(action="light_attack"),
    )
    r = run_attempt(MockBackend(), agent, easy, 1)
    assert r.outcome in ("won", "died", "timeout")
    assert r.boss_damage_fraction > 0
    assert r.invalid_steps == 0
    assert r.cost_usd is not None


# -- setup ---------------------------------------------------------------------------

MODELS = {
    "data": [
        {"id": MODEL, "architecture": {"input_modalities": ["text", "image"]}},
        {"id": "vendor/text-only", "architecture": {"input_modalities": ["text"]}},
    ]
}


@pytest.fixture
def api(monkeypatch):
    """Stand-in for OpenRouter; returns the requests it was sent."""
    sent = []

    def urlopen(req, timeout):
        path = req.full_url.removeprefix("https://openrouter.ai/api/v1")
        sent.append((path, json.loads(req.data) if req.data else None))
        body = {
            "/key": {"data": {}},
            "/models?output_modalities=decisions": MODELS,
            "/decisions": MOVE,
        }[path]
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return sent


def test_factory_checks_the_setup(api):
    agent = make_agent("openrouter-decision", model=MODEL, frames_in_context=3)
    assert agent.describe() == {
        "agent": "openrouter-decision",
        "model": MODEL,
        "frames_in_context": 3,
        "decision_timeout_s": 10.0,
    }
    path, probe = api[-1]
    assert path == "/decisions"
    assert probe["questions"] == CAMPAIGN_QUESTIONS
    assert agent.scenario is None


def test_probe_image_is_large_enough_for_jev(api, monkeypatch):
    sizes = []
    real = Image.new
    monkeypatch.setattr(
        "PIL.Image.new", lambda mode, size, *a: sizes.append(size) or real(mode, size, *a)
    )
    make_agent("openrouter-decision", model=MODEL)
    assert min(sizes[0]) >= 256


def test_probe_needs_answers(api, monkeypatch):
    monkeypatch.setattr(DecisionClient, "create", lambda self, request, timeout_s=None: {})
    with pytest.raises(OpenRouterError, match="did not answer"):
        make_agent("openrouter-decision", model=MODEL)


@pytest.mark.parametrize(
    ("model", "message"),
    [
        ("typesafe/jev-1.41", "not an OpenRouter decision model id.*did you mean typesafe/jev"),
        ("vendor/text-only", "does not take images"),
    ],
)
def test_bad_models_are_rejected(api, model, message):
    with pytest.raises(OpenRouterError, match=message):
        make_agent("openrouter-decision", model=model)


def test_model_required():
    with pytest.raises(ValueError, match="--model"):
        make_agent("openrouter-decision")


def test_cli_refuses_effort(capsys):
    with pytest.raises(SystemExit):
        main(["run", "--agent", "openrouter-decision", "--model", MODEL, "--effort", "low"])
    assert "does not take --effort" in capsys.readouterr().err


def test_cli_run(api, tmp_path):
    args = ["run", "--agent", "openrouter-decision", "--model", MODEL, "--out", str(tmp_path)]
    args += ["--only", "asylum_demon", "--attempts", "1", "--max-steps", "3"]
    assert main(args) == 0
    (run,) = tmp_path.iterdir()
    steps = (run / "steps").glob("*.jsonl")
    assert "move (75%)" in next(steps).read_text()
