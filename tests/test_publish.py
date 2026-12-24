from __future__ import annotations

import io
import json
import subprocess
from zipfile import ZipFile

import pytest

from dsbench import dashboard, publish
from dsbench.cli import main
from dsbench.dashboard import data, published
from dsbench.results import RunRecorder
from dsbench.types import AttemptResult


def record(root, run_id="run1", *, backend="dsr", finish=True):
    rec = RunRecorder(root, run_id, {"backend": backend, "scenarios": ["a"]}, save_frames=True)
    result = AttemptResult("a", 1, "won", 1.0, 10.0, 5, 0.1, 0.2)
    rec.record_attempt(result)
    rec.save_frame("a", 1, 1, b"frame")
    rec.save_final_frame("a", 1, b"final")
    rec._append("steps/a_1.jsonl", [{"step": 1}])
    if finish:
        rec.finish([result])
    return rec.dir


def names(path):
    with ZipFile(path) as archive:
        return {n for n in archive.namelist() if not n.endswith("/")}


@pytest.fixture
def gh(monkeypatch):
    """Records GitHub CLI calls. The results release does not exist yet."""
    calls = []
    real_run = subprocess.run

    def run(command, **options):
        if command[0] != "gh":
            return real_run(command, **options)  # the recorder asks git for the commit
        calls.append(command[1:])
        if "upload" in command:
            assert "run1/run.json" in names(command[-1])
        return subprocess.CompletedProcess(command, int("view" in command))

    monkeypatch.setattr(publish.shutil, "which", lambda name: name)
    monkeypatch.setattr(publish.subprocess, "run", run)
    return calls


def test_archives_leave_out_step_screenshots(tmp_path):
    archive = publish.pack_run(record(tmp_path), tmp_path)
    assert names(archive) == {
        "run1/run.json",
        "run1/summary.json",
        "run1/attempts.jsonl",
        "run1/steps/a_1.jsonl",
        "run1/final_frames/a_1.jpg",
    }


def test_publish_uploads_to_a_release_and_rebuilds_the_site(tmp_path, gh):
    assert main(["publish", str(record(tmp_path))]) == 0
    assert [c[:2] for c in gh] == [
        ["release", "view"],
        ["release", "create"],
        ["release", "upload"],
        ["workflow", "run"],
    ]
    assert "--latest=false" in gh[1]


@pytest.mark.parametrize(
    ("options", "message"),
    [({"backend": "mock"}, "never benchmark results"), ({"finish": False}, "only finished runs")],
)
def test_publish_refuses_simulator_and_unfinished_runs(tmp_path, gh, options, message):
    good = record(tmp_path)
    bad = record(tmp_path, "bad", **options)
    with pytest.raises(SystemExit, match=message):
        main(["publish", str(good), str(bad)])
    assert gh == []


def test_publish_refuses_other_folders_and_needs_gh(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="not a run folder"):
        main(["publish", str(tmp_path)])
    monkeypatch.setattr(publish.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="GitHub CLI"):
        main(["publish", str(record(tmp_path))])


def test_site_can_be_built_without_results(tmp_path):
    out = tmp_path / "site"
    assert main(["site", str(tmp_path / "missing"), "-o", str(out)]) == 0
    assert "No results have been published yet" in (out / "leaderboard.md").read_text("utf-8")
    headline = (out / "headline.md").read_text("utf-8")
    assert "Placeholder results" in headline
    assert "**Best score**" in headline
    assert "Score (0–100%)" in headline
    assert names(out / "dashboard" / "overview.zip") == set()


def test_site_has_finished_runs_only_and_forgets_removed_ones(tmp_path):
    results, out = tmp_path / "results", tmp_path / "site"
    gone = out / "dashboard" / "runs" / "gone.zip"
    gone.parent.mkdir(parents=True)
    gone.touch()
    record(results)
    record(results, "partial", finish=False)
    assert publish.build_site(results, out) == 1
    assert [p.name for p in gone.parent.iterdir()] == ["run1.zip"]
    assert names(gone.parent / "run1.zip") == {"steps/a_1.jsonl", "final_frames/a_1.jpg"}
    assert names(out / "dashboard" / "overview.zip") == {
        f"results/run1/{n}" for n in ("run.json", "summary.json", "attempts.jsonl")
    }
    assert "dsbench/dashboard/app.py" in names(out / "dashboard" / "app.zip")
    headline = (out / "headline.md").read_text("utf-8")
    assert "Placeholder results" not in headline
    assert "**Best score**" in headline
    assert "100.0%" in headline
    assert "1 / 1" in headline
    page = (out / "dashboard" / "index.html").read_text("utf-8")
    assert published.SITE_ENV in page
    assert dashboard.RESULTS_ENV in page


def test_details_are_downloaded_once_when_published(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("steps/a_1.jsonl", json.dumps({"step": 1}))
    urls = []

    def download(url):
        urls.append(url)
        return buffer.getvalue()

    monkeypatch.setattr(published, "_download", download)
    run = tmp_path / "run 1"
    published.fetch_details(run)
    assert urls == []  # nothing to download for a local dashboard

    monkeypatch.setenv(published.SITE_ENV, "https://example.org/dashboard/")
    published.fetch_details(run)
    published.fetch_details(run)
    assert urls == ["https://example.org/dashboard/runs/run%201.zip"]
    assert data.read_jsonl(run / "steps" / "a_1.jsonl") == [{"step": 1}]


def test_published_pages(tmp_path, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    record(tmp_path)
    for name in ("steps/a_1.jsonl", "steps"):
        path = tmp_path / "run1" / name
        path.rmdir() if path.is_dir() else path.unlink()

    def fail(url):
        raise OSError("HTTP 404")

    monkeypatch.setattr(published, "_download", fail)
    monkeypatch.setenv(dashboard.RESULTS_ENV, str(tmp_path))
    monkeypatch.setenv(published.SITE_ENV, "https://example.org/")
    script = publish._PACKAGE / "dashboard" / "app.py"
    app = testing.AppTest.from_file(str(script), default_timeout=30).run()
    assert not app.exception
    assert app.radio[0].options == ["Compare", "Inspect"]
    app.radio[0].set_value("Inspect").run()
    assert not app.exception
    assert "Could not download this run: HTTP 404" in app.error[0].value
