"""`dsbench game`: short answers about the real game, for people and coding agents."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from . import game
from .backend import REPO_ROOT, load_config
from .capture import WindowCapture
from .pixels import PixelConfig, is_title_screen, read_pixels
from .saves import SAVE_NAME, default_save_dir


def _checkpoints_dir(cfg: dict[str, Any]) -> Path:
    return REPO_ROOT / str(cfg["checkpoints_dir"])  # an absolute path replaces the root


def _save_dir(cfg: dict[str, Any]) -> Path | None:
    return Path(cfg["save_dir"]) if cfg.get("save_dir") else default_save_dir()


def _screen(cfg: dict[str, Any]) -> str:
    if not game.is_running(cfg["window_title"]):
        return "game=closed"
    try:
        capture = WindowCapture(
            cfg["window_title"], **cfg["capture"], window_class=cfg.get("window_class")
        )
    except RuntimeError:
        return "game=starting"
    try:
        img = capture.grab()
    finally:
        capture.close()
    if is_title_screen(img):
        return "game=title"
    r = read_pixels(img, PixelConfig.from_dict(cfg["pixels"]))
    if r.player_hp > 0:
        boss = f" boss={r.boss_hp:.0%}" if r.boss_hp > 0 else ""
        return f"game=in_play hp={r.player_hp:.0%} stamina={r.player_stamina:.0%}{boss}"
    return "game=other"  # loading, a menu, a cutscene, or the HUD is off


def status(config: str | None = None) -> str:
    """One line: the screen, whose save is in place, and whether campaigns can start alone."""
    cfg = load_config(config)
    folder = _save_dir(cfg)
    swapped = folder is not None and (folder / f"{SAVE_NAME}.dsbench-backup").exists()
    name = cfg.get("campaign_save")
    ready = name is not None and (_checkpoints_dir(cfg) / name).is_file()
    return (
        f"{_screen(cfg)} save={'benchmark' if swapped else 'player'}"
        f" campaign_save={'yes' if ready else 'no'}"
    )


def keep_save(name: str, config: str | None = None, force: bool = False) -> Path:
    """Copy the game's current save into the checkpoints folder."""
    cfg = load_config(config)
    folder = _save_dir(cfg)
    if folder is None or not (folder / SAVE_NAME).exists():
        raise RuntimeError("could not find the game's save; set save_dir in the config")
    target = _checkpoints_dir(cfg) / f"{Path(name).name.removesuffix('.sl2')}.sl2"
    if target.exists() and not force:
        raise RuntimeError(f"{target} exists; use --force to replace it")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(folder / SAVE_NAME, target)
    return target
