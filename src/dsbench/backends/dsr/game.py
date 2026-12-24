"""Starting and closing the game itself, so that a run needs nobody at the keyboard."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from .linux import APP_ID, HyprlandWindow

log = logging.getLogger(__name__)

EXE = "DarkSoulsRemastered.exe"
STEAM_URL = f"steam://rungameid/{APP_ID}"
CLOSE_TIMEOUT_S = 30.0


def is_running(title: str, proc: Path = Path("/proc")) -> bool:
    """Whether the game, or the Proton processes around it, are still there.

    The window goes before the process does, and the process can still save.
    """
    if sys.platform == "win32":
        from .capture import find_window

        try:
            return bool(find_window(title))
        except RuntimeError:
            return False
    for cmdline in proc.glob("[0-9]*/cmdline"):
        try:
            args = cmdline.read_bytes().split(b"\0")
        except OSError:  # the process has just exited
            continue
        if any(a.endswith(EXE.encode()) for a in args):
            return True
    return False


def launch() -> None:
    """Ask Steam to start the game, without waiting for it."""
    if sys.platform == "win32":
        os.startfile(STEAM_URL)
        return
    opener = shutil.which("xdg-open")
    if opener is None:
        raise RuntimeError("xdg-open not found; launch the game from Steam yourself")
    subprocess.Popen(
        [opener, STEAM_URL],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _request_close(title: str, window_class: str) -> None:
    if sys.platform == "win32":
        import win32con
        import win32gui

        from .capture import find_window

        win32gui.PostMessage(find_window(title), win32con.WM_CLOSE, 0, 0)
    else:
        HyprlandWindow(title, window_class).close()


def close(
    title: str,
    window_class: str,
    timeout_s: float = CLOSE_TIMEOUT_S,
    running: Callable[[str], bool] = is_running,
) -> bool:
    """Close the game's window and wait for it to exit. True once it has gone."""
    if not running(title):
        return True
    try:
        _request_close(title, window_class)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        log.debug("could not close the game window: %s", exc)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not running(title):
            return True
        time.sleep(0.5)
    return False
