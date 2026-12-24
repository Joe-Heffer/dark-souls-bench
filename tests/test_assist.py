"""Tests for the help every agent gets: tips, stuck notes, forgiving replies, milestones."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops, ImageDraw

from dsbench.agents.base import NOTES_LIMIT, read_act_call, user_text
from dsbench.agents.claude import ClaudeAgent
from dsbench.agents.openrouter import OpenRouterAgent
from dsbench.assist import (
    BOSS_TIPS,
    CAMPAIGN_TIPS,
    HISTORY_LEN,
    SAME_VIEW,
    UNASSISTED_HISTORY_LEN,
    Coach,
)
from dsbench.backends.dsr.backend import CampaignTracker
from dsbench.backends.dsr.pixels import PixelReading, is_banner_text
from dsbench.backends.mock import MockBackend
from dsbench.backends.mock_campaign import AREA_LENGTH, MockCampaignBackend
from dsbench.cli import main
from dsbench.report import build_report
from dsbench.results import RunRecorder, load_events
from dsbench.runner import run_attempt, run_campaign
from dsbench.scenarios import campaign_scenario
from dsbench.types import (
    WAIT,
    Action,
    AgentDecision,
    CampaignResult,
    GameState,
    Observation,
)

FORWARD = [Action.make("move", "forward", 500)]
INTERACT = [Action.make("interact")]
ATTACK = [Action.make("light_attack")]
EXPLORING = GameState(1, 1, 0, 1, boss_visible=False)


def fighting(boss_hp: float) -> GameState:
    return GameState(1, 1, boss_hp, 1)


def jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


@pytest.fixture(scope="module")
def room() -> Image.Image:
    """A dark room, about as dim as the real first cell."""
    img = Image.new("RGB", (1024, 576), (10, 10, 9))
    d = ImageDraw.Draw(img)
    for i in range(9):
        shade = 14 + 6 * (i % 4)
        d.rectangle([i * 120, 40 + 30 * (i % 3), i * 120 + 70, 500], fill=(shade, shade, shade))
    d.rectangle([820, 420, 960, 540], fill=(90, 70, 40))
    return img


def person(img: Image.Image, dx: int) -> Image.Image:
    out = img.copy()
    ImageDraw.Draw(out).rectangle([430 + dx, 220, 560 + dx, 560], fill=(60, 60, 60))
    return out


# -- noticing that the agent is stuck ------------------------------------------------


def test_walking_into_a_wall_is_noticed_despite_the_moving_character(room):
    coach = Coach(campaign=True)
    assert coach.look(jpeg(person(room, 0))) is None
    for i in (1, 2):
        coach.acted(FORWARD, EXPLORING, None)
        change = coach.look(jpeg(person(room, 15 * i)))
        assert change is not None
        assert change < SAME_VIEW
        assert coach.blocked
        assert bool(coach.hints()) == (i == 2)
    assert "last 2 attempts" in coach.hints()[0]
    coach.acted(FORWARD, EXPLORING, None)
    change = coach.look(jpeg(ImageChops.offset(room, 60, 0)))
    assert change > SAME_VIEW
    assert not coach.blocked
    assert coach.hints() == []


def test_a_still_view_is_only_a_problem_when_exploring_and_moving(room):
    frame = jpeg(room)
    for campaign, actions in ((True, [WAIT]), (False, FORWARD)):
        coach = Coach(campaign)
        for _ in range(5):
            coach.look(frame)
            coach.acted(actions, EXPLORING, None)
        coach.look(frame)
        assert not coach.blocked
        assert coach.hints() == []


def test_missing_or_broken_frames_say_nothing(room):
    coach = Coach(campaign=True)
    for frame in (jpeg(room), None, b"\xff\xd8x", jpeg(room)):
        assert coach.look(frame) is None
        coach.acted(FORWARD, EXPLORING, None)
    assert coach.hints() == []


def test_pressing_interact_over_and_over_is_noticed():
    """What Gemma did in the first cell: nudge, interact, nudge, interact."""
    coach = Coach(campaign=True)
    for _ in range(4):
        coach.acted(FORWARD + INTERACT, EXPLORING, None)
    assert coach.hints() == []
    coach.acted(FORWARD + INTERACT, EXPLORING, None)
    assert "interact in 5 of your last 5 steps" in coach.hints()[0]
    for _ in range(4):
        coach.acted(FORWARD, EXPLORING, None)
    assert coach.hints() == []


def test_attacks_that_miss_are_noticed():
    coach = Coach(campaign=False)
    for _ in range(5):
        coach.acted(ATTACK, fighting(0.8), None)
    assert "did not lower the boss's health" in coach.hints()[0]
    coach.acted(ATTACK, fighting(0.7), None)
    assert coach.hints() == []


def test_dying_starts_afresh():
    coach = Coach(campaign=True)
    for _ in range(6):
        coach.acted(INTERACT, EXPLORING, None)
    coach.acted(INTERACT, EXPLORING, "died")
    assert coach.hints() == []


# -- what the runner tells the agent --------------------------------------------------


class Stubborn:
    """Repeats one decision and keeps what it was shown."""

    name = "stubborn"

    def __init__(self, decision):
        self.decision = decision
        self.seen: list[Observation] = []

    def describe(self):
        return {"agent": self.name}

    def reset(self, scenario):
        self.seen.clear()

    def act(self, obs):
        self.seen.append(obs)
        return self.decision


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_campaign_feedback_reaches_the_agent_and_the_logs(tmp_path):
    agent = Stubborn(AgentDecision(INTERACT))
    rec = RunRecorder(tmp_path, "r", {"backend": "mock"})
    run_campaign(MockCampaignBackend(), agent, budget_s=600, max_steps=30, recorder=rec)
    assert agent.seen[0].feedback == []
    assert any("used interact" in f for f in agent.seen[10].feedback)
    assert len(agent.seen[-1].history) == HISTORY_LEN
    steps = rows(rec.dir / "steps" / "campaign_1.jsonl")
    assert steps[10]["feedback"] == agent.seen[10].feedback
    assert steps[0]["view_change"] is None
    assert steps[10]["view_change"] is not None


def test_without_assistance_nothing_is_added():
    agent = Stubborn(AgentDecision(FORWARD + INTERACT))
    run_campaign(MockCampaignBackend(), agent, budget_s=600, max_steps=30, assist=False)
    assert all(o.feedback == [] and not o.assist for o in agent.seen)
    assert len(agent.seen[-1].history) == UNASSISTED_HISTORY_LEN
    assert "barely" not in " ".join(agent.seen[-1].history)


@pytest.mark.parametrize(
    ("decision", "text"),
    [
        (AgentDecision([WAIT], error="invalid actions: x", rejected="camera needs a direction"),
         "waited [your reply could not be used: camera needs a direction]"),
        (AgentDecision([WAIT], error="refusal"), "waited [no usable reply]"),
        (AgentDecision([WAIT], error="timeout", timed_out=True), "too long to answer"),
        (AgentDecision(ATTACK, rejected="unknown direction 'up'"),
         "light_attack [the actions after these could not be used: unknown direction 'up']"),
    ],
)  # fmt: skip
def test_history_says_why_an_action_was_not_used(easy, decision, text):
    agent = Stubborn(decision)
    r = run_attempt(MockBackend(render_frames=False), agent, easy, 1, max_steps=2)
    assert text in agent.seen[1].history[0]
    assert r.invalid_steps == (2 if decision.error and not decision.timed_out else 0)


# -- prompts and replies --------------------------------------------------------------


class Capture:
    """Stands in for both providers' clients and keeps the request."""

    def __init__(self):
        self.requests = []
        messages = SimpleNamespace(create=self._claude)
        self.messages, self.beta = messages, SimpleNamespace(messages=messages)

    def _claude(self, **request):
        self.requests.append(request)
        return SimpleNamespace(stop_reason="end_turn", content=[], usage=None, model=None)

    def create(self, request):
        self.requests.append(request)
        return {}


@pytest.mark.parametrize("campaign", [True, False])
@pytest.mark.parametrize("assist", [True, False])
def test_every_model_gets_the_same_words(easy, campaign, assist):
    scenario = campaign_scenario(600) if campaign else easy
    obs = Observation(
        3, 5.0, 600, EXPLORING, b"\xff\xd8", ["t=1s x"], assist=assist, feedback=["Look around."]
    )
    a, b = Capture(), Capture()
    for agent in (ClaudeAgent(client=a), OpenRouterAgent("vendor/model", client=b)):
        agent.reset(scenario)
        agent.act(obs)
    claude, router = a.requests[0], b.requests[0]
    system = claude["system"][0]["text"]
    assert system == router["messages"][0]["content"]
    assert ((CAMPAIGN_TIPS if campaign else BOSS_TIPS) in system) == assist
    assert '{"type": ' in system  # the example action survived the f-string
    text = claude["messages"][0]["content"][-1]["text"]
    assert text == router["messages"][1]["content"][-1]["text"] == user_text(obs, scenario, "")
    assert "You may be stuck:\n* Look around." in text


def act(raw, campaign=True, notes="old"):
    return read_act_call(raw, campaign, notes, {}, None)


def test_good_actions_before_a_bad_one_are_kept():
    d, _ = act({"actions": [{"type": "move", "direction": "none"}, {"type": "camera"}, "x"]})
    assert [a.describe() for a in d.actions] == ["move forward 200ms"]
    assert d.error is None
    assert d.rejected == "camera needs a direction"


@pytest.mark.parametrize("raw", [None, [], {}, {"actions": [{"direction": "forward"}]}])
def test_unusable_replies_wait(raw):
    d, notes = act(raw)
    assert d.actions == [WAIT]
    assert d.error.startswith("invalid actions")
    assert notes == "old"


def test_notes_last_until_replaced_and_survive_bad_actions():
    wait = {"actions": [{"type": "wait"}]}
    assert act(wait | {"notes": " "})[1] == "old"
    assert act(wait | {"notes": "new"})[1] == "new"
    assert act({"actions": [], "notes": "new"})[1] == "new"
    assert act(wait | {"notes": "n" * 9999})[1] == "n" * NOTES_LIMIT
    assert act(wait | {"notes": "new"}, campaign=False)[1] == "old"


# -- milestones -----------------------------------------------------------------------


def reading(boss=0.0, banner=False, died=False):
    return PixelReading(1.0, 1.0, boss, died, banner, banner)


def test_a_bonfire_banner_is_told_from_a_victory():
    t = CampaignTracker()
    assert t.update(reading(banner=True), 0) == []  # not an event: it must not cut actions short
    assert t.bonfire_lit
    t = CampaignTracker()
    t.update(reading(boss=1.0), 0)
    t.update(reading(boss=0.05), 0)
    assert t.update(reading(banner=True), 1) == ["boss_defeated"]
    t.update(reading(banner=True), 3)
    assert not t.bonfire_lit
    t.update(reading(banner=True), 60)
    assert t.bonfire_lit


def test_a_boss_is_reached_once_its_bar_stays_up():
    t = CampaignTracker()
    for now, boss in ((0, 1.0), (1, 0.0), (2, 1.0), (3, 1.0)):
        t.update(reading(boss=boss), now)
        assert not t.boss_reached
    t.update(reading(boss=1.0), 4)
    assert t.boss_reached


def test_banner_text_is_told_from_a_flame():
    region = (0.25, 0.44, 0.75, 0.56)
    flame = Image.new("RGB", (1000, 500))
    ImageDraw.Draw(flame).ellipse([440, 200, 560, 300], fill=(255, 190, 60))
    assert not is_banner_text(flame, region)
    text = Image.new("RGB", (1000, 500))
    for x in range(310, 690, 28):
        ImageDraw.Draw(text).rectangle([x, 235, x + 14, 265], fill=(220, 180, 70))
    assert is_banner_text(text, region)


def test_milestones_are_recorded_once(tmp_path):
    backend = MockCampaignBackend(render_frames=False)
    rec = RunRecorder(tmp_path, "r", {"backend": "mock", "mode": "campaign"})

    class Agent(Stubborn):
        def act(self, obs):
            backend.progress = AREA_LENGTH if obs.step > 2 else backend.progress
            return super().act(obs)

    result = run_campaign(
        backend, Agent(AgentDecision(INTERACT)), budget_s=600, max_steps=8, recorder=rec
    )
    assert list(result.milestones) == ["bonfire_lit", "boss_reached"]
    kinds = [e.kind for e in load_events(rec.dir)]
    assert kinds.count("bonfire_lit") == kinds.count("boss_reached") == 1


def campaign_result(kills=(), **milestones):
    return CampaignResult(
        "budget", len(kills), 0, 60, 9, list(kills), 0.1, 0.1, milestones=milestones
    )


def test_milestones_only_separate_runs_without_a_kill():
    best_first = [
        campaign_result([50, 90]),
        campaign_result([40], boss_reached=30),
        campaign_result([45], bonfire_lit=5, boss_reached=30),
        campaign_result(bonfire_lit=5, boss_reached=30),
        campaign_result(bonfire_lit=5),
        campaign_result(bonfire_lit=9),
        campaign_result(),
    ]
    shuffled = [best_first[i] for i in (4, 1, 6, 0, 3, 5, 2)]
    assert sorted(shuffled, key=lambda r: r.rank_key) == best_first


# -- keeping tracks apart -------------------------------------------------------------


def test_runs_with_different_help_are_ranked_apart(tmp_path, capsys, monkeypatch):
    args = ["campaign", "--agent", "scripted", "--budget", "60s", "--out"]
    # Both runs can start in the same second, which would give them the same id.
    ids = iter(["with", "without"])
    monkeypatch.setattr("dsbench.cli.new_run_id", lambda label: next(ids))
    main([*args, str(tmp_path)])
    assert "Milestones: " in capsys.readouterr().out
    main([*args, str(tmp_path), "--no-assistance"])
    metas = [json.loads(p.read_text()) for p in tmp_path.glob("*/run.json")]
    assert sorted(m["assistance"] for m in metas) == [0, 1]
    report = build_report(tmp_path)
    for label in ("assistance v1", "no assistance"):
        section = report.split(f"## Campaign (New Game) · simulator · {label}\n")[1]
        assert "\n| 1 | " in section.split("\n## ")[0]
        assert "\n| 2 | " not in section.split("\n## ")[0]
