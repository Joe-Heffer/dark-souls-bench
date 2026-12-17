"""Swapping checkpoint saves in and out of the game's save folder.

The player's own save is backed up once and restored on close, so running
the benchmark does not lose anyone's progress.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

SAVE_NAME = "DRAKS0005.sl2"


def default_save_dir() -> Path | None:
    """Find `Documents/NBGI/DARK SOULS REMASTERED/<id>/` if there is exactly one."""
    root = (
        Path(os.environ.get("USERPROFILE", Path.home()))
        / "Documents"
        / "NBGI"
        / "DARK SOULS REMASTERED"
    )
    if not root.is_dir():
        return None
    candidates = [p for p in root.iterdir() if (p / SAVE_NAME).exists()]
    return candidates[0] if len(candidates) == 1 else None


class SaveManager:
    def __init__(self, save_dir: str | Path, checkpoints_dir: str | Path):
        self.save_dir = Path(save_dir)
        self.checkpoints_dir = Path(checkpoints_dir)
        self.target = self.save_dir / SAVE_NAME
        self.backup = self.save_dir / (SAVE_NAME + ".dsbench-backup")
        if not self.save_dir.is_dir():
            raise FileNotFoundError(f"save folder not found: {self.save_dir}")
        if self.target.exists() and not self.backup.exists():
            shutil.copy2(self.target, self.backup)

    def checkpoint_path(self, save_file: str) -> Path:
        path = self.checkpoints_dir / save_file
        if not path.exists():
            raise FileNotFoundError(
                f"checkpoint save {path} missing; see saves/README.md for how to make it"
            )
        return path

    def install(self, save_file: str) -> None:
        shutil.copy2(self.checkpoint_path(save_file), self.target)

    def restore(self) -> None:
        if self.backup.exists():
            shutil.copy2(self.backup, self.target)
            self.backup.unlink()
