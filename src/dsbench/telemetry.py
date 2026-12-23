"""What gets recorded about a run beyond its score: metrics, traces and environment.

Nothing here feeds back into the game, the agent or the scoring.
"""

from __future__ import annotations

import platform
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from .types import Action, AgentDecision, GameEvent, GameState

# Bumped when recorded fields are renamed, removed or change meaning.
SCHEMA_VERSION = 2

# HP changes smaller than this fraction of the bar are held back until they add
# up, so that jitter in pixel readings is not counted as damage.
MIN_HP_CHANGE = 0.01

# Opaque blobs in API responses that are of no use for analysis.
_DROPPED_KEYS = {"signature", "encrypted_content"}
_PACKAGES = ("dsbench", "anthropic", "pillow", "pyyaml", "vgamepad", "mss", "pymem", "evdev")
_REPO_ROOT = Path(__file__).resolve().parents[2]


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def jsonable(value: Any) -> Any:
    """Turn API response objects into plain JSON data, dropping opaque blobs."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, Mapping):
        return {
            str(k): jsonable(v)
            for k, v in value.items()
            if v is not None and k not in _DROPPED_KEYS
        }
    if isinstance(value, list | tuple | set):
        return [jsonable(v) for v in value]
    dump = getattr(value, "model_dump", None)  # pydantic models (the Anthropic SDK)
    if callable(dump):
        return jsonable(dump(mode="json", warnings=False))
    if hasattr(value, "__dict__"):
        return jsonable(vars(value))
    return str(value)


def exception_trace(exc: Exception) -> dict[str, Any]:
    """A trace for a step where the agent raised instead of answering."""
    # The traceback goes to the console log only: its file paths can name the user.
    trace: dict[str, Any] = {"exception": type(exc).__name__, "message": str(exc)}
    for key in ("status_code", "request_id"):  # set on Anthropic SDK errors
        value = getattr(exc, key, None)
        if value is not None:
            trace[key] = jsonable(value)
    return trace


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(_REPO_ROOT), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip()


def environment_info() -> dict[str, Any]:
    """Versions needed to reproduce a run. No host or user names."""
    packages = {}
    for name in _PACKAGES:
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    info: dict[str, Any] = {
        "python": platform.python_version(),
        "platform": sys.platform,
        "os_release": platform.release(),
        "machine": platform.machine(),
        "packages": packages,
    }
    # Only a source checkout has a commit; an installed wheel does not.
    if (_REPO_ROOT / ".git").exists():
        info["git_commit"] = _git("rev-parse", "HEAD")
        status = _git("status", "--porcelain", "--untracked-files=no")
        info["git_dirty"] = None if status is None else bool(status)
    return info


class _Bar:
    """Adds up the falls and rises of one health bar, as fractions of its maximum."""

    def __init__(self) -> None:
        self.last: float | None = None
        self.lost = 0.0
        self.gained = 0.0
        self.drops = 0

    def forget(self) -> None:
        self.last = None

    def emptied(self) -> None:
        """The bar ran out between samples: count what was left as lost."""
        if self.last:
            self.lost += self.last
            self.drops += 1
        self.last = None

    def sample(self, value: float) -> None:
        if self.last is None:
            self.last = value
            return
        change = value - self.last
        # Always take a bar that has emptied, however small the last change.
        if abs(change) < MIN_HP_CHANGE and not (value <= 0 < self.last):
            return
        if change < 0:
            self.lost -= change
            self.drops += 1
        elif self.last > 0:  # a rise from zero is a respawn or the HUD returning
            self.gained += change
        self.last = value


class Metrics:
    """Totals for one attempt or campaign, stored as `metrics` in its result."""

    def __init__(self) -> None:
        self.started_at = utc_now()
        self.actions: Counter[str] = Counter()
        self.errors: Counter[str] = Counter()
        self.models: Counter[str] = Counter()
        self.events: Counter[str] = Counter()
        self.tokens: Counter[str] = Counter()
        self.think_s = self.act_s = self.observe_s = 0.0
        self.estus_used = 0
        self.lowest_player_hp: float | None = None
        self.final_state: GameState | None = None
        self._player = _Bar()
        self._boss = _Bar()

    def state(self, s: GameState) -> None:
        last = self.final_state
        if last and (last.deaths, last.bosses_defeated) != (s.deaths, s.bosses_defeated):
            # Respawned, or on to another boss: the next readings start new bars.
            if s.deaths > last.deaths:
                self._player.emptied()
            if s.bosses_defeated > last.bosses_defeated:
                self._boss.emptied()
            else:
                self._boss.forget()
        elif last and last.estus is not None and s.estus is not None:
            self.estus_used += max(0, last.estus - s.estus)
        self.final_state = s
        hp = s.player_hp_fraction
        if self.lowest_player_hp is None or hp < self.lowest_player_hp:
            self.lowest_player_hp = hp
        self._player.sample(hp)
        if s.boss_visible:
            self._boss.sample(s.boss_hp_fraction)

    def decision(self, decision: AgentDecision, latency: float) -> None:
        self.think_s += latency
        if decision.error:
            # "invalid actions: bad type" and "refusal (cyber)" group by their first part.
            self.errors[decision.error.split(":")[0].split(" (")[0]] += 1
        for key, value in decision.usage.items():
            if key == "served_by":
                self.models[str(value)] += 1
            elif isinstance(value, int):
                self.tokens[key] += value

    def acted(self, actions: list[Action], seconds: float) -> None:
        self.act_s += seconds
        self.actions.update(a.type.value for a in actions)

    def game_events(self, events: list[GameEvent]) -> None:
        self.events.update(e.kind for e in events)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": utc_now(),
            "think_s": round(self.think_s, 3),
            "act_s": round(self.act_s, 3),
            "observe_s": round(self.observe_s, 3),
            "actions_total": self.actions.total(),
            "actions": dict(self.actions),
            "tokens": dict(self.tokens),
            "errors": dict(self.errors),
            "fallback_models": dict(self.models),
            "game_events": dict(self.events),
            "damage_taken": round(self._player.lost, 4),
            "damage_taken_steps": self._player.drops,
            "healing": round(self._player.gained, 4),
            "damage_dealt": round(self._boss.lost, 4),
            "damage_dealt_steps": self._boss.drops,
            "lowest_player_hp": self.lowest_player_hp,
            "estus_used": self.estus_used,
            "final_state": asdict(self.final_state) if self.final_state else None,
        }
