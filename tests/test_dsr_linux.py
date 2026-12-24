"""Tests for the Linux and campaign pieces of the real-game backend (no game needed)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dsbench.backends.dsr.backend import CampaignTracker
from dsbench.backends.dsr.gamepad import GamepadController
from dsbench.backends.dsr.linux import (
    APP_ID,
    PREFIX_SAVE_PATH,
    STICK_MAX,
    UInputPad,
    parse_library_paths,
    pick_window,
    proton_save_roots,
    stick_axes,
    trigger_value,
    window_geometry,
)
from dsbench.backends.dsr.pixels import PixelReading
from dsbench.backends.dsr.saves import SAVE_NAME, SaveManager, _single_save_dir
from dsbench.types import Action

# -- windows -------------------------------------------------------------------------

CLIENTS = [
    {"title": "Terminal", "class": "Alacritty", "at": [0, 0], "size": [800, 600]},
    {
        "title": "DARK SOULS™: REMASTERED",
        "class": "steam_app_570940",
        "at": [10, 20],
        "size": [1920, 1080],
        "address": "0xabc",
    },
]


def test_pick_window_by_title_then_class():
    assert pick_window(CLIENTS, "DARK SOULS™: REMASTERED")["address"] == "0xabc"
    assert pick_window(CLIENTS, "renamed title")["address"] == "0xabc"
    with pytest.raises(RuntimeError, match="not found"):
        pick_window(CLIENTS[:1], "DARK SOULS™: REMASTERED")


def test_pick_window_skips_unmapped():
    hidden = [dict(CLIENTS[1], mapped=False)]
    with pytest.raises(RuntimeError):
        pick_window(hidden, "DARK SOULS™: REMASTERED")


def test_window_waits_for_game_to_start(monkeypatch: pytest.MonkeyPatch):
    import json

    from dsbench.backends.dsr import linux

    replies = iter([json.dumps(CLIENTS[:1]), json.dumps(CLIENTS)])
    monkeypatch.setattr(linux, "_run", lambda args, **_: next(replies))
    monkeypatch.setattr(linux.time, "sleep", lambda s: None)
    assert linux.HyprlandWindow("DARK SOULS™: REMASTERED", wait_s=60).client["address"] == "0xabc"


def test_window_gives_up_without_wait(monkeypatch: pytest.MonkeyPatch):
    import json

    from dsbench.backends.dsr import linux

    monkeypatch.setattr(linux, "_run", lambda args, **_: json.dumps(CLIENTS[:1]))
    with pytest.raises(RuntimeError, match="not found"):
        linux.HyprlandWindow("DARK SOULS™: REMASTERED")


def test_window_geometry():
    assert window_geometry(CLIENTS[1]) == (10, 20, 1920, 1080)


# -- save folder ---------------------------------------------------------------------

VDF = """
"libraryfolders"
{
	"0"
	{
		"path"		"/home/u/.local/share/Steam"
		"label"		""
	}
	"1"
	{
		"path"		"/mnt/data/SteamLibrary"
	}
}
"""


def test_parse_library_paths():
    assert parse_library_paths(VDF) == [
        Path("/home/u/.local/share/Steam"),
        Path("/mnt/data/SteamLibrary"),
    ]


def test_proton_save_roots_finds_prefix_in_other_library(tmp_path: Path):
    steam = tmp_path / ".local" / "share" / "Steam"
    (steam / "steamapps").mkdir(parents=True)
    lib = tmp_path / "games"
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders" {{ "1" {{ "path" "{lib}" }} }}\n'.replace("{ ", "{\n").replace(
            " }", "\n}"
        ),
        encoding="utf-8",
    )
    saves = lib / "steamapps" / "compatdata" / APP_ID / PREFIX_SAVE_PATH
    (saves / "12345").mkdir(parents=True)
    (saves / "12345" / SAVE_NAME).write_bytes(b"save")
    roots = proton_save_roots(tmp_path)
    assert roots == [saves]
    assert _single_save_dir(roots) == saves / "12345"


def test_single_save_dir_needs_exactly_one(tmp_path: Path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / SAVE_NAME).write_bytes(b"x")
    assert _single_save_dir([tmp_path]) is None
    assert _single_save_dir([tmp_path / "missing"]) is None


def test_clear_backs_up_then_restore_brings_it_back(tmp_path: Path):
    save_dir = tmp_path / "save"
    save_dir.mkdir()
    (save_dir / SAVE_NAME).write_bytes(b"mine")
    mgr = SaveManager(save_dir, tmp_path)
    mgr.clear()
    assert not (save_dir / SAVE_NAME).exists()
    (save_dir / SAVE_NAME).write_bytes(b"new game")
    mgr.clear()  # a second clear must not overwrite the backup
    mgr.restore()
    assert (save_dir / SAVE_NAME).read_bytes() == b"mine"


# -- gamepad -------------------------------------------------------------------------


class FakeDevice:
    def __init__(self):
        self.events: list[tuple] = []
        self.closed = False

    def write(self, etype, code, value):
        self.events.append((etype, code, value))

    def syn(self):
        self.events.append(("syn",))

    def close(self):
        self.closed = True


CODE_NAMES = [
    "BTN_SOUTH",
    "BTN_EAST",
    "BTN_NORTH",
    "BTN_WEST",
    "BTN_TL",
    "BTN_TR",
    "BTN_THUMBL",
    "BTN_THUMBR",
    "BTN_START",
    "BTN_SELECT",
    "ABS_X",
    "ABS_Y",
    "ABS_RX",
    "ABS_RY",
    "ABS_Z",
    "ABS_RZ",
    "ABS_HAT0X",
    "ABS_HAT0Y",
]
ECODES = SimpleNamespace(EV_KEY="KEY", EV_ABS="ABS", **{n: n for n in CODE_NAMES})


def test_stick_and_trigger_values():
    assert stick_axes(0.0, 1.0) == (0, -STICK_MAX)  # up is negative Y on Linux
    assert stick_axes(2.0, -2.0) == (STICK_MAX, STICK_MAX)
    assert trigger_value(1.0) == 255
    assert trigger_value(-1) == 0


def test_uinput_pad_writes_events():
    dev = FakeDevice()
    pad = UInputPad(device=dev, ecodes=ECODES)
    pad.press("A")
    pad.release("A")
    pad.press("DPAD_LEFT")
    pad.release("DPAD_LEFT")
    pad.trigger("RT", 1.0)
    pad.left_stick(1.0, 0.0)
    pad.right_stick(0.0, -1.0)
    assert dev.events[:2] == [("KEY", "BTN_SOUTH", 1), ("syn",)]
    assert ("ABS", "ABS_HAT0X", -1) in dev.events
    assert ("ABS", "ABS_HAT0X", 0) in dev.events
    assert ("ABS", "ABS_RZ", 255) in dev.events
    assert ("ABS", "ABS_X", STICK_MAX) in dev.events
    assert ("ABS", "ABS_RY", STICK_MAX) in dev.events
    dev.events.clear()
    pad.reset()
    assert ("KEY", "BTN_START", 0) in dev.events
    assert dev.events[-1] == ("syn",)
    pad.close()
    assert dev.closed


def test_controller_campaign_actions():
    dev = FakeDevice()
    slept: list[float] = []
    c = GamepadController(UInputPad(device=dev, ecodes=ECODES), sleep=slept.append)
    c.perform(Action.make("interact"))
    assert ("KEY", "BTN_SOUTH", 1) in dev.events
    dev.events.clear()
    c.perform(Action.make("sprint", "forward", 1000))
    assert ("ABS", "ABS_Y", -STICK_MAX) in dev.events
    assert ("KEY", "BTN_EAST", 1) in dev.events  # sprint holds B
    assert sum(slept[-2:]) == pytest.approx(1.0)
    dev.events.clear()
    c.perform(Action.make("dpad", "back"))
    assert ("ABS", "ABS_HAT0Y", 1) in dev.events
    dev.events.clear()
    c.perform(Action.make("open_menu"))
    c.perform(Action.make("menu_back"))
    assert ("KEY", "BTN_START", 1) in dev.events
    assert ("KEY", "BTN_EAST", 1) in dev.events


# -- campaign tracker ----------------------------------------------------------------


def reading(hp=1.0, boss=0.0, died=False, won=False):
    return PixelReading(hp, 1.0, boss, died, won)


def test_tracker_counts_kill_by_banner_after_low_boss_bar():
    t = CampaignTracker(cooldown_s=10)
    assert t.update(reading(boss=0.5), 0) == []
    assert t.update(reading(boss=0.1), 5) == []
    assert t.update(reading(won=True), 6) == ["boss_defeated"]
    assert t.update(reading(won=True), 7) == []  # same banner, counted once
    assert t.kills == 1


def test_tracker_ignores_gold_banner_without_a_boss():
    t = CampaignTracker()
    assert t.update(reading(won=True), 0) == []  # "BONFIRE LIT" looks similar
    t.update(reading(boss=0.9), 1)
    assert t.update(reading(won=True), 2) == []  # boss was nowhere near dead
    assert t.update(reading(won=True), 100) == []  # too long ago
    assert t.kills == 0


def test_tracker_counts_kill_when_bar_empties_and_goes():
    t = CampaignTracker(bar_gone_frames=2)
    t.update(reading(boss=0.9), 0)
    t.update(reading(boss=0.05), 0)
    assert t.update(reading(), 1) == []
    assert t.update(reading(), 2) == ["boss_defeated"]


def test_tracker_counts_each_death_once_and_resets_the_fight():
    t = CampaignTracker(cooldown_s=10)
    t.update(reading(boss=0.05), 0)
    assert t.update(reading(hp=0, died=True), 1) == ["died"]
    assert t.update(reading(hp=0, died=True), 2) == []
    assert t.update(reading(), 3) == []
    assert t.update(reading(), 4) == []  # bar gone after death is not a kill
    assert t.update(reading(hp=0, died=True), 30) == ["died"]
    assert (t.kills, t.deaths) == (0, 2)


def test_tracker_ignores_a_sliver_that_was_never_a_full_bar():
    t = CampaignTracker(bar_gone_frames=2)
    t.update(reading(boss=0.05), 0)
    t.update(reading(boss=0.05), 3)
    assert t.update(reading(), 4) == []
    assert t.update(reading(), 5) == []
    assert t.update(reading(won=True), 6) == []
    assert not t.boss_reached
