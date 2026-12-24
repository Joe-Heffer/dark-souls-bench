"""Swapping checkpoint saves in and out of the game's save folder.

The player's own save is backed up once and restored on close, so running
the benchmark does not lose anyone's progress.
"""

from __future__ import annotations

import os
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

SAVE_NAME = "DRAKS0005.sl2"
KEEP_RESTORED = 10  # old backups kept after they are restored


def _single_save_dir(roots: list[Path]) -> Path | None:
    candidates = [
        p for root in roots if root.is_dir() for p in root.iterdir() if (p / SAVE_NAME).exists()
    ]
    return candidates[0] if len(candidates) == 1 else None


def save_roots() -> list[Path]:
    """`NBGI/DARK SOULS REMASTERED` folders to search on this platform."""
    if sys.platform == "linux":
        from .linux import proton_save_roots

        return proton_save_roots()
    return [
        Path(os.environ.get("USERPROFILE", Path.home()))
        / "Documents"
        / "NBGI"
        / "DARK SOULS REMASTERED"
    ]


def default_save_dir() -> Path | None:
    """Find `NBGI/DARK SOULS REMASTERED/<id>/` if there is exactly one with a save.

    On Windows this is under Documents; on Linux it is inside the game's
    Proton prefix.
    """
    return _single_save_dir(save_roots())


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

    def checkpoint_file(self, save_file: str) -> Path:
        return self.checkpoints_dir / save_file

    def checkpoint_path(self, save_file: str) -> Path:
        path = self.checkpoint_file(save_file)
        if not path.exists():
            raise FileNotFoundError(
                f"checkpoint save {path} missing; see saves/README.md for how to make it"
            )
        return path

    def install(self, save_file: str) -> None:
        shutil.copy2(self.checkpoint_path(save_file), self.target)

    def clear(self) -> None:
        """Move the save out of the way (it is backed up) so New Game uses slot 1."""
        if self.target.exists():
            if not self.backup.exists():
                shutil.copy2(self.target, self.backup)
            self.target.unlink()

    def restore(self) -> None:
        """Put the player's save back, keeping the backup under a dated name.

        A game that is still running can save over the restored file, so the
        backup must outlive the run.
        """
        if not self.backup.exists():
            return
        shutil.copy2(self.backup, self.target)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        self.backup.replace(self.save_dir / f"{SAVE_NAME}.dsbench-restored-{stamp}")
        for old in sorted(self.save_dir.glob(f"{SAVE_NAME}.dsbench-restored-*"))[:-KEEP_RESTORED]:
            old.unlink()
