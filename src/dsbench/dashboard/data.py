"""Reading results for the dashboard, including runs that are still being written.

Files are only ever opened for reading, with plain `open`, so that watching a run
cannot stop the harness from writing to it (on Windows, some readers would).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any

from ..report import agent_label
from ..results import find_runs, is_campaign, load_run, run_status
from ..scoring import GauntletScore, score_gauntlet
from ..types import AttemptResult, GameState

Row = dict[str, Any]


def _parse_rows(content: bytes) -> list[Row]:
    rows = []
    for line in content.splitlines():
        try:
            row = json.loads(line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def read_jsonl(path: Path) -> list[Row]:
    """The rows of a JSONL file, skipping a last line that is still being written."""
    try:
        return _parse_rows(path.read_bytes())
    except OSError:
        return []


@dataclass
class _Tail:
    """How far a growing file has been read."""

    size: int
    modified_ns: int
    offset: int  # the end of the last complete line
    last_line: bytes  # that line, to notice if the file is replaced rather than added to
    rows: list[Row]


class JsonlCache:
    """Reads JSONL files that are only added to, parsing just the lines that are new.

    The rows are shared between callers, so they must not be changed.
    """

    def __init__(self, max_files: int = 2000):
        self.max_files = max_files
        self._files: OrderedDict[Path, _Tail] = OrderedDict()
        self._lock = threading.Lock()  # each browser session has its own thread

    def read(self, path: Path) -> list[Row]:
        with self._lock:
            try:
                return self._read(path)
            except OSError:
                self._files.pop(path, None)
                return []

    def _read(self, path: Path) -> list[Row]:
        info = path.stat()
        tail = self._files.get(path)
        if tail and (tail.size, tail.modified_ns) == (info.st_size, info.st_mtime_ns):
            self._files.move_to_end(path)
            return list(tail.rows)
        added = b""
        with path.open("rb") as f:
            if tail:
                f.seek(tail.offset - len(tail.last_line))
                if f.read(len(tail.last_line)) == tail.last_line:
                    added = f.read()
                else:
                    tail = None
                    f.seek(0)
            if tail is None:
                tail = _Tail(0, 0, 0, b"", [])
                added = f.read()
        complete = added[: added.rfind(b"\n") + 1]
        tail.rows.extend(_parse_rows(complete))
        tail.offset += len(complete)
        if complete:
            tail.last_line = complete[complete.rfind(b"\n", 0, -1) + 1 :]
        tail.size, tail.modified_ns = info.st_size, info.st_mtime_ns
        rest = _parse_rows(added[len(complete) :])
        if rest:  # whole, but without its line ending: look again next time
            tail.size = -1
        self._files[path] = tail
        self._files.move_to_end(path)
        while len(self._files) > self.max_files:
            self._files.popitem(last=False)
        return tail.rows + rest


def find_step(path: Path, step: int) -> Row | None:
    """The first row for a step, without parsing the others. Traces can be very large."""
    wanted = re.compile(rb'"step":\s*%d\b' % step)
    try:
        with path.open("rb") as f:
            for line in f:
                if wanted.search(line):
                    for row in _parse_rows(line):
                        if row.get("step") == step:
                            return row
    except OSError:
        pass
    return None


def _parse_time(text: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


@dataclass
class Run:
    path: Path
    meta: dict[str, Any]
    attempts: list[AttemptResult]

    @property
    def id(self) -> str:
        return self.path.name

    @property
    def status(self) -> str:
        return run_status(self.meta, self.path)

    @property
    def backend(self) -> str:
        return str(self.meta.get("backend", "?"))

    @property
    def simulated(self) -> bool:
        return self.backend == "mock"

    @property
    def campaign(self) -> bool:
        return is_campaign(self.meta)

    @property
    def show_hud(self) -> bool:
        return bool(self.meta.get("show_hud", True))

    @property
    def scenarios(self) -> list[str]:
        ids = self.meta.get("scenarios") or dict.fromkeys(a.scenario_id for a in self.attempts)
        return [str(i) for i in ids]

    @property
    def attempts_per_boss(self) -> int:
        recorded = max((a.attempt for a in self.attempts), default=0)
        return int(self.meta.get("attempts_per_boss") or recorded)

    @property
    def boss_set(self) -> tuple[tuple[str, ...], int]:
        """What was attempted. Scores only compare between runs where this is the same."""
        return tuple(self.scenarios), self.attempts_per_boss

    @property
    def started(self) -> datetime | None:
        return _parse_time(self.meta.get("started_at"))

    @property
    def name(self) -> str:
        """A label that tells runs of the same agent apart."""
        when = f"{self.started:%Y-%m-%d %H:%M:%S}" if self.started else self.id
        return f"{agent_label(self.meta)} · {when}"

    def boss_name(self, scenario_id: str) -> str:
        for s in self.meta.get("scenario_definitions", []):
            if s.get("id") == scenario_id:
                return str(s.get("name", scenario_id))
        return scenario_id.replace("_", " ").capitalize()

    @cached_property
    def score(self) -> GauntletScore:
        """The score, without the bootstrap interval, which the dashboard does not show."""
        return score_gauntlet(self.attempts, order=self.scenarios, bootstrap=False)

    def attempt(self, key: str) -> AttemptResult | None:
        return next((a for a in self.attempts if f"{a.scenario_id}_{a.attempt}" == key), None)


Signature = tuple[tuple[int, int] | None, ...]
_loaded: dict[Path, tuple[Signature, Run]] = {}


def _signature(run_dir: Path) -> Signature:
    """Changes when the files that `load_run` reads do."""
    found: list[tuple[int, int] | None] = []
    for name in ("run.json", "attempts.jsonl"):
        try:
            info = (run_dir / name).stat()
            found.append((info.st_size, info.st_mtime_ns))
        except FileNotFoundError:
            found.append(None)
    return tuple(found)


def _load(path: Path) -> Run:
    """A run, read again only when it changes. It is shared, so it must not be changed."""
    signature = _signature(path)  # before reading, so that a later write is noticed
    cached = _loaded.get(path)
    if cached and cached[0] == signature:
        return cached[1]
    run = Run(path, *load_run(path))
    _loaded[path] = (signature, run)
    return run


def load_runs(root: str | Path) -> tuple[list[Run], list[str]]:
    """All runs, newest first, and the names of folders that could not be read."""
    runs, unreadable = [], []
    for path in find_runs(root):
        for _ in range(3):
            try:
                runs.append(_load(path))
            except (OSError, ValueError, TypeError):
                time.sleep(0.05)  # probably caught halfway through a write
                continue
            break
        else:
            unreadable.append(path.name)
    runs.sort(key=lambda r: (str(r.meta.get("started_at", "")), r.id), reverse=True)
    return runs, unreadable


def step_files(run: Run) -> dict[str, Path]:
    """Step files by attempt key, such as "gwyn_2", in the order they were played."""
    order = {s: i for i, s in enumerate(run.scenarios)}

    def position(path: Path) -> tuple[int, str, int]:
        scenario, _, n = path.stem.rpartition("_")
        return order.get(scenario, len(order)), scenario, int(n) if n.isdigit() else 0

    return {p.stem: p for p in sorted((run.path / "steps").glob("*.jsonl"), key=position)}


def attempt_name(run: Run, key: str) -> str:
    scenario, _, n = key.rpartition("_")
    return "Campaign" if run.campaign else f"{run.boss_name(scenario)}, attempt {n}"


def hp_timeline(steps: list[Row]) -> list[Row]:
    """Player and boss HP (0 to 1) against game time, one row per point and bar.

    Gaps where the boss bar is hidden start a new `segment`, so that lines are not
    drawn across them.
    """
    points: list[tuple[float, int, GameState]] = []
    for i, s in enumerate(steps):
        states = [("acted_at_s", "state_after")]
        if i == 0:
            states.insert(0, ("elapsed_s", "state_before"))
        for clock, key in states:
            if s.get(key):
                points.append((float(s[clock]), int(s["step"]), GameState.from_dict(s[key])))
    rows: list[Row] = []
    segment, visible = 0, True
    for t, step, state in points:
        base = {"t": t, "step": step}
        rows.append(base | {"who": "Player", "hp": state.player_hp_fraction, "segment": 0})
        if state.boss_visible:
            segment += not visible
            rows.append(base | {"who": "Boss", "hp": state.boss_hp_fraction, "segment": segment})
        visible = state.boss_visible
    return rows


def describe_actions(actions: Iterable[Row]) -> str:
    parts = []
    for a in actions:
        text = str(a.get("type", "?"))
        if a.get("direction") not in (None, "none"):
            text += f" {a['direction']}"
        parts.append(text)
    return ", ".join(parts)


def step_table(steps: list[Row]) -> list[Row]:
    rows = []
    for s in steps:
        after = GameState.from_dict(s["state_after"]) if s.get("state_after") else None
        boss = after.boss_hp_fraction if after and after.boss_visible else None
        rows.append(
            {
                "Step": s.get("step"),
                "Game time (s)": s.get("elapsed_s"),
                "Actions": describe_actions(s.get("actions", [])),
                "Player HP": after.player_hp_fraction if after else None,
                "Boss HP": boss,
                "Latency (s)": s.get("latency_s"),
                "Cost ($)": s.get("cost_usd"),
                "Note": s.get("note") or "",
                "Error": s.get("error") or "",
            }
        )
    return rows


@dataclass
class Live:
    """Where a run has got to."""

    key: str | None  # the attempt being played, or the last one played
    steps: list[Row]  # its steps
    total_steps: int
    invalid_steps: int
    cost_usd: float | None
    last_activity: datetime | None

    def idle_s(self, now: datetime | None = None) -> float | None:
        if self.last_activity is None:
            return None
        return max(0.0, ((now or datetime.now(UTC)) - self.last_activity).total_seconds())


def live_view(run: Run, steps_by_attempt: dict[str, list[Row]]) -> Live:
    everything = [s for steps in steps_by_attempt.values() for s in steps]
    played = [k for k, steps in steps_by_attempt.items() if steps]
    key = max(
        played,
        key=lambda k: str(steps_by_attempt[k][-1].get("recorded_at", "")),
        default=None,
    )
    steps = steps_by_attempt[key] if key else []
    last = _parse_time(steps[-1].get("recorded_at")) if steps else None
    costs = [s["cost_usd"] for s in everything if s.get("cost_usd") is not None]
    return Live(
        key=key,
        steps=steps,
        total_steps=len(everything),
        invalid_steps=sum(bool(s.get("error")) for s in everything),
        cost_usd=sum(costs) if costs else None,
        last_activity=last or run.started,
    )


def leaderboard(runs: list[Run]) -> list[Row]:
    scored = sorted(
        ((r, r.score) for r in runs),
        key=lambda x: (-x[1].score, -x[1].pass_at_1, -x[1].mean_damage),
    )
    return [
        {
            "Run": r.name,
            "Score": s.score,
            "pass@1": s.pass_at_1,
            "Mean damage": s.mean_damage,
            "Bosses beaten": f"{s.bosses_beaten}/{s.bosses_total}",
            "Attempts won": f"{sum(b.wins for b in s.bosses)}/{s.attempts}",
            "Errors": s.errors,
            "Latency p50 (s)": s.latency_p50_s,
            "Timeouts": s.timeout_steps,
            "Invalid steps": s.invalid_steps,
            "Cost ($)": s.total_cost_usd,
            "Frames": r.meta.get("agent", {}).get("frames_in_context"),
            "Folder": r.id,
        }
        for r, s in scored
    ]


def boss_grid(runs: list[Run]) -> list[Row]:
    """One row per run and boss."""
    rows = []
    for run in runs:
        for b in run.score.bosses:
            tries = [
                a for a in run.attempts if a.scenario_id == b.scenario_id and a.outcome != "error"
            ]
            rows.append(
                {
                    "run": run.name,
                    "boss": run.boss_name(b.scenario_id),
                    "best": b.best_damage,
                    "mean": b.mean_damage,
                    "wins": f"{b.wins}/{b.attempts}",
                    "each": ", ".join(f"{a.boss_damage_fraction:.0%}" for a in tries),
                }
            )
    return rows


def attempt_rows(runs: list[Run]) -> list[Row]:
    return [
        {
            "run": run.name,
            "boss": run.boss_name(a.scenario_id),
            "attempt": a.attempt,
            "result": "Won" if a.won else "Not won",
            "outcome": a.outcome,
            "damage": a.boss_damage_fraction,
            "latency": a.latency_p50_s,
            "duration": a.duration_s,
            "steps": a.steps,
            "invalid": a.invalid_steps,
            "cost": a.cost_usd,
        }
        for run in runs
        for a in run.attempts
        if a.outcome != "error"  # a harness error says nothing about the agent
    ]


def damage_by_phase(run: Run) -> list[Row]:
    """Damage taken per attempt while the agent was thinking and while it was acting.

    Empty for the real game, which cannot tell where damage came from.
    """
    totals = {"think": 0.0, "act": 0.0}
    hits = {"think": 0, "act": 0}
    seen = False
    for path in (run.path / "game_events").glob("*.jsonl"):
        for e in read_jsonl(path):
            if e.get("kind") != "boss_attack" or e.get("phase") not in totals:
                continue
            seen = True
            totals[e["phase"]] += float(e.get("damage") or 0)
            hits[e["phase"]] += e.get("outcome") == "hit"
    if not seen:
        return []
    n = max(1, len(run.attempts))
    return [
        {"run": run.name, "phase": label, "damage": totals[p] / n, "hits": hits[p] / n}
        for p, label in (("think", "Thinking"), ("act", "Acting"))
    ]


def reply_text(trace: Row) -> str:
    """The readable parts of a model reply: thinking, text and tool calls."""
    if trace.get("exception"):
        return f"{trace['exception']}: {trace.get('message', '')}"
    content = trace.get("content")
    if isinstance(content, str):
        return content
    parts = []
    for block in content if isinstance(content, list) else [content]:
        if not isinstance(block, dict):
            continue
        text = block.get("thinking") or block.get("text")
        parts.append(text if isinstance(text, str) else json.dumps(block, indent=2))
    return "\n\n".join(p for p in parts if p)


def image_file(run: Run, name: str | None) -> Path | None:
    """An image inside the run folder, if it exists."""
    if not name:
        return None
    path = (run.path / name).resolve()
    return path if path.is_relative_to(run.path.resolve()) and path.is_file() else None
