"""Linux support for the real-game backend: the game running under Proton on Hyprland.

* Windows are found and focused with `hyprctl`, and captured with `grim`.
* The virtual Xbox 360 pad is a uinput device made with `python-evdev`; Proton
  (through SDL) sees it as an XInput controller.
* The save folder is found inside the game's Proton prefix.

The parsing helpers are pure functions so they can be tested anywhere.
"""

from __future__ import annotations

import io
import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL.Image import Image

log = logging.getLogger(__name__)

# A window that is still opening can fail once or twice.
WINDOW_CAPTURE_TRIES = 5

APP_ID = "570940"
DEFAULT_WINDOW_CLASS = f"steam_app_{APP_ID}"
PREFIX_SAVE_PATH = (
    Path("pfx") / "drive_c" / "users" / "steamuser" / "Documents" / "NBGI" / "DARK SOULS REMASTERED"
)

# -- windows -------------------------------------------------------------------------


def pick_window(
    clients: list[dict[str, Any]], title: str, window_class: str = DEFAULT_WINDOW_CLASS
) -> dict[str, Any]:
    """Choose the game window from `hyprctl clients -j` output.

    An exact title match wins; otherwise the Steam app class is used.
    """
    mapped = [c for c in clients if c.get("mapped", True)]
    for c in mapped:
        if c.get("title") == title:
            return c
    for c in mapped:
        if window_class and window_class in (c.get("class"), c.get("initialClass")):
            return c
    raise RuntimeError(
        f"game window {title!r} (class {window_class!r}) not found; is the game running?"
    )


def window_geometry(client: dict[str, Any]) -> tuple[int, int, int, int]:
    """(x, y, width, height) in Hyprland's logical coordinates."""
    x, y = client["at"]
    w, h = client["size"]
    return int(x), int(y), int(w), int(h)


def _run(args: list[str], *, binary: bool = False) -> Any:
    exe = shutil.which(args[0])
    if exe is None:
        raise RuntimeError(f"{args[0]} not found on PATH")
    out = subprocess.run([exe, *args[1:]], check=True, capture_output=True, timeout=10)
    return out.stdout if binary else out.stdout.decode("utf-8")


class HyprlandWindow:
    """The game window under Hyprland."""

    def __init__(self, title: str, window_class: str = DEFAULT_WINDOW_CLASS, wait_s: float = 0.0):
        """Find the game window, polling for up to `wait_s` seconds.

        Waiting lets the virtual pad exist before the game starts: DSR under
        Proton exits when a controller is plugged in while it runs.
        """
        self.title = title
        self.window_class = window_class
        self.window_capture = True  # until grim turns out not to support it
        self._failed_captures = 0
        deadline = time.monotonic() + wait_s
        while True:
            try:
                self.client = self._find()
                return
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1.0)

    def _find(self) -> dict[str, Any]:
        clients: list[dict[str, Any]] = json.loads(_run(["hyprctl", "clients", "-j"]))
        return pick_window(clients, self.title, self.window_class)

    def focus(self) -> None:
        self.client = self._find()
        address = f"address:{self.client['address']}"
        try:
            # Hyprland 0.55+ with the Lua config takes Lua dispatchers.
            _run(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "{address}" }})'])
        except subprocess.CalledProcessError:
            _run(["hyprctl", "dispatch", "focuswindow", address])

    def close(self) -> None:
        """Ask the game's window to close."""
        address = f"address:{self._find()['address']}"
        try:
            _run(["hyprctl", "dispatch", f'hl.dsp.window.close({{ window = "{address}" }})'])
        except subprocess.CalledProcessError:
            _run(["hyprctl", "dispatch", "closewindow", address])

    def is_focused(self) -> bool:
        # `activewindow` is empty on an empty workspace, unlike focusHistoryID.
        active: dict[str, Any] = json.loads(_run(["hyprctl", "activewindow", "-j"]))
        return bool(active) and active.get("address") == self._find()["address"]

    def grab_window(self) -> Image | None:
        """Capture the window's own contents, or None if that is not supported.

        Nothing else on the desktop can appear in the image. Needs grim 1.5+
        and a Hyprland version that reports `stableId`.
        """
        self.client = self._find()
        stable_id = self.client.get("stableId")
        if not self.window_capture or not stable_id:
            return None
        try:
            img = self._grim("-T", str(stable_id))
        except subprocess.CalledProcessError:
            self._find()  # a closed game is an error, not a missing feature
            self._failed_captures += 1
            if self._failed_captures >= WINDOW_CAPTURE_TRIES:
                log.warning("grim cannot capture single windows; capturing the screen area instead")
                self.window_capture = False
            return None
        self._failed_captures = 0
        return img

    def grab_region(self) -> Image:
        """Capture the screen area where the window is, with anything drawn over it."""
        # Re-read the position so a moved or resized window is still captured.
        self.client = self._find()
        x, y, w, h = window_geometry(self.client)
        return self._grim("-g", f"{x},{y} {w}x{h}")

    def _grim(self, *target: str) -> Image:
        from PIL import Image

        ppm = _run(["grim", *target, "-t", "ppm", "-"], binary=True)
        return Image.open(io.BytesIO(ppm)).convert("RGB")


# -- save folder ---------------------------------------------------------------------


def parse_library_paths(vdf_text: str) -> list[Path]:
    """Library folders listed in Steam's `libraryfolders.vdf`."""
    return [
        Path(m.group(1).replace("\\\\", "\\"))
        for m in re.finditer(r'^\s*"path"\s+"([^"]*)"', vdf_text, re.MULTILINE)
    ]


def steam_roots(home: Path) -> list[Path]:
    candidates = [
        home / ".local" / "share" / "Steam",
        home / ".steam" / "steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
    ]
    seen: list[Path] = []
    for c in candidates:
        if c.is_dir() and c.resolve() not in [s.resolve() for s in seen]:
            seen.append(c)
    return seen


def proton_save_roots(home: Path | None = None) -> list[Path]:
    """`.../NBGI/DARK SOULS REMASTERED` folders in every Steam library's DSR prefix."""
    home = home or Path.home()
    libraries: list[Path] = []
    for root in steam_roots(home):
        libraries.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            libraries += parse_library_paths(vdf.read_text(encoding="utf-8", errors="replace"))
    out: list[Path] = []
    for lib in libraries:
        p = lib / "steamapps" / "compatdata" / APP_ID / PREFIX_SAVE_PATH
        if p.is_dir() and p not in out:
            out.append(p)
    return out


# -- gamepad -------------------------------------------------------------------------

# Xbox 360 pad as the Linux xpad driver reports it.
XBOX_VENDOR = 0x045E
XBOX_PRODUCT = 0x028E
STICK_MAX = 32767
TRIGGER_MAX = 255

BUTTON_CODES = {
    "A": "BTN_SOUTH",
    "B": "BTN_EAST",
    "X": "BTN_NORTH",
    "Y": "BTN_WEST",
    "LB": "BTN_TL",
    "RB": "BTN_TR",
    "LS": "BTN_THUMBL",
    "RS": "BTN_THUMBR",
    "START": "BTN_START",
    "BACK": "BTN_SELECT",
}
# D-pad buttons are a hat: (axis, value).
DPAD = {
    "DPAD_UP": ("ABS_HAT0Y", -1),
    "DPAD_DOWN": ("ABS_HAT0Y", 1),
    "DPAD_LEFT": ("ABS_HAT0X", -1),
    "DPAD_RIGHT": ("ABS_HAT0X", 1),
}
TRIGGER_AXES = {"LT": "ABS_Z", "RT": "ABS_RZ"}


def stick_value(v: float) -> int:
    return round(max(-1.0, min(1.0, v)) * STICK_MAX)


def stick_axes(x: float, y: float) -> tuple[int, int]:
    """evdev values for a stick. Up on the stick is negative Y on Linux."""
    return stick_value(x), -stick_value(y)


def trigger_value(v: float) -> int:
    return round(max(0.0, min(1.0, v)) * TRIGGER_MAX)


class UInputPad:
    """A virtual Xbox 360 pad on uinput (needs write access to /dev/uinput).

    `device` and `ecodes` can be injected for tests; by default they come from
    python-evdev.
    """

    def __init__(self, device: Any = None, ecodes: Any = None) -> None:
        if ecodes is None:
            from evdev import ecodes as ec

            ecodes = ec
        self.ec = ecodes
        if device is None:
            from evdev import AbsInfo, UInput

            stick = AbsInfo(0, -STICK_MAX - 1, STICK_MAX, 16, 128, 0)
            trig = AbsInfo(0, 0, TRIGGER_MAX, 0, 0, 0)
            hat = AbsInfo(0, -1, 1, 0, 0, 0)
            caps: dict[Any, Any] = {
                ecodes.EV_KEY: [getattr(ecodes, c) for c in BUTTON_CODES.values()]
                + [ecodes.BTN_MODE],
                ecodes.EV_ABS: [
                    (ecodes.ABS_X, stick),
                    (ecodes.ABS_Y, stick),
                    (ecodes.ABS_RX, stick),
                    (ecodes.ABS_RY, stick),
                    (ecodes.ABS_Z, trig),
                    (ecodes.ABS_RZ, trig),
                    (ecodes.ABS_HAT0X, hat),
                    (ecodes.ABS_HAT0Y, hat),
                ],
            }
            device = UInput(
                caps,
                name="Microsoft X-Box 360 pad",
                vendor=XBOX_VENDOR,
                product=XBOX_PRODUCT,
                version=0x110,
                bustype=ecodes.BUS_USB,
            )
        self.dev = device

    def _abs(self, axis: str, value: int) -> None:
        self.dev.write(self.ec.EV_ABS, getattr(self.ec, axis), value)

    def _key(self, button: str, value: int) -> None:
        if button in DPAD:
            axis, direction = DPAD[button]
            self._abs(axis, direction if value else 0)
        else:
            self.dev.write(self.ec.EV_KEY, getattr(self.ec, BUTTON_CODES[button]), value)
        self.dev.syn()

    def press(self, button: str) -> None:
        self._key(button, 1)

    def release(self, button: str) -> None:
        self._key(button, 0)

    def trigger(self, name: str, value: float) -> None:
        self._abs(TRIGGER_AXES[name], trigger_value(value))
        self.dev.syn()

    def left_stick(self, x: float, y: float) -> None:
        ax, ay = stick_axes(x, y)
        self._abs("ABS_X", ax)
        self._abs("ABS_Y", ay)
        self.dev.syn()

    def right_stick(self, x: float, y: float) -> None:
        ax, ay = stick_axes(x, y)
        self._abs("ABS_RX", ax)
        self._abs("ABS_RY", ay)
        self.dev.syn()

    def reset(self) -> None:
        for code in BUTTON_CODES.values():
            self.dev.write(self.ec.EV_KEY, getattr(self.ec, code), 0)
        for axis in ("ABS_X", "ABS_Y", "ABS_RX", "ABS_RY", "ABS_Z", "ABS_RZ"):
            self._abs(axis, 0)
        self._abs("ABS_HAT0X", 0)
        self._abs("ABS_HAT0Y", 0)
        self.dev.syn()

    def close(self) -> None:
        self.dev.close()
