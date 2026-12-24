"""Sanity checks for runs that other people send in.

They catch careless fakes and accidents: hand-edited scores, missing records, a changed
scenario file or harness. Someone who controls the machine can produce a folder that
passes, so a contributed run also needs a video and is listed apart from the others.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import BadZipFile, ZipFile

from .publish import ARCHIVE, check_publishable
from .results import is_campaign, load_campaign, load_events, load_run
from .scenarios import load_scenarios

MIN_ATTEMPTS = 3
MAX_UNPACKED_BYTES = 500_000_000
# The last step of a fight can run past the time limit.
OVERRUN_S = 60.0
# Names end up in Markdown tables and web pages.
_SAFE_NAME = re.compile(r"[A-Za-z0-9 ._:/@+-]{1,100}")


def _packed(name: str) -> bool:
    """Whether `dsbench pack` writes files at this path within a run."""
    return any(fnmatch(name, p) and name.count("/") == p.count("/") for p in ARCHIVE)


def unpack(archive: Path, out_dir: Path) -> Path:
    """Extract a run archive from a stranger into `out_dir` and return the run folder.

    Only the files `dsbench pack` writes are accepted. Nothing is overwritten.
    """
    try:
        with ZipFile(archive) as z:
            files = [i for i in z.infolist() if not i.is_dir()]
            if sum(i.file_size for i in files) > MAX_UNPACKED_BYTES:
                raise ValueError(f"{archive.name} is too large when unpacked")
            roots = set()
            for info in files:
                parts = PurePosixPath(info.filename).parts
                name = "/".join(parts[1:])
                if (
                    len(parts) < 2
                    or info.filename.startswith("/")
                    or "\\" in info.filename
                    or ".." in parts
                    or not _SAFE_NAME.fullmatch(info.filename)
                    or not _packed(name)
                ):
                    raise ValueError(f"unexpected file in {archive.name}: {info.filename!r}")
                roots.add(parts[0])
            if len(roots) != 1:
                raise ValueError(f"{archive.name} must hold exactly one run folder")
            run_dir = out_dir / roots.pop()
            if run_dir.exists():
                raise ValueError(f"{run_dir} already exists")
            z.extractall(out_dir, members=files)
    except BadZipFile as exc:
        raise ValueError(f"{archive.name} is not a zip file") from exc
    return run_dir


def _rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _seconds(start: str, end: str) -> float:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def _check_steps(run_dir: Path, name: str, claimed: int, cost: float | None) -> list[str]:
    """One boss attempt's (or a campaign's) step records against its totals."""
    steps = _rows(run_dir / "steps" / f"{name}.jsonl")
    problems = []
    numbers = [s["step"] for s in steps]
    # The last step counted may have ended the fight before the agent was asked.
    if numbers != list(range(1, len(steps) + 1)) or len(steps) not in (claimed, claimed - 1):
        problems.append(f"{name}: {claimed} steps claimed, but the step records do not match")
    elapsed = [s["elapsed_s"] for s in steps]
    if elapsed != sorted(elapsed):
        problems.append(f"{name}: step times go backwards")
    spent = sum(s.get("cost_usd") or 0 for s in steps)
    if abs(spent - (cost or 0)) > 0.01 + 0.001 * len(steps):
        problems.append(f"{name}: cost does not match the step records")
    answered = {s["step"] for s in steps if s.get("usage")}
    traced = {t.get("step") for t in _rows(run_dir / "traces" / f"{name}.jsonl")}
    if answered - traced:
        problems.append(f"{name}: model replies are missing from the traces")
    return problems


def _check_gauntlet(run_dir: Path, meta: dict[str, Any]) -> list[str]:
    scenarios = {s.id: s for s in load_scenarios()}
    problems = []
    # Through JSON, so that tuples and enums compare as they were written.
    committed = json.loads(json.dumps([asdict(s) for s in scenarios.values()]))
    if meta.get("scenarios") != list(scenarios) or meta.get("scenario_definitions") != committed:
        problems.append("not the full gauntlet from the committed scenarios/gauntlet.yaml")
    k = int(meta.get("attempts_per_boss", 0))
    if k < MIN_ATTEMPTS:
        problems.append(f"fewer than {MIN_ATTEMPTS} attempts per boss")
    _, attempts = load_run(run_dir)
    expected = sorted((s, i) for s in scenarios for i in range(1, k + 1))
    if sorted((a.scenario_id, a.attempt) for a in attempts) != expected:
        problems.append("attempts are missing, repeated or extra")
    frames: set[bytes] = set()
    for a in attempts:
        if a.scenario_id not in scenarios:
            continue
        name = f"{a.scenario_id}_{int(a.attempt)}"
        if a.duration_s > scenarios[a.scenario_id].time_limit_s + OVERRUN_S:
            problems.append(f"{name}: longer than the time limit")
        if not 0 <= a.boss_damage_fraction <= 1 or (a.won and a.boss_damage_fraction != 1):
            problems.append(f"{name}: impossible boss damage")
        if a.outcome == "error":
            continue
        problems += _check_steps(run_dir, name, a.steps, a.cost_usd)
        frame = run_dir / "final_frames" / f"{name}.jpg"
        if not frame.is_file():
            problems.append(f"{name}: no final screenshot")
        elif (data := frame.read_bytes()) in frames:
            problems.append(f"{name}: final screenshot is a copy of another")
        else:
            frames.add(data)
    wall = _seconds(meta["started_at"], meta["finished_at"])
    if sum(a.duration_s for a in attempts) > wall + OVERRUN_S:
        problems.append("the fights add up to more time than the run took")
    return problems


def _check_campaign(run_dir: Path, meta: dict[str, Any]) -> list[str]:
    result = load_campaign(run_dir)
    if result is None:
        return ["no summary.json"]
    problems = _check_steps(run_dir, "campaign_1", result.steps, result.cost_usd)
    events = load_events(run_dir)
    for kind, total in (("boss_defeated", result.bosses_defeated), ("died", result.deaths)):
        if sum(e.kind == kind for e in events) != total:
            problems.append(f"the number of {kind} events does not match the summary")
    for e in events:
        if not (e.frame and (run_dir / "events" / Path(e.frame).name).is_file()):
            problems.append(f"no screenshot for {e.kind} at step {e.step}")
    if result.duration_s > float(meta.get("budget_s", 0)) + OVERRUN_S:
        problems.append("played for longer than the budget")
    if result.duration_s > _seconds(meta["started_at"], meta["finished_at"]) + OVERRUN_S:
        problems.append("played for longer than the run took")
    return problems


def verify_run(run_dir: Path) -> list[str]:
    """What is wrong with a run, in words. An empty list means it passed."""
    try:
        check_publishable(run_dir)
        meta, _ = load_run(run_dir)
        problems = []
        agent = meta.get("agent", {})
        names = [run_dir.resolve().name, meta.get("run_id"), meta.get("backend")]
        names += [agent.get(k) for k in ("agent", "model", "effort")]
        if any(v is not None and not _SAFE_NAME.fullmatch(str(v)) for v in names):
            problems.append("unexpected characters in the run, model or agent name")
        if meta.get("backend") != "dsr":
            problems.append("not a run on the real game")
        if meta.get("run_id") != run_dir.resolve().name:
            problems.append("the folder name does not match the run id")
        env = meta.get("environment", {})
        if not env.get("git_commit") or env.get("git_dirty") is not False:
            problems.append("not run from an unmodified git checkout")
        check = _check_campaign if is_campaign(meta) else _check_gauntlet
        return problems + check(run_dir, meta)
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as exc:
        return [f"could not read the run: {type(exc).__name__}: {exc}"]
