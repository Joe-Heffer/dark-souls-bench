"""Mapping benchmark actions to a virtual Xbox 360 pad (default DSR controls).

The pad is abstracted behind `Pad` so the mapping can be tested without
ViGEmBus. `VGamepadPad` wraps the real `vgamepad` driver on Windows;
`linux.UInputPad` is the Linux equivalent.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Protocol

from ...types import Action, ActionType, ActReport, Direction

# Default DSR Xbox layout: A interacts, B rolls (held, it sprints).
BUTTONS = {
    "roll": "B",
    "interact": "A",
    "menu_back": "B",
    "open_menu": "START",
    "use_item": "X",
    "light_attack": "RB",
    "block": "LB",
    "lock_on": "RS",  # right stick click
    "start": "START",
    "b": "B",
    "dpad_up": "DPAD_UP",
    "dpad_down": "DPAD_DOWN",
}
TRIGGERS = {"heavy_attack": "RT", "parry": "LT"}

_DIAG = math.sqrt(0.5)
STICK: dict[Direction, tuple[float, float]] = {
    Direction.NONE: (0.0, 0.0),
    Direction.FORWARD: (0.0, 1.0),
    Direction.BACK: (0.0, -1.0),
    Direction.LEFT: (-1.0, 0.0),
    Direction.RIGHT: (1.0, 0.0),
    Direction.FORWARD_LEFT: (-_DIAG, _DIAG),
    Direction.FORWARD_RIGHT: (_DIAG, _DIAG),
    Direction.BACK_LEFT: (-_DIAG, -_DIAG),
    Direction.BACK_RIGHT: (_DIAG, -_DIAG),
}

# Fixed timings (seconds) for actions with set animations: (press, recovery).
TAP_S = 0.08
FIXED = {
    ActionType.ROLL: 0.7,
    ActionType.LIGHT_ATTACK: 0.75,
    ActionType.HEAVY_ATTACK: 1.15,
    ActionType.PARRY: 0.65,
    ActionType.USE_ITEM: 1.6,
    ActionType.TOGGLE_LOCK_ON: 0.15,
    ActionType.INTERACT: 0.4,
    ActionType.DPAD: 0.3,
    ActionType.OPEN_MENU: 0.5,
    ActionType.MENU_BACK: 0.4,
}
DPAD_BUTTONS = {
    Direction.FORWARD: "DPAD_UP",
    Direction.BACK: "DPAD_DOWN",
    Direction.LEFT: "DPAD_LEFT",
    Direction.RIGHT: "DPAD_RIGHT",
}


# Pauses at least this long are spent watching the screen, about this often.
WATCH_EVERY_S = 0.2


class Interrupted(Exception):
    """Raised inside a pause to abandon the current actions."""


class Pad(Protocol):
    def press(self, button: str) -> None: ...
    def release(self, button: str) -> None: ...
    def trigger(self, name: str, value: float) -> None: ...
    def left_stick(self, x: float, y: float) -> None: ...
    def right_stick(self, x: float, y: float) -> None: ...
    def reset(self) -> None: ...


class GamepadController:
    def __init__(self, pad: Pad, sleep: Callable[[float], None] = time.sleep):
        self.pad = pad
        self.sleep = sleep
        self._watch: Callable[[], str | None] | None = None
        self._watch_cost_s = 0.1  # how long the last look at the screen took

    def _pause(self, seconds: float) -> None:
        """Wait, looking at the screen meanwhile if there is time to.

        The time a look takes counts towards the pause, and none is started that
        would probably overrun it, so holds and animations keep their length.
        """
        if self._watch is None:
            self.sleep(seconds)
            return
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            if left < WATCH_EVERY_S + self._watch_cost_s:
                self.sleep(left)
                return
            self.sleep(WATCH_EVERY_S)
            started = time.monotonic()
            reason = self._watch()
            self._watch_cost_s = time.monotonic() - started
            if reason:
                raise Interrupted(reason)

    def tap(self, button: str, hold_s: float = TAP_S) -> None:
        self.pad.press(button)
        self.sleep(hold_s)
        self.pad.release(button)

    def perform(self, action: Action) -> None:
        t = action.type
        dur = action.duration_ms / 1000
        stick = STICK[action.direction]
        if t is ActionType.WAIT:
            self._pause(dur)
        elif t is ActionType.MOVE:
            self.pad.left_stick(*stick)
            self._pause(dur)
            self.pad.left_stick(0.0, 0.0)
        elif t is ActionType.CAMERA:
            self.pad.right_stick(*stick)
            self._pause(dur)
            self.pad.right_stick(0.0, 0.0)
        elif t is ActionType.BLOCK:
            self.pad.press(BUTTONS["block"])
            self._pause(dur)
            self.pad.release(BUTTONS["block"])
        elif t is ActionType.ROLL:
            # Point the stick first so the roll goes the right way.
            self.pad.left_stick(*stick)
            self.sleep(0.03)
            self.tap(BUTTONS["roll"])
            self.pad.left_stick(0.0, 0.0)
            self._pause(FIXED[t] - TAP_S - 0.03)
        elif t in (ActionType.HEAVY_ATTACK, ActionType.PARRY):
            name = TRIGGERS[t.value]
            self.pad.trigger(name, 1.0)
            self.sleep(TAP_S)
            self.pad.trigger(name, 0.0)
            self._pause(FIXED[t] - TAP_S)
        elif t in (ActionType.LIGHT_ATTACK, ActionType.USE_ITEM):
            self.tap(BUTTONS[t.value])
            self._pause(FIXED[t] - TAP_S)
        elif t is ActionType.TOGGLE_LOCK_ON:
            self.tap(BUTTONS["lock_on"])
            self._pause(FIXED[t] - TAP_S)
        elif t is ActionType.SPRINT:
            # Hold the roll button while moving to sprint.
            self.pad.left_stick(*stick)
            self.sleep(0.05)
            self.pad.press(BUTTONS["roll"])
            self._pause(max(0.0, dur - 0.05))
            self.pad.release(BUTTONS["roll"])
            self.pad.left_stick(0.0, 0.0)
        elif t is ActionType.DPAD:
            self.tap(DPAD_BUTTONS[action.direction])
            self._pause(FIXED[t] - TAP_S)
        elif t in (ActionType.INTERACT, ActionType.OPEN_MENU, ActionType.MENU_BACK):
            self.tap(BUTTONS[t.value])
            self._pause(FIXED[t] - TAP_S)
        else:  # pragma: no cover - enum is exhaustive
            raise ValueError(t)

    def perform_all(
        self,
        actions: list[Action],
        on_done: Callable[[int, Action, float, float], None] | None = None,
        watch: Callable[[], str | None] | None = None,
    ) -> ActReport:
        """Perform the actions, stopping early if `watch` returns a reason to.

        `on_done` gets the index, start and end time of each action that was
        started, including one that was cut short.
        """
        performed = 0
        self._watch = watch
        try:
            for i, a in enumerate(actions):
                performed += 1
                started = time.monotonic()
                reason = None
                try:
                    self.perform(a)
                except Interrupted as exc:
                    reason = str(exc)
                if on_done:
                    on_done(i, a, started, time.monotonic())
                if reason:
                    return ActReport(performed, reason)
        finally:
            self._watch = None
            self.pad.reset()
        return ActReport(performed)


class VGamepadPad:
    """Real virtual pad via vgamepad (requires the ViGEmBus driver on Windows)."""

    def __init__(self) -> None:
        import vgamepad as vg

        self._vg = vg
        self._pad = vg.VX360Gamepad()
        b = vg.XUSB_BUTTON
        self._buttons = {
            "A": b.XUSB_GAMEPAD_A,
            "B": b.XUSB_GAMEPAD_B,
            "X": b.XUSB_GAMEPAD_X,
            "Y": b.XUSB_GAMEPAD_Y,
            "LB": b.XUSB_GAMEPAD_LEFT_SHOULDER,
            "RB": b.XUSB_GAMEPAD_RIGHT_SHOULDER,
            "RS": b.XUSB_GAMEPAD_RIGHT_THUMB,
            "LS": b.XUSB_GAMEPAD_LEFT_THUMB,
            "START": b.XUSB_GAMEPAD_START,
            "BACK": b.XUSB_GAMEPAD_BACK,
            "DPAD_UP": b.XUSB_GAMEPAD_DPAD_UP,
            "DPAD_DOWN": b.XUSB_GAMEPAD_DPAD_DOWN,
            "DPAD_LEFT": b.XUSB_GAMEPAD_DPAD_LEFT,
            "DPAD_RIGHT": b.XUSB_GAMEPAD_DPAD_RIGHT,
        }

    def press(self, button: str) -> None:
        self._pad.press_button(button=self._buttons[button])
        self._pad.update()

    def release(self, button: str) -> None:
        self._pad.release_button(button=self._buttons[button])
        self._pad.update()

    def trigger(self, name: str, value: float) -> None:
        if name == "LT":
            self._pad.left_trigger_float(value_float=value)
        else:
            self._pad.right_trigger_float(value_float=value)
        self._pad.update()

    def left_stick(self, x: float, y: float) -> None:
        self._pad.left_joystick_float(x_value_float=x, y_value_float=y)
        self._pad.update()

    def right_stick(self, x: float, y: float) -> None:
        self._pad.right_joystick_float(x_value_float=x, y_value_float=y)
        self._pad.update()

    def reset(self) -> None:
        self._pad.reset()
        self._pad.update()
