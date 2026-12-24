"""Tests for the real-game backend pieces that do not need Windows."""

import pytest
from PIL import Image, ImageDraw

from dsbench.backends.dsr.backend import FightTracker, load_config
from dsbench.backends.dsr.gamepad import GamepadController
from dsbench.backends.dsr.pixels import PixelConfig, PixelReading, is_title_screen, read_pixels
from dsbench.backends.dsr.saves import KEEP_RESTORED, SAVE_NAME, SaveManager
from dsbench.types import Action


class FakePad:
    def __init__(self):
        self.events = []

    def press(self, b):
        self.events.append(("press", b))

    def release(self, b):
        self.events.append(("release", b))

    def trigger(self, n, v):
        self.events.append(("trigger", n, v))

    def left_stick(self, x, y):
        self.events.append(("ls", round(x, 2), round(y, 2)))

    def right_stick(self, x, y):
        self.events.append(("rs", round(x, 2), round(y, 2)))

    def reset(self):
        self.events.append(("reset",))


def controller():
    slept = []
    pad = FakePad()
    return GamepadController(pad, sleep=slept.append), pad, slept


def test_roll_back_points_stick_then_taps_b():
    c, pad, _ = controller()
    c.perform(Action.make("roll", "back"))
    assert pad.events[:3] == [("ls", 0.0, -1.0), ("press", "B"), ("release", "B")]


def test_held_and_trigger_actions():
    c, pad, slept = controller()
    c.perform_all(
        [
            Action.make("block", "none", 800),
            Action.make("heavy_attack"),
            Action.make("parry"),
            Action.make("move", "forward_left", 400),
        ]
    )
    assert ("press", "LB") in pad.events
    assert 0.8 in slept
    assert ("trigger", "RT", 1.0) in pad.events
    assert ("trigger", "RT", 0.0) in pad.events
    assert ("trigger", "LT", 1.0) in pad.events
    assert ("ls", -0.71, 0.71) in pad.events
    assert pad.events[-1] == ("reset",)


def test_pixel_bars_and_banners():
    cfg = PixelConfig.from_dict(load_config()["pixels"])
    w, h = 1024, 576
    img = Image.new("RGB", (w, h), (10, 10, 10))
    d = ImageDraw.Draw(img)

    def fill(region, frac, colour):
        x0, y0, x1, y1 = region
        d.rectangle([x0 * w, y0 * h, x0 * w + (x1 - x0) * w * frac, y1 * h], fill=colour)

    fill(cfg.player_hp, 0.5, (180, 20, 20))
    fill(cfg.player_stamina, 0.75, (30, 160, 30))
    fill(cfg.boss_hp, 0.25, (160, 15, 15))
    r = read_pixels(img, cfg)
    assert abs(r.player_hp - 0.5) < 0.03
    assert abs(r.player_stamina - 0.75) < 0.03
    assert abs(r.boss_hp - 0.25) < 0.03
    assert not r.death_banner
    assert not r.victory_banner

    fill(cfg.death_banner, 0.3, (170, 20, 20))
    assert not read_pixels(img, cfg).death_banner  # health left, so it is scenery

    fill(cfg.player_hp, 1.0, (10, 10, 10))
    assert read_pixels(img, cfg).death_banner


@pytest.mark.parametrize(
    "boxes",
    [
        [(0.24, 0.80, 0.60, 0.92)],  # red all round the bar
        [(0.24, 0.857, 0.26, 0.866), (0.60, 0.857, 0.62, 0.866)],  # two separate patches
    ],
)
def test_red_scenery_is_not_a_boss_bar(boxes):
    cfg = PixelConfig.from_dict(load_config()["pixels"])
    w, h = 1024, 576
    img = Image.new("RGB", (w, h), (10, 10, 10))
    for x0, y0, x1, y1 in boxes:
        ImageDraw.Draw(img).rectangle([x0 * w, y0 * h, x1 * w, y1 * h], fill=(160, 15, 15))
    assert read_pixels(img, cfg).boss_hp == 0.0


def test_fight_tracker_win_by_bar_disappearing():
    t = FightTracker(bar_gone_frames=2)
    t.update(PixelReading(0.8, 1.0, 0.9, False, False))
    t.update(PixelReading(0.8, 1.0, 0.05, False, False))
    assert not t.won
    t.update(PixelReading(0.8, 1.0, 0.0, False, False))
    t.update(PixelReading(0.8, 1.0, 0.0, False, False))
    assert t.won
    assert not t.dead


def test_fight_tracker_death():
    t = FightTracker()
    t.update(PixelReading(0.3, 1.0, 0.5, False, False))
    t.update(PixelReading(0.0, 0.0, 0.5, False, False))
    t.update(PixelReading(0.0, 0.0, 0.5, False, False))
    assert t.dead
    assert not t.won


def test_save_manager_backs_up_and_restores(tmp_path):
    game = tmp_path / "game"
    ckpts = tmp_path / "ckpts"
    game.mkdir()
    ckpts.mkdir()
    (game / SAVE_NAME).write_bytes(b"players own save")
    (ckpts / "boss.sl2").write_bytes(b"checkpoint")
    m = SaveManager(game, ckpts)
    m.install("boss.sl2")
    assert (game / SAVE_NAME).read_bytes() == b"checkpoint"
    # a second manager (e.g. after a crash) must not overwrite the original backup
    SaveManager(game, ckpts)
    m.restore()
    assert (game / SAVE_NAME).read_bytes() == b"players own save"
    assert not m.backup.exists()


def test_restored_backup_is_kept_in_case_the_game_saves_over_it(tmp_path):
    (tmp_path / SAVE_NAME).write_bytes(b"mine")
    m = SaveManager(tmp_path, tmp_path)
    m.clear()
    m.restore()
    (tmp_path / SAVE_NAME).write_bytes(b"autosave from a game still running")
    kept = list(tmp_path.glob(f"{SAVE_NAME}.dsbench-restored-*"))
    assert [p.read_bytes() for p in kept] == [b"mine"]


def test_old_restored_backups_are_pruned(tmp_path):
    for i in range(KEEP_RESTORED + 3):
        (tmp_path / SAVE_NAME).write_bytes(str(i).encode())
        SaveManager(tmp_path, tmp_path).restore()
    kept = sorted(tmp_path.glob(f"{SAVE_NAME}.dsbench-restored-*"))
    assert len(kept) == KEEP_RESTORED
    assert kept[-1].read_bytes() == str(KEEP_RESTORED + 2).encode()


def test_red_that_does_not_start_at_the_left_is_not_a_bar():
    cfg = PixelConfig.from_dict(load_config()["pixels"])
    w, h = 1024, 576
    img = Image.new("RGB", (w, h), (10, 10, 10))
    x0, y0, x1, y1 = cfg.boss_hp
    # A glowing message on the ground, crossing the right half of the region.
    mid = (x0 + x1) / 2
    ImageDraw.Draw(img).rectangle([mid * w, y0 * h, x1 * w, y1 * h], fill=(230, 60, 10))
    assert read_pixels(img, cfg).boss_hp == 0.0


def test_dim_hud_bars_are_read():
    cfg = PixelConfig.from_dict(load_config()["pixels"])
    w, h = 1024, 576
    img = Image.new("RGB", (w, h), (10, 8, 5))
    d = ImageDraw.Draw(img)
    # Colours sampled from the real HUD in a dark area.
    for (x0, y0, x1, y1), colour in (
        (cfg.player_hp, (58, 9, 9)),
        (cfg.player_stamina, (30, 52, 38)),
    ):
        d.rectangle([x0 * w, y0 * h, (x0 + (x1 - x0) / 2) * w, y1 * h], fill=colour)
    r = read_pixels(img, cfg)
    assert abs(r.player_hp - 0.5) < 0.03
    assert abs(r.player_stamina - 0.5) < 0.03


def test_title_screen_is_a_white_logo_on_black():
    img = Image.new("RGB", (1024, 576))
    assert not is_title_screen(img)  # a loading screen
    d = ImageDraw.Draw(img)
    d.rectangle([92, 220, 340, 310], fill="white")
    assert is_title_screen(img)
    assert not is_title_screen(Image.new("RGB", (1024, 576), "white"))
