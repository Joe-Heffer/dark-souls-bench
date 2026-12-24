"""Sharing finished runs: archives on a GitHub release, and the website built from them.

Archives are release assets, so no results are ever committed to the repository. The
website has a leaderboard page and the dashboard, which runs in the visitor's browser
(Streamlit on Pyodide, through stlite). The dashboard loads a small overview of all runs
first and the details of a run only when someone opens it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .report import build_headline, build_report
from .results import find_runs, load_run, run_status

RELEASE = "results"
RELEASE_NOTES = (
    "Archives of published benchmark runs, added with `dsbench publish`. The website is built "
    "from the files attached here."
)

# Enough for the leaderboard and comparisons.
OVERVIEW = ("run.json", "summary.json", "attempts.jsonl", "events.jsonl")
# What the dashboard needs to step through a run.
DETAILS = ("steps/*.jsonl", "traces/*.jsonl", "final_frames/*.jpg")
# Everything but frames/, which holds a screenshot of every step and can be huge.
ARCHIVE = (*OVERVIEW, *DETAILS, "game_events/*.jsonl", "prompts/*.json", "events/*.jpg")

_PACKAGE = Path(__file__).parent


def _add_run(archive: ZipFile, run_dir: Path, patterns: Iterable[str], prefix: str) -> None:
    for pattern in patterns:
        for path in sorted(run_dir.glob(pattern)):
            archive.write(path, f"{prefix}{path.relative_to(run_dir).as_posix()}")


def pack_run(run_dir: Path, out_dir: Path) -> Path:
    """Zip a run, without its step-by-step screenshots, as `<run id>.zip`."""
    target = out_dir / f"{run_dir.name}.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        _add_run(archive, run_dir, ARCHIVE, f"{run_dir.name}/")
    return target


def check_publishable(run_dir: Path) -> None:
    """Raise ValueError unless this is a finished run on the real game."""
    if not (run_dir / "run.json").is_file():
        raise ValueError(f"{run_dir} is not a run folder")
    meta, _ = load_run(run_dir)
    if meta.get("backend") == "mock":
        raise ValueError(f"{run_dir.name}: simulator results are never benchmark results")
    status = run_status(meta, run_dir)
    if status != "finished":
        raise ValueError(f"{run_dir.name}: only finished runs can be published, not {status} ones")


def mark_community(run_dir: Path, user: str) -> None:
    """Note in run.json who sent a run in, so that it is listed apart."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", user):
        raise ValueError(f"{user!r} is not a GitHub user name")
    path = run_dir / "run.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(meta | {"submitted_by": user}, indent=2) + "\n", encoding="utf-8")


def publish(run_dirs: list[Path], *, submitted_by: str | None = None) -> None:
    """Upload runs to the results release with the GitHub CLI, creating it if needed."""
    runs = [d.resolve() for d in run_dirs]
    for run in runs:
        check_publishable(run)
    if submitted_by is not None:
        # Imported here because verify builds on this module.
        from .verify import verify_run

        for run in runs:
            if problems := verify_run(run):
                raise ValueError(f"{run.name}: {'; '.join(problems)}")
        for run in runs:
            mark_community(run, submitted_by)
    if shutil.which("gh") is None:
        raise ValueError("publishing needs the GitHub CLI: https://cli.github.com")
    with tempfile.TemporaryDirectory() as tmp:
        archives = [str(pack_run(run, Path(tmp))) for run in runs]
        exists = subprocess.run(["gh", "release", "view", RELEASE], capture_output=True)
        if exists.returncode:
            # Not "latest", which should stay the newest version of the package.
            options = ["--title", "Benchmark results", "--notes", RELEASE_NOTES, "--latest=false"]
            subprocess.run(["gh", "release", "create", RELEASE, *options], check=True)
        # Without --clobber, so that a published run cannot be replaced by accident.
        subprocess.run(["gh", "release", "upload", RELEASE, *archives], check=True)
    # Uploading to a release does not start any workflow by itself.
    subprocess.run(["gh", "workflow", "run", "docs.yml"], check=True)


def build_site(results: Path, out: Path) -> int:
    """Write `leaderboard.md` and a static `dashboard/` for the finished runs in a folder.

    Returns the number of runs included.
    """
    runs = [p for p in find_runs(results) if run_status(load_run(p)[0], p) == "finished"]
    dashboard = out / "dashboard"
    if dashboard.exists():
        shutil.rmtree(dashboard)  # do not keep runs that are no longer published
    (dashboard / "runs").mkdir(parents=True)

    report = build_report(results) if runs else "No results have been published yet.\n"
    # The page it is included in has its own title.
    report = report.removeprefix("# Dark Souls Bench results\n").lstrip("\n")
    (out / "leaderboard.md").write_text(report, encoding="utf-8")
    (out / "headline.md").write_text(build_headline(results), encoding="utf-8")

    with ZipFile(dashboard / "app.zip", "w", ZIP_DEFLATED) as archive:
        for path in sorted([*_PACKAGE.glob("*.py"), *(_PACKAGE / "dashboard").glob("*.py")]):
            archive.write(path, f"dsbench/{path.relative_to(_PACKAGE).as_posix()}")
    with ZipFile(dashboard / "overview.zip", "w", ZIP_DEFLATED) as archive:
        archive.mkdir("results")
        for run in runs:
            _add_run(archive, run, OVERVIEW, f"results/{run.name}/")
    for run in runs:
        with ZipFile(dashboard / "runs" / f"{run.name}.zip", "w", ZIP_DEFLATED) as archive:
            _add_run(archive, run, DETAILS, "")
    shutil.copy(_PACKAGE / "dashboard" / "site.html", dashboard / "index.html")
    return len(runs)
