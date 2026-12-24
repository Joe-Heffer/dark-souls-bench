"""A run stops when the model's API keeps failing."""

import pytest

from dsbench.agents.openai_compat import APIError, ChatCompletionsAgent
from dsbench.agents.openrouter import OpenRouterError
from dsbench.agents.openrouter_decision import OpenRouterDecisionAgent
from dsbench.backends.mock import MockBackend
from dsbench.backends.mock_campaign import MockCampaignBackend
from dsbench.cli import main
from dsbench.results import load_run, run_status
from dsbench.runner import (
    MAX_REQUEST_FAILURES,
    RequestFailures,
    RequestsFailingError,
    run_attempt,
    run_campaign,
    run_gauntlet,
)
from dsbench.types import WAIT, AgentDecision


class Flaky:
    """Plays a script of replies, then repeats its last entry."""

    name = "flaky"
    request_errors = (APIError,)

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    def describe(self):
        return {"agent": "flaky"}

    def reset(self, scenario):
        pass

    def act(self, obs):
        item = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return item


DOWN = APIError("HTTP 402: no credit")
OK = AgentDecision([WAIT])


@pytest.fixture
def endless(easy):
    easy.time_limit_s = 10_000
    easy.mock.boss_damage = 0
    return easy


def backend():
    return MockBackend(render_frames=False)


@pytest.mark.parametrize("agent", [ChatCompletionsAgent, OpenRouterDecisionAgent])
def test_openrouter_errors_count(agent):
    assert issubclass(OpenRouterError, agent.request_errors)


def test_attempt_stops_at_the_limit(endless):
    agent = Flaky(DOWN)
    result = run_attempt(backend(), agent, endless, 1)
    assert agent.calls == MAX_REQUEST_FAILURES
    assert result.outcome == "error"
    assert "HTTP 402" in result.error


@pytest.mark.parametrize(
    "reply",
    [OK, AgentDecision([WAIT], error="refusal")],
)
def test_a_reply_resets_the_count(endless, reply):
    failures = [DOWN] * (MAX_REQUEST_FAILURES - 1)
    agent = Flaky(*failures, reply, *failures, OK)
    result = run_attempt(backend(), agent, endless, 1, max_steps=60)
    assert result.outcome == "max_steps"


def test_timeouts_neither_count_nor_reset():
    failures = RequestFailures()
    failures.add(AgentDecision([WAIT], request_failed=True))
    failures.add(AgentDecision([WAIT], timed_out=True))
    assert failures.consecutive == 1


@pytest.mark.parametrize("error", [RuntimeError("bug"), TimeoutError("slow")])
def test_other_errors_do_not_stop_a_run(endless, error):
    result = run_attempt(backend(), Flaky(error), endless, 1, max_steps=30)
    assert result.outcome == "max_steps"


def test_count_carries_across_attempts(easy):
    easy.time_limit_s = 10_000
    agent = Flaky(DOWN)
    with pytest.raises(RequestsFailingError):
        run_gauntlet(backend(), agent, [easy], 50, max_steps=3)
    assert agent.calls == MAX_REQUEST_FAILURES


def test_attempt_without_any_reply_is_an_error(endless):
    result = run_attempt(backend(), Flaky(DOWN), endless, 1, max_steps=3)
    assert result.outcome == "error"


def test_campaign_stops():
    result = run_campaign(MockCampaignBackend(render_frames=False), Flaky(DOWN), budget_s=10_000)
    assert result.outcome == "error"
    assert result.steps == MAX_REQUEST_FAILURES


@pytest.mark.parametrize("command", [["run", "--attempts", "50"], ["campaign"]])
def test_cli_marks_the_run_failed(tmp_path, monkeypatch, command):
    monkeypatch.setattr("dsbench.cli.make_agent", lambda *a, **k: Flaky(DOWN))
    code = main([*command, "--agent", "scripted", "--out", str(tmp_path)])
    assert code == 1
    (run_dir,) = tmp_path.iterdir()
    meta, _ = load_run(run_dir)
    assert run_status(meta, run_dir) == "failed"
