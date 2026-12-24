"""The real-game backend: Dark Souls Remastered on Windows, or on Linux under Proton.

With `launch`, the backend starts the game and closes it at the end. Otherwise
start it by hand and leave it on the title screen in the foreground. For the boss
gauntlet the backend then, for every attempt:

1. returns to the title screen if a fight was in progress,
2. copies the scenario's checkpoint save into the save folder,
3. loads it, runs the scenario's entry actions (through the fog gate),
4. waits for the boss health bar, and hands control to the agent.

For a campaign it moves the player's save aside, starts from `campaign_save` if
that file exists (otherwise by the `menus.new_game` sequence, or by waiting for a
person to create the character) and counts boss kills and deaths from the screen.
"""

from __future__ import annotations

import logging
import sys
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from ...scenarios import Scenario
from ...types import HIT_INTERRUPT_FRACTION, Action, ActReport, Frame, GameEvent, GameState
from ..base import pick_motion
from . import game
from .gamepad import GamepadController, Pad
from .pixels import PixelConfig, PixelReading, is_title_screen, read_pixels

if TYPE_CHECKING:
    from PIL.Image import Image

    from .saves import SaveManager

log = logging.getLogger(__name__)

DEFAULT_CONFIG = Path(__file__).with_name("config.yaml")
REPO_ROOT = Path(__file__).resolve().parents[4]
RESPAWN_WAIT_S = 9.0
RECENT_FRAMES = 16  # kept for motion frames
ENTER_EVERY_S = 1.5  # between presses of A on the way into the game
TITLE_WAIT_S = 15.0
QUIT_TRIES = 3
HUD_CHECKS = 10  # readings, 0.25 s apart, before warning that there is no HUD


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    cfg: dict[str, Any] = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    if path:
        override = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        cfg.update(override)
    return cfg


# A boss bar starts full. Red that never read this high is not one, so it cannot
# count as a kill or as reaching a boss.
FULL_ENOUGH_BOSS = 0.5


class FightTracker:
    """Turns noisy per-frame readings into a stable fight state."""

    def __init__(self, bar_gone_frames: int = 3):
        self.bar_gone_frames = bar_gone_frames
        self.reset()

    def reset(self) -> None:
        self.last_boss = 1.0
        self.boss_seen = False
        self.peak_boss = 0.0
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
            self.peak_boss = max(self.peak_boss, r.boss_hp)
            self.gone = 0
        elif self.boss_seen:
            self.gone += 1
            if (
                self.peak_boss >= FULL_ENOUGH_BOSS
                and self.last_boss < 0.1
                and self.gone >= self.bar_gone_frames
                and r.player_hp > 0
            ):
                self.won = True
        self.zero_hp = self.zero_hp + 1 if r.player_hp == 0 else 0
        if self.zero_hp >= 2 and not self.won:
            self.dead = True


class CampaignTracker:
    """Counts boss kills and deaths over a long, unscripted play session.

    Gold banner text is not only "VICTORY ACHIEVED" ("BONFIRE LIT" looks
    similar), so a victory banner only counts as a kill if a boss bar was on
    screen recently and nearly empty. A boss bar that empties and disappears
    while the player is alive also counts. Each kind of event has a cooldown
    so one banner is counted once.

    It also notes two milestones. A boss has been reached once its health bar has
    stayed up for `boss_bar_s`. A bonfire has been lit when gold banner text
    appears with no boss fight or kill in the last `recent_boss_s`.
    """

    def __init__(
        self,
        cooldown_s: float = 15.0,
        recent_boss_s: float = 30.0,
        low_boss: float = 0.25,
        bar_gone_frames: int = 3,
        boss_bar_s: float = 2.0,
    ):
        self.boss_bar_s = boss_bar_s
        self.bonfire_lit = False
        self.boss_reached = False
        self._bar_since: float | None = None
        self.cooldown_s = cooldown_s
        self.recent_boss_s = recent_boss_s
        self.low_boss = low_boss
        self.bar_gone_frames = bar_gone_frames
        self.kills = 0
        self.deaths = 0
        self._boss_seen_at: float | None = None
        self._last_boss = 1.0
        self._peak_boss = 0.0
        self._gone = 0
        self._last_kill = -1e9
        self._last_death = -1e9
        self._death_banner = False

    def update(self, r: PixelReading, now: float) -> list[str]:
        events: list[str] = []
        if r.death_banner and not self._death_banner and now - self._last_death > self.cooldown_s:
            self.deaths += 1
            self._last_death = now
            self._boss_seen_at = None  # the fight is lost; the boss resets
            self._peak_boss = 0.0
            events.append("died")
        self._death_banner = r.death_banner
        if r.boss_hp > 0:
            if self._boss_seen_at is None or now - self._boss_seen_at > self.recent_boss_s:
                self._peak_boss = 0.0  # a new fight
            self._peak_boss = max(self._peak_boss, r.boss_hp)
            self._boss_seen_at = now
            self._last_boss = r.boss_hp
            self._gone = 0
        elif self._boss_seen_at is not None:
            self._gone += 1
        recent = self._boss_seen_at is not None and now - self._boss_seen_at <= self.recent_boss_s
        real = self._peak_boss >= FULL_ENOUGH_BOSS
        low = self._last_boss < self.low_boss
        by_banner = r.victory_banner and recent and real and low
        by_bar = (
            recent
            and real
            and self._last_boss < 0.1
            and self._gone >= self.bar_gone_frames
            and r.player_hp > 0
            and not r.death_banner
        )
        if (by_banner or by_bar) and now - self._last_kill > self.cooldown_s:
            self.kills += 1
            self._last_kill = now
            self._boss_seen_at = None
            self._peak_boss = 0.0
            events.append("boss_defeated")
        # Milestones are not returned as events: those cut the agent's actions short.
        if r.boss_hp > 0:
            self._bar_since = now if self._bar_since is None else self._bar_since
            self.boss_reached |= real and now - self._bar_since >= self.boss_bar_s
        else:
            self._bar_since = None
        after_kill = now - self._last_kill <= self.recent_boss_s
        if r.banner_text and not r.death_banner and not recent and not after_kill:
            self.bonfire_lit = True
        return events


class HitDetector:
    """Spots a big loss of health while actions run.

    Health is compared with the highest reading since the actions began. Two low
    readings in a row are needed, because an effect drawn over the bar can hide
    it for a frame.
    """

    def __init__(self) -> None:
        self._highest = 0.0
        self._low = 0

    def update(self, hp: float) -> bool:
        self._highest = max(self._highest, hp)
        self._low = self._low + 1 if self._highest - hp >= HIT_INTERRUPT_FRACTION else 0
        return self._low >= 2


def default_pad() -> Pad:
    if sys.platform == "linux":
        from .linux import UInputPad

        return UInputPad()
    from .gamepad import VGamepadPad

    return VGamepadPad()


class DSRBackend:
    def __init__(
        self,
        config: str | Path | None = None,
        pad: Pad | None = None,
        manual_start: Callable[[], None] | None = None,
        launch: bool = False,
        **_: Any,
    ):
        from .capture import WindowCapture

        self.cfg = load_config(config)
        self.launched = launch
        if launch and game.is_running(self.cfg["window_title"]):
            raise RuntimeError("the game is already running; close it with `dsbench game close`")
        cap = self.cfg["capture"]
        # The pad comes first: on Linux the game must find it at launch, as
        # plugging a controller into a running game makes it exit.
        if pad is None and sys.platform == "linux":
            self._warn_if_running()
        self._raw_pad = pad or default_pad()
        self.pad = GamepadController(self._raw_pad)
        wait_s = float(self.cfg.get("window_wait_s", 0)) if sys.platform == "linux" else 0.0
        if launch:
            log.info("launching the game")
            game.launch()
            wait_s = wait_s or 300.0
        elif wait_s:
            log.info("virtual pad ready; launch the game now (waiting up to %.0fs)", wait_s)
        self.capture = WindowCapture(
            self.cfg["window_title"],
            cap["width"],
            cap["height"],
            cap["jpeg_quality"],
            window_class=self.cfg.get("window_class"),
            wait_s=wait_s,
            guard_focus=True,
            refocus_after_s=float(self.cfg.get("refocus_after_s", 5)),
            focus_timeout_s=float(self.cfg.get("focus_timeout_s", 30)),
        )
        self.pixels = PixelConfig.from_dict(self.cfg["pixels"])
        self.manual_start = manual_start
        self._saves: SaveManager | None = None
        self.campaign: CampaignTracker | None = None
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
        self._recent: deque[tuple[float, Image]] = deque(maxlen=RECENT_FRAMES)
        self._events: list[GameEvent] = []

    # -- helpers ---------------------------------------------------------------------

    def _warn_if_running(self) -> None:
        from .linux import DEFAULT_WINDOW_CLASS, HyprlandWindow

        try:
            HyprlandWindow(
                self.cfg["window_title"], self.cfg.get("window_class") or DEFAULT_WINDOW_CLASS
            )
        except RuntimeError:
            return
        log.warning(
            "the game is already running, so it may exit or ignore the virtual pad; "
            "if so, close it, start the harness, then launch the game"
        )

    def _check_hud(self) -> None:
        """Warn if no health bar can be read once the player is in control."""
        for _ in range(HUD_CHECKS):
            if read_pixels(self._grab(0), self.pixels).player_hp > 0:
                return
            time.sleep(0.25)
        log.warning(
            "cannot read the player's health bar, so HP and boss kills will not be tracked; "
            "turn the HUD on in the game options and check with `dsbench calibrate`"
        )

    def _save_dir(self) -> Path | None:
        from .saves import default_save_dir

        configured = self.cfg.get("save_dir")
        return Path(configured) if configured else default_save_dir()

    @property
    def saves(self) -> SaveManager:
        """The save manager, created on first use (a campaign may not need one)."""
        if self._saves is None:
            from .saves import SaveManager

            save_dir = self._save_dir()
            if not save_dir:
                raise RuntimeError("could not find the DSR save folder; set save_dir in the config")
            ckpt = Path(self.cfg["checkpoints_dir"])
            if not ckpt.is_absolute():
                ckpt = REPO_ROOT / ckpt
            self._saves = SaveManager(save_dir, ckpt)
        return self._saves

    def _menu(self, name: str) -> None:
        for button, wait in self.cfg["menus"][name]:
            self.pad.tap(button)
            time.sleep(float(wait))

    def _enter_game(self) -> None:
        """Load the save in slot 1, from the opening logos or the title screen.

        A skips the logos, dismisses messages and picks Continue, so it is
        pressed until a health bar shows that the character is in play.
        """
        deadline = time.monotonic() + float(self.cfg.get("load_timeout_s", 120))
        seen = 0
        while time.monotonic() < deadline:
            if read_pixels(self._grab(0), self.pixels).player_hp > 0:
                seen += 1
                if seen >= 2:
                    return
                time.sleep(0.25)
                continue
            seen = 0
            self.capture.ensure_focus()
            self.pad.tap("A")
            time.sleep(ENTER_EVERY_S)
        raise RuntimeError(
            "the game did not load: no health bar appeared; is the HUD on in this save?"
        )

    def _at_title_screen(self, wait_s: float = 0.0) -> bool:
        deadline = time.monotonic() + wait_s
        while not is_title_screen(self._grab(0)):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.5)
        return True

    def _quit_to_title(self) -> None:
        """Return to the title screen, checking that it is reached."""
        for _ in range(QUIT_TRIES):
            if self._at_title_screen():
                break
            self.capture.ensure_focus()
            for _ in range(4):  # back out of any menu that is open
                self.pad.tap("B")
                time.sleep(0.3)
            self._menu("quit_to_title")
            if self._at_title_screen(TITLE_WAIT_S):
                break
        else:
            raise RuntimeError("the title screen did not appear")
        self.at_title = True

    def _grab(self, max_age: float = 0.05) -> Image:
        now = time.monotonic()
        if self._frame is None or now - self._frame_at > max_age:
            self._frame = self.capture.grab()
            self._frame_at = time.monotonic()
            self._recent.append((self._frame_at, self._frame))
        return self._frame

    def _watch(self, hits: HitDetector) -> str | None:
        """Look at the screen while actions run; return a reason to stop them."""
        img = self.capture.try_grab()
        if img is None:
            return None
        now = time.monotonic()
        self._recent.append((now, img))
        r = read_pixels(img, self.pixels)
        # Only banners go to the trackers from here. Their other rules count
        # consecutive readings, and were set for one or two readings per step.
        if r.death_banner or r.victory_banner:
            if self.campaign is not None:
                events = self.campaign.update(r, now)
                if events:
                    return events[0]
            else:
                self.tracker.update(r)
                if self.tracker.won:
                    return "boss_defeated"
                if self.tracker.dead:
                    return "died"
        return "hit" if hits.update(r.player_hp) else None

    # -- GameBackend -----------------------------------------------------------------

    def load_checkpoint(self, scenario: Scenario, attempt: int) -> None:
        self.capture.focus()
        if not self.at_title:
            if self.tracker.dead:
                time.sleep(RESPAWN_WAIT_S)
            self._quit_to_title()
        self.saves.install(scenario.save_file)
        self.at_title = False
        self._enter_game()
        self.pad.perform_all(scenario.entry_actions)
        self.tracker.reset()
        self._recent.clear()
        self.estus = scenario.estus
        deadline = time.monotonic() + float(self.cfg.get("boss_bar_timeout_s", 30))
        while time.monotonic() < deadline:
            if read_pixels(self._grab(0), self.pixels).boss_hp > 0:
                return
            time.sleep(0.25)
        raise RuntimeError(
            f"boss health bar did not appear for {scenario.name}; is the HUD turned on?"
        )

    def start_new_game(self) -> None:
        """Begin a campaign: New Game with the standard character, then hand over."""
        self.capture.focus()
        save = self._campaign_save()
        if save:
            self.saves.install(save)
        elif self._save_dir():
            self.saves.clear()
        else:
            log.warning("no existing save found; New Game will make the first one")
        self.at_title = False
        self._recent.clear()
        self.campaign = CampaignTracker(
            cooldown_s=float(self.cfg.get("campaign_event_cooldown_s", 15)),
            bar_gone_frames=int(self.cfg.get("bar_gone_frames", 3)),
        )
        if save:
            self._enter_game()
        elif self.cfg["menus"].get("new_game"):
            self._menu("new_game")
        elif self.manual_start is not None:
            self.manual_start()
            self.capture.focus()
        else:
            raise RuntimeError("set menus.new_game in the config, or start manually")
        self._check_hud()

    def _campaign_save(self) -> str | None:
        """The save of a character at the very start of the game, if there is one."""
        name = self.cfg.get("campaign_save")
        if name and self._save_dir() and self.saves.checkpoint_file(name).exists():
            return str(name)
        return None

    def _campaign_state(self, r: PixelReading) -> GameState:
        assert self.campaign is not None
        self.campaign.update(r, self.now())
        return GameState(
            player_hp=r.player_hp,
            player_hp_max=1.0,
            boss_hp=r.boss_hp,
            boss_hp_max=1.0,
            player_stamina=r.player_stamina,
            player_stamina_max=1.0,
            boss_visible=r.boss_hp > 0,
            bosses_defeated=self.campaign.kills,
            deaths=self.campaign.deaths,
            bonfire_lit=self.campaign.bonfire_lit,
            boss_reached=self.campaign.boss_reached,
        )

    def read_state(self) -> GameState:
        r = read_pixels(self._grab(), self.pixels)
        if self.campaign is not None:
            return self._campaign_state(r)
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

    def motion_frames(self, count: int) -> list[Frame]:
        recent = list(self._recent)
        return [
            Frame(self.capture.to_jpeg(recent[i][1]), round(self._frame_at - recent[i][0], 3))
            for i in pick_motion([t for t, _ in recent], self._frame_at, count)
        ]

    def act(self, actions: list[Action]) -> ActReport:
        self.capture.ensure_focus()
        hits = HitDetector()
        report = self.pad.perform_all(actions, self._log_action, watch=lambda: self._watch(hits))
        self._frame = None
        if self.campaign is None:
            # Estus is counted from use_item presses; the HUD number is not read.
            pressed = actions[: report.performed]
            self.estus = max(0, self.estus - sum(a.type.value == "use_item" for a in pressed))
        return report

    def elapse(self, seconds: float) -> None:
        pass  # the game runs in real time on its own

    def now(self) -> float:
        return time.monotonic()

    def _log_action(self, index: int, action: Action, started: float, ended: float) -> None:
        # Memory reads take microseconds. A screen capture here would delay the
        # next action, so without memory values only the timing is logged.
        data = {"index": index, **action.to_dict(), "took_s": round(ended - started, 3)}
        if self.memory:
            data |= {k: self.memory.read(k) for k in self.memory.available()}
        self._events.append(GameEvent("action", started, data))

    def drain_events(self) -> list[GameEvent]:
        events, self._events = self._events, []
        return events

    def describe(self) -> dict[str, Any]:
        # Folder paths can contain the player's name.
        return {k: v for k, v in self.cfg.items() if k not in {"save_dir", "checkpoints_dir"}}

    def close(self) -> None:
        try:
            if not self.at_title:
                # After Ctrl+C the terminal has focus. The game must be back at
                # the title screen before the save is restored, or it will save
                # over it.
                self.capture.focus()
                time.sleep(0.5)
                self._quit_to_title()
        except Exception as exc:
            log.warning("could not return the game to the title screen: %s", exc)
        finally:
            # A game that has exited cannot save over the restored file.
            if self.launched and not game.close(
                self.cfg["window_title"], self.cfg.get("window_class") or ""
            ):
                log.warning("the game did not close, so it may save over your restored save")
            if self._saves is not None:
                self._saves.restore()
            self.capture.close()
            closer = getattr(self._raw_pad, "close", None)
            if callable(closer):
                closer()
