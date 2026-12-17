"""Capturing the game window."""

from __future__ import annotations

import io
import sys


def find_window(title: str) -> int:
    import win32gui

    hwnd = win32gui.FindWindow(None, title)
    if not hwnd:
        raise RuntimeError(f"game window {title!r} not found; is the game running?")
    return hwnd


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
    def __init__(self, title: str, width: int = 1024, height: int = 576, jpeg_quality: int = 80):
        if sys.platform != "win32":
            raise RuntimeError("the DSR backend only runs on Windows")
        import mss

        self.hwnd = find_window(title)
        self.size = (width, height)
        self.quality = jpeg_quality
        self._mss = mss.mss()

    def focus(self) -> None:
        focus_window(self.hwnd)

    def grab(self):
        """Return the client area as a PIL image, resized to the configured size."""
        from PIL import Image

        shot = self._mss.grab(client_rect(self.hwnd))
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return img.resize(self.size, Image.BILINEAR)

    def to_jpeg(self, img) -> bytes:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.quality)
        return buf.getvalue()

    def close(self) -> None:
        self._mss.close()
