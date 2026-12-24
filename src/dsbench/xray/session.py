"""Watches the engine in the background and drives the pad using what it sees."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from ..backends.dsr.gamepad import GamepadController, Pad
from ..types import HIT_INTERRUPT_FRACTION, Action, ActionError
from .engine import Character, Engine, GameGone, SignatureError, Snapshot, stick_towards
from .process import GameNotFound, ReadError, open_game

log = logging.getLogger(__name__)

POLL_S = 1 / 30
RETRY_S = 1.0
KEEP_EVENTS = 1000
MAX_ACTIONS = 20
STEER_S = 0.05
STUCK_S = 1.5  # give up walking after this long without getting nearer
EVENT_RANGE = 30.0  # metres; animations further away are not recorded


class Busy(RuntimeError):
    """Another request is using the pad."""


class NotReady(RuntimeError):
    """The game is not running, not in play, or cannot be controlled."""


@dataclass
class Event:
    seq: int
    t: float
    kind: str  # loaded | unloaded | hp | died | animation
    who: str = ""  # "player" or a character id
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Outcome:
    result: (
        str  # done | arrived | hit | died | stopped | stuck | timeout | target_lost | not_loaded
    )
    performed: int = 0  # actions started, including one cut short


def open_engine() -> Engine:
    memory = open_game()
    try:
        return Engine(memory)
    except (ReadError, SignatureError):
        memory.close()
        raise


class Session:
    """Everything a caller needs: `state`, `events`, `perform`, `approach`, `stop`.

    Without a `pad` it can only watch. `focus` is called before each use of the
    pad, as the game ignores it in the background.
    """

    def __init__(
        self,
        pad: Pad | None = None,
        focus: Callable[[], None] | None = None,
        connect: Callable[[], Engine] = open_engine,
        poll_s: float = POLL_S,
    ):
        self.pad = pad
        self.focus = focus
        self.connect = connect
        self.poll_s = poll_s
        self.engine: Engine | None = None
        self.status = "starting"
        self._latest: Snapshot | None = None
        self._events: deque[Event] = deque(maxlen=KEEP_EVENTS)
        self._seq = 0
        self._changed = threading.Condition()
        self._control = threading.Lock()
        self._stop = threading.Event()
        self._closing = threading.Event()
        self._thread = threading.Thread(target=self._poll, name="xray", daemon=True)

    def start(self) -> Session:
        self._thread.start()
        return self

    def close(self) -> None:
        self._closing.set()
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(5)
        # Let a request that is using the pad finish first.
        with self._control:
            if self.pad is not None:
                self.pad.reset()
                closer = getattr(self.pad, "close", None)
                if callable(closer):
                    closer()

    # -- watching ----------------------------------------------------------------------

    def _poll(self) -> None:
        while not self._closing.is_set():
            wait = self.poll_s
            try:
                if self.engine is None:
                    self.engine = self.connect()
                    log.info("connected to the game")
                snap = self.engine.snapshot()
            except (GameNotFound, GameGone, ReadError, SignatureError) as exc:
                if self.engine is not None:
                    self.engine.mem.close()
                    self.engine = None
                self._update(None, str(exc))
                wait = RETRY_S
            except Exception as exc:
                log.exception("could not read the game's state")
                self._update(None, f"internal error: {exc}")
                wait = RETRY_S
            else:
                self._update(snap, "in play" if snap.loaded else "not in play")
            self._closing.wait(wait)
        if self.engine is not None:
            self.engine.mem.close()

    def _update(self, snap: Snapshot | None, status: str) -> None:
        with self._changed:
            if status != self.status:
                log.info("game: %s", status)
            before, self._latest, self.status = self._latest, snap, status
            self._record(before, snap)
            self._changed.notify_all()

    def _add(self, kind: str, who: str = "", **data: Any) -> None:
        self._seq += 1
        t = self._latest.t if self._latest else time.monotonic()
        self._events.append(Event(self._seq, t, kind, who, data))

    def _record(self, before: Snapshot | None, snap: Snapshot | None) -> None:
        was, now = bool(before and before.loaded), bool(snap and snap.loaded)
        if was != now:
            self._add("loaded" if now else "unloaded")
        if before is None or snap is None or not (before.player and snap.player):
            return
        self._compare("player", before.player, snap.player)
        old = {c.id: c for c in before.characters}
        for c in snap.characters:
            if c.id in old:
                self._compare(c.id, old[c.id], c)

    def _compare(self, who: str, old: Character, new: Character) -> None:
        extra = {"entity_id": new.entity_id, "distance": new.distance}
        if new.hp != old.hp:
            self._add("hp", who, hp=new.hp, change=new.hp - old.hp, **extra)
            if new.hp == 0:
                self._add("died", who, **extra)
        if new.animation != old.animation and new.distance <= EVENT_RANGE:
            self._add("animation", who, animation=new.animation, **extra)

    def state(self) -> Snapshot:
        with self._changed:
            if self._latest is None:
                raise NotReady(self.status)
            return self._latest

    def events(self, since: int = 0, wait_s: float = 0.0) -> list[Event]:
        """Events after number `since`, waiting up to `wait_s` for the first one."""

        def newer() -> list[Event]:
            return [e for e in self._events if e.seq > since]

        with self._changed:
            self._changed.wait_for(lambda: bool(newer()) or self._closing.is_set(), wait_s)
            return newer()

    # -- control -----------------------------------------------------------------------

    def stop(self) -> None:
        """Cut short whatever is using the pad."""
        self._stop.set()

    def _begin(self) -> Pad:
        """Take the pad; the caller must release `_control` afterwards."""
        if self.pad is None:
            raise NotReady("this session is read-only")
        if not self._control.acquire(blocking=False):
            raise Busy("another request is using the pad")
        try:
            if self._closing.is_set():
                raise NotReady("the session is closing")
            self.state()
            self._stop.clear()
            if self.focus:
                self.focus()
        except BaseException:
            self._control.release()
            raise
        return self.pad

    def _interruption(self, hp_before: int | None) -> str | None:
        """Why control should end early, judged from the latest state."""
        if self._stop.is_set() or self._closing.is_set():
            return "stopped"
        with self._changed:
            player = self._latest.player if self._latest else None
        if hp_before is None:
            return None
        if player is None:
            return "not_loaded"
        if player.hp == 0:
            return "died"
        if hp_before - player.hp >= HIT_INTERRUPT_FRACTION * player.hp_max:
            return "hit"
        return None

    def _hp(self, watch: bool) -> int | None:
        player = self.state().player
        return player.hp if watch and player and player.hp > 0 else None

    def perform(self, actions: list[Action], stop_on_hit: bool = True) -> Outcome:
        """Do the actions in order. Works in menus too."""
        if not 0 < len(actions) <= MAX_ACTIONS:
            raise ActionError(f"give 1 to {MAX_ACTIONS} actions")
        pad = self._begin()
        try:
            hp = self._hp(stop_on_hit)
            report = GamepadController(pad).perform_all(
                actions, watch=lambda: self._interruption(hp)
            )
            return Outcome(report.interrupted or "done", report.performed)
        finally:
            self._control.release()

    def approach(
        self,
        target: str = "nearest",
        distance: float = 2.0,
        timeout_s: float = 10.0,
        stop_on_hit: bool = True,
    ) -> Outcome:
        """Walk straight at a character until within `distance` metres of it.

        There is no path finding: walls end it with "stuck".
        """
        pad = self._begin()
        try:
            hp = self._hp(stop_on_hit)
            snap = self.state()
            if not snap.loaded:
                return Outcome("not_loaded")
            chosen = snap.find(target)
            if chosen is None:
                return Outcome("target_lost")
            return Outcome(self._walk(pad, chosen.id, distance, timeout_s, hp))
        finally:
            pad.reset()
            self._control.release()

    def _walk(
        self, pad: Pad, target: str, distance: float, timeout_s: float, hp: int | None
    ) -> str:
        started = progress_at = time.monotonic()
        nearest = math.inf
        wrong_way = 0
        last: Snapshot | None = None
        stick = (0.0, 0.0)
        while time.monotonic() - started < timeout_s:
            reason = self._interruption(hp)
            if reason:
                return reason
            snap = self.state()
            if snap.player is None or snap.camera is None:
                return "not_loaded"
            goal = snap.find(target)
            if goal is None:
                return "target_lost"
            if goal.distance <= distance:
                return "arrived"
            now = time.monotonic()
            if goal.distance < nearest - 0.2:
                nearest, progress_at = goal.distance, now
            elif now - progress_at > STUCK_S:
                return "stuck"
            if last is None or snap.t - last.t >= 0.2:
                wrong_way = wrong_way + 1 if last and self._sideways(last, snap, stick) else 0
                last = snap
                if wrong_way >= 2 and self.engine is not None:
                    # Left and right are swapped: the player keeps drifting away
                    # from the side the stick points to.
                    log.warning("camera is mirrored; swapping left and right")
                    self.engine.mirror *= -1
                    wrong_way, last, progress_at = 0, None, now
                    time.sleep(self.poll_s * 2)
                    continue
            stick = stick_towards(snap.camera, snap.player.position, goal.position)
            pad.left_stick(*stick)
            time.sleep(STEER_S)
        return "timeout"

    @staticmethod
    def _sideways(last: Snapshot, snap: Snapshot, stick: tuple[float, float]) -> bool:
        """Whether the player moved to the opposite side from the stick."""
        if not (last.player and last.camera and snap.player) or abs(stick[0]) < 0.4:
            return False
        a, b = last.player.position, snap.player.position
        if math.hypot(b[0] - a[0], b[2] - a[2]) < 0.15:
            return False
        return stick_towards(last.camera, a, b)[0] * stick[0] < -0.1

    def describe(self) -> dict[str, Any]:
        with self._changed:
            return {"status": self.status, "can_control": self.pad is not None, "seq": self._seq}


def event_dicts(events: list[Event]) -> list[dict[str, Any]]:
    return [asdict(e) for e in events]
