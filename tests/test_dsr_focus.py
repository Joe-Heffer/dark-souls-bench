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
from dsbench.backends.dsr import linux
from dsbench.backends.dsr.backend import DSRBackend
from dsbench.backends.dsr.capture import WindowCapture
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
    for module in (linux, capture_mod, backend_mod):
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


class RecordingPad:
    def __init__(self, desktop: Desktop) -> None:
        self.desktop = desktop
        self.focused_at_press: list[bool] = []

    def press(self, button: str) -> None:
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
