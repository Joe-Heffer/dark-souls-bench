from __future__ import annotations

import json
import subprocess
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dsbench import dashboard
from dsbench.agents import make_agent
from dsbench.backends import make_campaign_backend
from dsbench.backends.mock import MockBackend
from dsbench.cli import main
from dsbench.dashboard import data
from dsbench.results import RunRecorder
from dsbench.runner import run_campaign, run_gauntlet
from dsbench.types import AttemptResult

APP = Path(dashboard.__file__).with_name("app.py")


class Priced:
    """The scripted agent with a cost, a note and a trace, like a model agent."""

    name = "priced"

    def __init__(self):
        self.agent = make_agent("scripted")

    def describe(self):
        return {"agent": "claude", "model": "m", "effort": "low"}

    def reset(self, scenario):
        self.agent.reset(scenario)

    def act(self, obs):
        decision = self.agent.act(obs)
        decision.cost_usd = 0.01
        decision.note = "<b>note</b>"
        decision.trace = {"prompt": "p", "content": [{"type": "text", "text": "I attack."}]}
        return decision


def play(root, easy, run_id="run1", *, finish=True, **meta):
    agent = Priced()
    base = {
        "agent": agent.describe(),
        "backend": "mock",
        "scenarios": [easy.id],
        "scenario_definitions": [asdict(easy)],
        "attempts_per_boss": 2,
    }
    rec = RunRecorder(root, run_id, base | meta, save_frames=True)
    results = run_gauntlet(MockBackend(), agent, [easy], 2, recorder=rec)
    if finish:
        rec.finish(results)
    return rec


def play_campaign(root):
    meta = {"mode": "campaign", "agent": {"agent": "scripted"}, "backend": "mock", "budget_s": 300}
    rec = RunRecorder(root, "campaign", meta)
    backend = make_campaign_backend("mock", seed=0)
    result = run_campaign(backend, make_agent("scripted"), budget_s=300, recorder=rec)
    rec.finish_campaign(result)


def test_read_jsonl_skips_a_line_still_being_written(tmp_path):
    path = tmp_path / "x.jsonl"
    path.write_text('{"a": 1}\n{"a": 2}\n{"a": ', encoding="utf-8")
    assert data.read_jsonl(path) == [{"a": 1}, {"a": 2}]
    assert data.read_jsonl(tmp_path / "missing.jsonl") == []


def test_jsonl_cache_parses_only_new_lines(tmp_path, monkeypatch):
    path = tmp_path / "x.jsonl"
    path.write_bytes(b'{"a": 1}\n{"a": 2}\n{"a": ')
    cache = data.JsonlCache()
    first = cache.read(path)
    assert first == [{"a": 1}, {"a": 2}]

    parsed = []
    parse = data._parse_rows
    monkeypatch.setattr(data, "_parse_rows", lambda b: parsed.append(b) or parse(b))
    assert cache.read(path) == first
    assert parsed == []
    with path.open("ab") as f:
        f.write(b'3}\n{"a": 4}')  # the last row is whole but its line is not
    assert cache.read(path) == [{"a": n} for n in (1, 2, 3, 4)]
    assert b"".join(parsed) == b'{"a": 3}\n{"a": 4}'
    with path.open("ab") as f:
        f.write(b'\n{"a": "\xff"}\n')
    assert cache.read(path) == [{"a": n} for n in (1, 2, 3, 4, "\ufffd")]
    assert first == [{"a": 1}, {"a": 2}]


def test_jsonl_cache_notices_replaced_and_deleted_files(tmp_path):
    path = tmp_path / "x.jsonl"
    cache = data.JsonlCache(max_files=1)
    path.write_bytes(b'{"a": 1}\n{"a": 2}\n')
    cache.read(path)
    path.write_bytes(b'{"a": 5}\n{"a": 6}\n{"a": 7}\n')
    assert cache.read(path) == [{"a": 5}, {"a": 6}, {"a": 7}]
    path.write_bytes(b'{"a": 8}\n')
    assert cache.read(path) == [{"a": 8}]
    path.unlink()
    assert cache.read(path) == []
    for name in "bc":
        (tmp_path / name).write_bytes(b"{}\n")
        assert cache.read(tmp_path / name) == [{}]
    assert len(cache._files) == 1


def test_find_step(tmp_path):
    path = tmp_path / "x.jsonl"
    rows = [{"step": 10}, {"step": 2, "usage": {"step": 1}}, {"step": 1, "prompt": '"step": 3'}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert data.find_step(path, 1) == rows[2]
    assert data.find_step(path, 3) is None
    assert data.find_step(tmp_path / "missing.jsonl", 1) is None


def test_runs_are_read_again_only_when_they_change(tmp_path):
    rec = RunRecorder(tmp_path, "run1", {"scenarios": ["a"], "attempts_per_boss": 2})
    (first,), _ = data.load_runs(tmp_path)
    assert data.load_runs(tmp_path)[0][0] is first
    rec.record_attempt(AttemptResult("a", 1, "won", 1.0, 10.0, 5, 0.1, 0.2))
    (second,), _ = data.load_runs(tmp_path)
    assert (len(second.attempts), second.score.pass_at_1) == (1, 1.0)
    rec.close("finished")
    (third,), _ = data.load_runs(tmp_path)
    assert (second.status, third.status) == ("running", "finished")


def test_load_runs_reports_folders_it_cannot_read(tmp_path, easy):
    play(tmp_path, easy)
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "run.json").write_text("{", encoding="utf-8")
    runs, unreadable = data.load_runs(tmp_path)
    assert [r.id for r in runs] == ["run1"]
    assert unreadable == ["broken"]


def test_live_view_follows_the_attempt_being_played(tmp_path, easy):
    play(tmp_path, easy, finish=False)
    (run,), _ = data.load_runs(tmp_path)
    steps = {k: data.read_jsonl(p) for k, p in data.step_files(run).items()}
    assert list(steps) == ["easy_1", "easy_2"]
    live = data.live_view(run, steps)
    assert live.key == "easy_2"
    assert live.total_steps == sum(map(len, steps.values()))
    assert live.cost_usd == pytest.approx(0.01 * live.total_steps)
    assert live.idle_s(live.last_activity + timedelta(seconds=5)) == 5
    assert data.attempt_name(run, "easy_2") == "Easy Boss, attempt 2"


def test_live_view_before_the_first_step(tmp_path):
    RunRecorder(tmp_path, "run1", {"scenarios": ["a"]})
    (run,), _ = data.load_runs(tmp_path)
    live = data.live_view(run, {})
    assert (live.key, live.steps, live.cost_usd) == (None, [], None)
    assert live.idle_s(datetime.now(UTC)) < 60


def test_hp_timeline_breaks_the_boss_line_while_it_is_hidden():
    def step(n, boss_visible):
        state = {"player_hp": 50, "player_hp_max": 100, "boss_hp": 1, "boss_hp_max": 4}
        state["boss_visible"] = boss_visible
        times = {"elapsed_s": n - 1, "acted_at_s": n}
        return {"step": n, "state_before": state, "state_after": state} | times

    rows = data.hp_timeline([step(1, True), step(2, False), step(3, True)])
    assert [(r["t"], r["hp"]) for r in rows if r["who"] == "Player"] == [
        (0, 0.5),
        (1, 0.5),
        (2, 0.5),
        (3, 0.5),
    ]
    assert [(r["t"], r["segment"]) for r in rows if r["who"] == "Boss"] == [(0, 0), (1, 0), (3, 1)]
    # Runs from before states were recorded have no timeline.
    assert data.hp_timeline([{"step": 1, "elapsed_s": 0}]) == []


def test_comparison_rows(tmp_path, easy):
    play(tmp_path, easy)
    (run,), _ = data.load_runs(tmp_path)
    (row,) = data.leaderboard([run])
    assert row["Run"].startswith("m (low effort) · 20")
    (cell,) = data.boss_grid([run])
    assert cell["boss"] == "Easy Boss"
    assert cell["wins"].endswith("/2")
    assert len(data.attempt_rows([run])) == 2
    phases = data.damage_by_phase(run)
    assert [p["phase"] for p in phases] == ["Thinking", "Acting"]
    taken = sum(
        e["damage"]
        for p in (run.path / "game_events").iterdir()
        for e in data.read_jsonl(p)
        if e["kind"] == "boss_attack"
    )
    assert sum(p["damage"] for p in phases) == pytest.approx(taken / 2)


def test_comparison_rows_leave_out_harness_errors(tmp_path):
    rec = RunRecorder(tmp_path, "run1", {"scenarios": ["a"], "attempts_per_boss": 2})
    rec.record_attempt(AttemptResult("a", 1, "won", 1.0, 10.0, 5, 0.1, 0.2))
    rec.record_attempt(AttemptResult("a", 2, "error", 0.0, 1.0, 1, 0.0, 0.0))
    (run,), _ = data.load_runs(tmp_path)
    (row,) = data.leaderboard([run])
    assert (row["pass@1"], row["Attempts won"], row["Errors"]) == (1.0, "1/1", 1)
    assert data.boss_grid([run])[0]["each"] == "100%"
    assert [a["outcome"] for a in data.attempt_rows([run])] == ["won"]


def test_reply_text():
    blocks = [{"thinking": "hm"}, {"type": "tool_use", "input": {}}]
    assert data.reply_text({"content": blocks}).startswith('hm\n\n{\n  "type": "tool_use"')
    assert data.reply_text({"content": "plain"}) == "plain"
    assert '"reasoning": "r"' in data.reply_text({"content": {"reasoning": "r"}})
    assert data.reply_text({"exception": "E", "message": "bad"}) == "E: bad"
    assert data.reply_text({}) == ""


def test_images_outside_the_run_are_not_served(tmp_path):
    RunRecorder(tmp_path, "run1", {})
    (tmp_path / "secret.jpg").write_bytes(b"x")
    (tmp_path / "run1" / "ok.jpg").write_bytes(b"x")
    (run,), _ = data.load_runs(tmp_path)
    assert data.image_file(run, "ok.jpg")
    assert data.image_file(run, "../secret.jpg") is None
    assert data.image_file(run, None) is None


def test_cli_needs_the_extra(monkeypatch, capsys):
    monkeypatch.setattr(dashboard.importlib.util, "find_spec", lambda name: None)
    assert main(["dashboard"]) == 1
    assert "--extra dashboard" in capsys.readouterr().err


def test_cli_starts_streamlit_on_this_machine_only(monkeypatch, tmp_path):
    seen = {}

    def run(command, env, check):
        seen.update(command=command, env=env)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(dashboard.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(dashboard.subprocess, "run", run)
    assert main(["dashboard", str(tmp_path), "--port", "9000"]) == 0
    assert {"--server.address=127.0.0.1", "--server.port=9000"} <= set(seen["command"])
    assert "--browser.gatherUsageStats=false" in seen["command"]
    assert seen["env"][dashboard.RESULTS_ENV] == str(tmp_path.resolve())


@pytest.fixture
def app(tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv(dashboard.RESULTS_ENV, str(tmp_path))
    return testing.AppTest.from_file(str(APP), default_timeout=30)


def text_of(elements):
    return " ".join(str(e.value) for e in elements)


def test_pages_without_runs(app):
    for page in ("Monitor", "Compare", "Inspect"):
        app.run()
        app.radio[0].set_value(page).run()
        assert not app.exception
        assert "runs yet" in text_of(app.info)


def test_monitor_shows_progress_and_warns_when_a_run_stalls(app, tmp_path, easy, monkeypatch):
    rec = play(tmp_path, easy, finish=False)
    app.run()
    assert not app.exception
    assert "Running" in text_of(app.success)
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Attempts finished"] == "2 of 2"
    assert metrics["Cost so far"].startswith("$")

    for path in (rec.dir / "steps").iterdir():
        rows = [r | {"recorded_at": "2020-01-01T00:00:00+00:00"} for r in data.read_jsonl(path)]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    app.run()
    assert "may have stopped" in text_of(app.warning)
    rec.close("interrupted")
    app.run()
    assert "Status: interrupted" in text_of(app.info)


def test_compare_leaves_out_unfinished_runs_and_other_boss_sets(app, tmp_path, easy):
    play(tmp_path, easy, "whole")
    play(tmp_path, easy, "again")
    play(tmp_path, easy, "partial", finish=False)
    play(tmp_path, easy, "other", scenarios=[easy.id, "more"])
    play_campaign(tmp_path)
    app.run()
    app.radio[0].set_value("Compare").run()
    assert not app.exception
    assert "Simulator results, not benchmark results." in text_of(app.warning)
    assert "1 unfinished run(s)" in text_of(app.caption)
    assert list(app.dataframe[0].value["Folder"]) == ["other"]
    boss_sets = app.selectbox[2]
    assert len(boss_sets.options) == 2
    boss_sets.select_index(1).run()
    assert not app.exception
    assert sorted(app.dataframe[0].value["Folder"]) == ["again", "whole"]
    assert list(app.dataframe[-1].value["Folder"]) == ["campaign"]


def test_compare_when_every_attempt_was_a_harness_error(app, tmp_path):
    rec = RunRecorder(tmp_path, "run1", {"scenarios": ["a"], "attempts_per_boss": 1})
    failed = AttemptResult("a", 1, "error", 0.0, 1.0, 1, 0.0, 0.0)
    rec.record_attempt(failed)
    rec.finish([failed])
    app.run()
    app.radio[0].set_value("Compare").run()
    assert not app.exception


def test_inspect_shows_a_step(app, tmp_path, easy):
    play(tmp_path, easy)
    play_campaign(tmp_path)
    app.run()
    app.radio[0].set_value("Inspect").run()
    assert not app.exception
    app.selectbox[0].select("run1").run()
    assert not app.exception
    app.select_slider[0].set_value(1).run()
    assert not app.exception
    assert "Step 1" in text_of(app.markdown)
    assert "Note: <b>note</b>" in text_of(app.text)
    assert app.code[0].value == "I attack."
