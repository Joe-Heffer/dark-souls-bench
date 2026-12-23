"""Capturing the game window."""

from __future__ import annotations

import io
import logging
import sys
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL.Image import Image


log = logging.getLogger(__name__)

FOCUS_POLL_S = 0.25


def find_window(title: str) -> int:
    import win32gui

    hwnd = win32gui.FindWindow(None, title)
    if not hwnd:
        raise RuntimeError(f"game window {title!r} not found; is the game running?")
    return int(hwnd)


def focus_window(hwnd: int) -> None:
    import win32gui

    win32gui.SetForegroundWindow(hwnd)


def client_rect(hwnd: int) -> dict[str, int]:
    """Screen-space rectangle of the window's client area (no title bar)."""
    import win32gui

    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    x, y = win32gui.ClientToScreen(hwnd, (left, top))
    return {"left": x, "top": y, "width": right - left, "height": bottom - top}


class WindowCapture:
    """The game window: Win32 and mss on Windows, Hyprland and grim on Linux."""

    def __init__(
        self,
        title: str,
        width: int = 1024,
        height: int = 576,
        jpeg_quality: int = 80,
        window_class: str | None = None,
        wait_s: float = 0.0,
        guard_focus: bool = False,
        refocus_after_s: float = 5.0,
        focus_timeout_s: float = 30.0,
    ) -> None:
        """With `guard_focus`, screen-area captures are only taken while the game has focus."""
        self.guard_focus = guard_focus
        self.refocus_after_s = refocus_after_s
        self.focus_timeout_s = focus_timeout_s
        self.size: tuple[int, int] = (width, height)
        self.quality: int = jpeg_quality
        self._mss: Any = None
        self._linux: Any = None
        self.hwnd = 0
        if sys.platform == "win32":
            import mss

            self.hwnd = find_window(title)
            self._mss = mss.mss()
        elif sys.platform == "linux":
            from .linux import DEFAULT_WINDOW_CLASS, HyprlandWindow

            self._linux = HyprlandWindow(title, window_class or DEFAULT_WINDOW_CLASS, wait_s)
        else:
            raise RuntimeError("the DSR backend runs on Windows, or on Linux under Hyprland")

    def focus(self) -> None:
        if self._linux is not None:
            self._linux.focus()
        else:
            focus_window(self.hwnd)

    def is_focused(self) -> bool:
        if self._linux is not None:
            return bool(self._linux.is_focused())
        import win32gui

        return bool(win32gui.GetForegroundWindow() == self.hwnd)

    def ensure_focus(self) -> None:
        """Return once the game has focus, taking it back if necessary.

        Focus is left alone for `refocus_after_s` first, so that someone who
        has switched to the terminal has time to stop the run.
        """
        if self.is_focused():
            return
        log.warning(
            "the game lost focus; taking it back in %.0fs (Ctrl+C in the terminal stops the run)",
            self.refocus_after_s,
        )
        start = time.monotonic()
        while (waited := time.monotonic() - start) < self.focus_timeout_s:
            if waited >= self.refocus_after_s:
                try:
                    self.focus()
                except Exception as exc:  # e.g. Windows refusing a focus change
                    log.debug("could not focus the game: %s", exc)
            time.sleep(FOCUS_POLL_S)
            if self.is_focused():
                return
        raise RuntimeError(f"the game did not get focus within {self.focus_timeout_s:.0f}s")

    def _grab_screen_area(self) -> Image:
        from PIL import Image as PILImage

        if self._linux is not None:
            img: Image = self._linux.grab_region()
            return img
        shot = self._mss.grab(client_rect(self.hwnd))
        return PILImage.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def _grab_guarded(self) -> Image:
        """Capture the screen area, discarding images that may show another window."""
        while True:
            self.ensure_focus()
            img = self._grab_screen_area()
            if self.is_focused():
                return img

    def grab(self) -> Image:
        """Return the client area as a PIL image, resized to the configured size."""
        from PIL import Image as PILImage

        img: Image | None = self._linux.grab_window() if self._linux is not None else None
        if img is None:
            img = self._grab_guarded() if self.guard_focus else self._grab_screen_area()
        return img.resize(self.size, PILImage.Resampling.BILINEAR)

    def try_grab(self) -> Image | None:
        """Like `grab`, but returns None at once instead of waiting for focus."""
        from PIL import Image as PILImage

        img: Image | None = self._linux.grab_window() if self._linux is not None else None
        if img is None:
            if self.guard_focus and not self.is_focused():
                return None
            img = self._grab_screen_area()
            if self.guard_focus and not self.is_focused():
                return None
        return img.resize(self.size, PILImage.Resampling.BILINEAR)

    def to_jpeg(self, img: Image) -> bytes:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.quality)
        return buf.getvalue()

    def close(self) -> None:
        if self._mss is not None:
            self._mss.close()
