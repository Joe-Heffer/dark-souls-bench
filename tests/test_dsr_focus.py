"""Tests for keeping the real game focused and other windows out of captures."""

from __future__ import annotations

import io
import json
import logging
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from dsbench.backends.dsr import backend as backend_mod
from dsbench.backends.dsr import capture as capture_mod
from dsbench.backends.dsr import game as game_mod
from dsbench.backends.dsr import gamepad, linux
from dsbench.backends.dsr.backend import DSRBackend
from dsbench.backends.dsr.capture import WindowCapture
from dsbench.backends.dsr.pixels import PixelReading
from dsbench.backends.dsr.saves import SAVE_NAME
from dsbench.types import Action

GAME = {
    "title": "DARK SOULS™: REMASTERED",
    "class": "steam_app_570940",
    "at": [0, 0],
    "size": [64, 36],
    "address": "0xgame",
    "stableId": "18000123",
}


class Desktop:
    """A fake `hyprctl` and `grim`, and a clock that only moves when slept on."""

    def __init__(self) -> None:
        self.active: str | None = "0xgame"
        self.can_focus = True
        self.window_capture = True
        self.game_open = True
        self.lose_focus_during_grab = False
        self.focus_calls: list[float] = []
        self.grabs: list[str] = []
        self.time = 0.0

    def run(self, args: list[str], *, binary: bool = False):
        if args[:2] == ["hyprctl", "clients"]:
            return json.dumps([GAME] if self.game_open else [])
        if args[:2] == ["hyprctl", "activewindow"]:
            return json.dumps({"address": self.active} if self.active else {})
        if args[:2] == ["hyprctl", "dispatch"]:
            if "close" in args[2]:
                self.game_open = False
                return "ok"
            self.focus_calls.append(self.time)
            if self.can_focus:
                self.active = "0xgame"
            return "ok"
        assert args[0] == "grim"
        if args[1] == "-T" and not self.window_capture:
            raise subprocess.CalledProcessError(1, args)
        self.grabs.append(args[1])
        if self.lose_focus_during_grab:
            self.lose_focus_during_grab = False
            self.active = "0xterminal"
        buf = io.BytesIO()
        Image.new("RGB", (64, 36)).save(buf, format="PPM")
        return buf.getvalue()

    def sleep(self, seconds: float) -> None:
        self.time += seconds


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch) -> Desktop:
    d = Desktop()
    clock = SimpleNamespace(monotonic=lambda: d.time, sleep=d.sleep)
    monkeypatch.setattr(linux, "_run", d.run)
    for module in (linux, capture_mod, backend_mod, gamepad):
        monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(capture_mod.sys, "platform", "linux")
    return d


def make_capture(**kw) -> WindowCapture:
    return WindowCapture(GAME["title"], 64, 36, guard_focus=True, **kw)


def test_window_capture_does_not_need_focus(desktop: Desktop):
    desktop.active = "0xterminal"
    make_capture().grab()
    assert desktop.grabs == ["-T"]
    assert desktop.focus_calls == []


def test_screen_area_is_only_captured_with_focus(desktop: Desktop):
    desktop.window_capture = False
    desktop.active = "0xterminal"
    make_capture(refocus_after_s=5).grab()
    assert desktop.grabs == ["-g"]
    assert desktop.focus_calls[0] >= 5  # time to stop the run first


def test_capture_is_discarded_if_focus_is_lost_meanwhile(desktop: Desktop):
    desktop.window_capture = False
    desktop.lose_focus_during_grab = True
    make_capture().grab()
    assert desktop.grabs == ["-g", "-g"]


def test_no_capture_when_focus_cannot_be_regained(desktop: Desktop):
    desktop.window_capture = False
    desktop.can_focus = False
    desktop.active = None  # an empty workspace
    with pytest.raises(RuntimeError, match="did not get focus"):
        make_capture(focus_timeout_s=10).grab()
    assert desktop.grabs == []


def test_closed_game_is_an_error_not_a_fallback(desktop: Desktop):
    cap = make_capture()
    desktop.game_open = False
    with pytest.raises(RuntimeError, match="not found"):
        cap.grab()
    assert desktop.grabs == []


def test_one_failed_window_capture_does_not_end_window_capture(desktop: Desktop):
    cap = make_capture()
    desktop.window_capture = False  # the window is still opening
    cap.grab()
    desktop.window_capture = True
    cap.grab()
    assert desktop.grabs == ["-g", "-T"]


class RecordingPad:
    def __init__(self, desktop: Desktop) -> None:
        self.desktop = desktop
        self.focused_at_press: list[bool] = []
        self.buttons: list[str] = []

    def press(self, button: str) -> None:
        self.buttons.append(button)
        self.focused_at_press.append(self.desktop.active == "0xgame")

    def __getattr__(self, name: str):
        return lambda *a: None


@pytest.fixture
def dsr(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> tuple[DSRBackend, RecordingPad]:
    monkeypatch.setattr(backend_mod.sys, "platform", "linux")
    pad = RecordingPad(desktop)
    b = DSRBackend(pad=pad, manual_start=lambda: None)
    b.pad.sleep = desktop.sleep
    monkeypatch.setattr(b, "_save_dir", lambda: None)
    return b, pad


def test_backend_refocuses_before_acting(desktop: Desktop, dsr):
    b, pad = dsr
    desktop.active = "0xterminal"
    b.act([Action.make("light_attack")])
    assert pad.focused_at_press == [True]


def test_backend_refocuses_before_quitting_to_title(desktop: Desktop, dsr):
    b, pad = dsr
    b.start_new_game()
    desktop.active = "0xterminal"  # where Ctrl+C was pressed
    b.close()
    assert pad.focused_at_press
    assert all(pad.focused_at_press)


def _title_after(monkeypatch: pytest.MonkeyPatch, pad: RecordingPad, presses: int) -> None:
    """Show the title screen once this many buttons have been pressed."""
    monkeypatch.setattr(backend_mod, "is_title_screen", lambda img: len(pad.buttons) >= presses)


def test_quit_presses_the_menu_sequence_and_checks_the_title(dsr, monkeypatch):
    b, pad = dsr
    _title_after(monkeypatch, pad, 11)
    b._quit_to_title()
    quit_menu = ["START", "DPAD_LEFT", "A", "DPAD_UP", "A", "DPAD_LEFT", "A"]
    assert pad.buttons == ["B"] * 4 + quit_menu
    assert b.at_title


def test_quit_tries_again_then_gives_up(dsr, monkeypatch):
    b, pad = dsr
    _title_after(monkeypatch, pad, 22)
    b._quit_to_title()
    assert len(pad.buttons) == 22
    _title_after(monkeypatch, pad, 10_000)
    b.at_title = False
    with pytest.raises(RuntimeError, match="title screen did not appear"):
        b._quit_to_title()
    assert not b.at_title


def test_entering_the_game_presses_a_until_the_health_bar_shows(dsr, monkeypatch):
    b, pad = dsr
    monkeypatch.setattr(
        backend_mod, "read_pixels", lambda img, cfg: _hp(1.0 if len(pad.buttons) >= 5 else 0.0)
    )
    b._enter_game()
    assert pad.buttons == ["A"] * 5


def test_entering_the_game_gives_up_without_a_health_bar(dsr, monkeypatch):
    b, _ = dsr
    _readings(monkeypatch, _hp(0.0))
    with pytest.raises(RuntimeError, match="did not load"):
        b._enter_game()


def test_campaign_starts_from_its_save(dsr, monkeypatch, tmp_path):
    b, _ = dsr
    game_dir, checkpoints = tmp_path / "game", tmp_path / "saves"
    game_dir.mkdir()
    checkpoints.mkdir()
    (game_dir / SAVE_NAME).write_bytes(b"mine")
    (checkpoints / "new_game.sl2").write_bytes(b"fresh")
    monkeypatch.setattr(b, "_save_dir", lambda: game_dir)
    b.cfg["checkpoints_dir"] = str(checkpoints)
    b.manual_start = lambda: pytest.fail("asked for a person")
    _readings(monkeypatch, _hp(1.0))
    b.start_new_game()
    assert (game_dir / SAVE_NAME).read_bytes() == b"fresh"
    b.close()
    assert (game_dir / SAVE_NAME).read_bytes() == b"mine"


def test_launched_game_is_closed_before_the_save_is_restored(desktop: Desktop, dsr, monkeypatch):
    b, _ = dsr
    b.launched = True
    monkeypatch.setattr(game_mod, "time", backend_mod.time)
    monkeypatch.setattr(game_mod.close, "__defaults__", (30.0, lambda title: desktop.game_open))
    open_at_restore: list[bool] = []
    b._saves = SimpleNamespace(restore=lambda: open_at_restore.append(desktop.game_open))
    b.close()
    assert open_at_restore == [False]


def test_close_waits_for_the_process_not_just_the_window(desktop: Desktop, monkeypatch):
    monkeypatch.setattr(game_mod, "time", backend_mod.time)
    monkeypatch.setattr(game_mod.sys, "platform", "linux")
    assert game_mod.close(GAME["title"], GAME["class"], running=lambda t: desktop.time < 3)
    assert not desktop.game_open
    assert not game_mod.close(GAME["title"], GAME["class"], 5, running=lambda t: True)


def test_running_game_is_found_by_its_command_line(monkeypatch, tmp_path):
    monkeypatch.setattr(game_mod.sys, "platform", "linux")
    (tmp_path / "10").mkdir()
    (tmp_path / "10" / "cmdline").write_bytes(b"grep\0DarkSoulsRemastered.exe.log\0")
    assert not game_mod.is_running("", proc=tmp_path)
    (tmp_path / "11").mkdir()
    (tmp_path / "11" / "cmdline").write_bytes(b"S:\\DARK SOULS\\DarkSoulsRemastered.exe\0")
    assert game_mod.is_running("", proc=tmp_path)


def test_close_restores_the_save_even_if_the_game_has_gone(desktop: Desktop, dsr):
    b, _ = dsr
    b.at_title = False
    restored: list[bool] = []
    b._saves = SimpleNamespace(restore=lambda: restored.append(True))
    desktop.game_open = False
    b.close()
    assert restored == [True]


def test_campaign_warns_without_a_hud(dsr, caplog: pytest.LogCaptureFixture):
    b, _ = dsr
    with caplog.at_level(logging.WARNING):
        b.start_new_game()
    assert "turn the HUD on" in caplog.text


def test_warns_if_the_game_started_before_the_pad(
    desktop: Desktop, dsr, caplog: pytest.LogCaptureFixture
):
    b, _ = dsr
    desktop.game_open = False
    b._warn_if_running()
    assert not caplog.records
    desktop.game_open = True
    b._warn_if_running()
    assert "already running" in caplog.text


def _readings(monkeypatch: pytest.MonkeyPatch, *readings: PixelReading) -> None:
    """Make the backend read these from the screen in turn, repeating the last."""
    left = list(readings)
    monkeypatch.setattr(
        backend_mod, "read_pixels", lambda img, cfg: left.pop(0) if len(left) > 1 else left[0]
    )


def _hp(hp: float, *, died: bool = False, won: bool = False) -> PixelReading:
    return PixelReading(hp, 1.0, 0.5, died, won)


MOVES = [Action.make("move", "forward", 1500)] * 4


def test_big_hit_drops_the_remaining_actions(desktop: Desktop, dsr, monkeypatch):
    b, _ = dsr
    _readings(monkeypatch, _hp(0.9), _hp(0.9), _hp(0.5))
    report = b.act(MOVES)
    assert (report.performed, report.interrupted) == (1, "hit")
    assert desktop.time == pytest.approx(0.8)


def test_one_bad_reading_is_not_a_hit(desktop: Desktop, dsr, monkeypatch):
    b, _ = dsr
    _readings(monkeypatch, _hp(0.9), _hp(0.0), _hp(0.9))
    report = b.act(MOVES)
    assert (report.performed, report.interrupted) == (4, None)
    assert desktop.time == pytest.approx(6.0)  # watching does not stretch the actions


@pytest.mark.parametrize(
    ("banner", "reason"),
    [(_hp(0.0, died=True), "died"), (_hp(0.9, won=True), "boss_defeated")],
)
def test_banner_stops_actions_and_is_remembered(dsr, monkeypatch, banner, reason):
    b, _ = dsr
    _readings(monkeypatch, _hp(0.9), banner, _hp(0.9))
    assert b.act(MOVES).interrupted == reason
    state = b.read_state()  # the banner has gone by now
    assert state.player_dead == (reason == "died")
    assert state.boss_defeated == (reason == "boss_defeated")


def test_estus_only_counts_drinks_that_were_started(dsr, monkeypatch):
    b, _ = dsr
    b.estus = 5
    _readings(monkeypatch, _hp(0.9), _hp(0.5))
    b.act([*MOVES, Action.make("use_item")])
    assert b.estus == 5


def test_motion_frames_come_from_just_before_the_screenshot(dsr, monkeypatch):
    b, _ = dsr
    _readings(monkeypatch, _hp(0.9))
    assert b.observe()
    assert b.motion_frames(2) == []
    b.act(MOVES[:1])
    b.read_state()
    assert b.observe()
    ages = [f.age_s for f in b.motion_frames(2)]
    assert len(ages) == 2
    assert ages == sorted(ages, reverse=True)
    assert all(0.15 <= a <= 0.8 for a in ages)


def test_watching_does_not_wait_for_focus(desktop: Desktop, dsr, monkeypatch):
    b, _ = dsr
    desktop.window_capture = False
    monkeypatch.setattr(b.capture, "ensure_focus", lambda: None)
    desktop.active = "0xterminal"
    b.act(MOVES[:1])
    assert desktop.time == pytest.approx(1.5)
    assert desktop.grabs == []
