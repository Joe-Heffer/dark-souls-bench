from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from zipfile import ZipFile

import pytest

from dsbench import publish, verify
from dsbench.cli import main
from dsbench.report import build_report


def edit(run, name, change):
    path = run / name
    data = json.loads(path.read_text("utf-8"))
    change(data)
    path.write_text(json.dumps(data), "utf-8")


def pose_as_real(run):
    """Make a simulator run look like one on the real game."""

    def change(meta):
        meta["backend"] = "dsr"
        meta["environment"] |= {"git_commit": "0" * 40, "git_dirty": False}
        # The simulator's clock runs much faster than the real one.
        end = datetime.fromisoformat(meta["started_at"]) + timedelta(days=1)
        meta["finished_at"] = end.isoformat()

    edit(run, "run.json", change)


@pytest.fixture(scope="module")
def gauntlet(tmp_path_factory):
    out = tmp_path_factory.mktemp("gauntlet")
    assert main(["run", "--agent", "scripted", "--attempts", "3", "--out", str(out)]) == 0
    (run,) = out.iterdir()
    pose_as_real(run)
    # The simulator draws some endings identically; the real game does not.
    for i, frame in enumerate(sorted((run / "final_frames").iterdir())):
        frame.write_bytes(frame.read_bytes() + bytes([i]))
    return run


@pytest.fixture
def run(gauntlet, tmp_path):
    return shutil.copytree(gauntlet, tmp_path / gauntlet.name)


def test_an_untouched_run_passes_and_round_trips(run, tmp_path, capsys):
    assert verify.verify_run(run) == []
    assert main(["pack", str(run)]) == 0
    assert "submit_run.yml" in capsys.readouterr().out
    archive = run.parent / f"{run.name}.zip"
    assert main(["verify", str(archive), "-o", str(tmp_path / "in")]) == 0
    with pytest.raises(SystemExit, match="already exists"):
        main(["verify", str(archive), "-o", str(tmp_path / "in")])


def claim_a_win(run):
    path = run / "attempts.jsonl"
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    rows[0] |= {"outcome": "won", "boss_damage_fraction": 1.0, "steps": rows[0]["steps"] + 5}
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), "utf-8")


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (claim_a_win, "step records do not match"),
        (lambda r: (r / "attempts.jsonl").write_text("", "utf-8"), "attempts are missing"),
        (lambda r: next((r / "final_frames").iterdir()).unlink(), "no final screenshot"),
        (
            lambda r: edit(r, "run.json", lambda m: m["environment"].update(git_dirty=True)),
            "unmodified git checkout",
        ),
        (
            lambda r: edit(r, "run.json", lambda m: m["agent"].update(model="<script>")),
            "unexpected characters",
        ),
        (
            lambda r: edit(r, "run.json", lambda m: m["scenario_definitions"].pop()),
            "committed scenarios",
        ),
    ],
)
def test_tampering_is_noticed(run, tamper, message):
    tamper(run)
    assert any(message in p for p in verify.verify_run(run))
    assert main(["pack", str(run)]) == 1


def test_campaign_events_must_match_the_summary(tmp_path):
    assert main(["campaign", "--agent", "scripted", "--budget", "2m", "--out", str(tmp_path)]) == 0
    (run,) = tmp_path.iterdir()
    pose_as_real(run)
    assert verify.verify_run(run) == []
    edit(run, "summary.json", lambda s: s.update(bosses_defeated=9))
    assert any("boss_defeated events" in p for p in verify.verify_run(run))


@pytest.mark.parametrize("name", ["run/../evil", "/run/run.json", "run/frames/x.exe", "run.json"])
def test_unpack_refuses_unexpected_files(tmp_path, name):
    archive = tmp_path / "a.zip"
    with ZipFile(archive, "w") as z:
        z.writestr(name, "x")
    with pytest.raises(ValueError, match="unexpected file"):
        verify.unpack(archive, tmp_path / "out")


def test_community_runs_are_listed_apart(run, monkeypatch):
    with pytest.raises(ValueError, match="GitHub user"):
        publish.mark_community(run, "<b>")
    publish.mark_community(run, "someone")
    report = build_report(run)
    assert "community, not verified" in report
    assert "submitted by someone" in report
