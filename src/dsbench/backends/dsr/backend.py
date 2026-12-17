"""The real-game backend: Dark Souls Remastered on Windows.

Start the game, go to the title screen ("Press any button" dismissed) and
leave it in the foreground. The backend then, for every attempt:

1. returns to the title screen if a fight was in progress,
2. copies the scenario's checkpoint save into the save folder,
3. loads it, runs the scenario's entry actions (through the fog gate),
4. waits for the boss health bar, and hands control to the agent.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from ...scenarios import Scenario
from ...types import Action, GameState
from .gamepad import GamepadController, Pad
from .pixels import PixelConfig, PixelReading, read_pixels

if TYPE_CHECKING:
    from PIL.Image import Image

log = logging.getLogger(__name__)

DEFAULT_CONFIG = Path(__file__).with_name("config.yaml")
REPO_ROOT = Path(__file__).resolve().parents[4]
RESPAWN_WAIT_S = 9.0


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    cfg: dict[str, Any] = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    if path:
        override = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        cfg.update(override)
    return cfg


class FightTracker:
    """Turns noisy per-frame readings into a stable fight state."""

    def __init__(self, bar_gone_frames: int = 3):
        self.bar_gone_frames = bar_gone_frames
        self.reset()

    def reset(self) -> None:
        self.last_boss = 1.0
        self.boss_seen = False
        self.gone = 0
        self.won = False
        self.dead = False
        self.zero_hp = 0

    def update(self, r: PixelReading) -> None:
        if r.victory_banner:
            self.won = True
        if r.death_banner:
            self.dead = True
        if r.boss_hp > 0:
            self.boss_seen = True
            self.last_boss = r.boss_hp
            self.gone = 0
        elif self.boss_seen:
            self.gone += 1
            if self.last_boss < 0.1 and self.gone >= self.bar_gone_frames and r.player_hp > 0:
                self.won = True
        self.zero_hp = self.zero_hp + 1 if r.player_hp == 0 else 0
        if self.zero_hp >= 2 and not self.won:
            self.dead = True


class DSRBackend:
    def __init__(self, config: str | Path | None = None, pad: Pad | None = None, **_: Any):
        from .capture import WindowCapture
        from .saves import SaveManager, default_save_dir

        self.cfg = load_config(config)
        cap = self.cfg["capture"]
        self.capture = WindowCapture(
            self.cfg["window_title"], cap["width"], cap["height"], cap["jpeg_quality"]
        )
        if pad is None:
            from .gamepad import VGamepadPad

            pad = VGamepadPad()
        self.pad = GamepadController(pad)
        self.pixels = PixelConfig.from_dict(self.cfg["pixels"])
        save_dir = self.cfg.get("save_dir") or default_save_dir()
        if not save_dir:
            raise RuntimeError("could not find the DSR save folder; set save_dir in the config")
        ckpt = Path(self.cfg["checkpoints_dir"])
        if not ckpt.is_absolute():
            ckpt = REPO_ROOT / ckpt
        self.saves = SaveManager(save_dir, ckpt)
        self.memory = None
        if self.cfg.get("state_source") == "memory":
            from .memory import MemoryReader

            self.memory = MemoryReader(self.cfg.get("memory") or {})
            log.info("memory values available: %s", ", ".join(self.memory.available()) or "none")
        self.tracker = FightTracker(int(self.cfg.get("bar_gone_frames", 3)))
        self.at_title = True
        self.estus = 0
        self._frame: Image | None = None
        self._frame_at = 0.0

    # -- helpers ---------------------------------------------------------------------

    def _menu(self, name: str) -> None:
        for button, wait in self.cfg["menus"][name]:
            self.pad.tap(button)
            time.sleep(float(wait))

    def _grab(self, max_age: float = 0.05) -> Image:
        now = time.monotonic()
        if self._frame is None or now - self._frame_at > max_age:
            self._frame = self.capture.grab()
            self._frame_at = now
        return self._frame

    # -- GameBackend -----------------------------------------------------------------

    def load_checkpoint(self, scenario: Scenario, attempt: int) -> None:
        self.capture.focus()
        if not self.at_title:
            if self.tracker.dead:
                time.sleep(RESPAWN_WAIT_S)
            self._menu("quit_to_title")
        self.saves.install(scenario.save_file)
        self._menu("load_game")
        self.at_title = False
        self.pad.perform_all(scenario.entry_actions)
        self.tracker.reset()
        self.estus = scenario.estus
        deadline = time.monotonic() + float(self.cfg.get("boss_bar_timeout_s", 30))
        while time.monotonic() < deadline:
            if read_pixels(self._grab(0), self.pixels).boss_hp > 0:
                return
            time.sleep(0.25)
        raise RuntimeError(f"boss health bar did not appear for {scenario.name}")

    def read_state(self) -> GameState:
        r = read_pixels(self._grab(), self.pixels)
        self.tracker.update(r)
        hp, hp_max = r.player_hp, 1.0
        boss, boss_max = r.boss_hp, 1.0
        stam, stam_max = r.player_stamina, 1.0
        if self.memory:
            vals = {k: self.memory.read(k) for k in self.memory.available()}
            php, phm = vals.get("player_hp"), vals.get("player_hp_max")
            if php is not None and phm:
                hp, hp_max = php, phm
            bhp, bhm = vals.get("boss_hp"), vals.get("boss_hp_max")
            if bhp is not None and bhm:
                boss, boss_max = bhp, bhm
            sp, spm = vals.get("player_stamina"), vals.get("player_stamina_max")
            if sp is not None and spm:
                stam, stam_max = sp, spm
        return GameState(
            player_hp=hp,
            player_hp_max=hp_max,
            boss_hp=boss if not self.tracker.won else 0.0,
            boss_hp_max=boss_max,
            player_stamina=stam,
            player_stamina_max=stam_max,
            estus=self.estus,
            boss_visible=r.boss_hp > 0 or self.tracker.won,
            boss_defeated=self.tracker.won,
            player_dead=self.tracker.dead,
        )

    def observe(self) -> bytes | None:
        return self.capture.to_jpeg(self._grab())

    def act(self, actions: list[Action]) -> None:
        # Estus is counted from use_item presses; the HUD number is not read.
        self.estus = max(0, self.estus - sum(1 for a in actions if a.type.value == "use_item"))
        self.pad.perform_all(actions)
        self._frame = None

    def elapse(self, seconds: float) -> None:
        pass  # the game runs in real time on its own

    def now(self) -> float:
        return time.monotonic()

    def close(self) -> None:
        try:
            if not self.at_title:
                self._menu("quit_to_title")
        finally:
            self.saves.restore()
            self.capture.close()
