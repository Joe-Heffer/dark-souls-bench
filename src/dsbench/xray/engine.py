"""Finds the engine's objects in memory and reads them into a `Snapshot`.

Global pointers are found by searching the code for the instructions that use
them, so they survive small game updates. Field offsets are for game version
1.03.1. They are facts about the game gathered by the modding community; see
docs/xray.md for the sources and how far each has been checked.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .process import ProcessMemory, ReadError, unpack

Vec3 = tuple[float, float, float]

# name: (instruction bytes, position of the 32-bit relative address in them).
# The address is relative to the end of its instruction, 4 bytes further on.
SIGNATURES = {
    "world": (
        "48 8B 05 ? ? ? ? 48 8B 48 68 48 85 C9 0F 84 ? ? ? ? 48 39 5E 10 0F 84 ? ? ? ? 48",
        3,
    ),
    "game_data": ("48 8B 05 ? ? ? ? 48 85 C0 ? ? F3 0F 58 80 AC 00 00 00", 3),
    "camera": ("48 8B 0D ? ? ? ? E8 ? ? ? ? 48 8B 4E 68 48 8B 05 ? ? ? ? 48 89 48 60", 19),
    "menu": ("48 8B 05 ? ? ? ? 89 88 28 08 00 00 85 C9 ? ? C7 80 34 08 00 00 FF FF FF FF C3", 3),
    "lock_on": ("48 8B 0D ? ? ? ? 80 B9 30 14 00 00 00 0F 94 C0 88 81 31 14 00 00", 3),
}

# WorldChrMan
WORLD_PLAYER = 0x68
WORLD_MAP_CHARACTERS = 0x188  # -> {int count; Entry* entries}, 0x38 bytes per entry
MAP_ENTRY_SIZE = 0x38
WORLD_CHARACTER_SETS = (0x38, 0x50)  # {int capacity; Entry* entries; int count}, 16 per entry
SET_ENTRY_SIZE = 0x10
MAX_CHARACTERS = 256

# ChrIns, the object behind every character
CHR_SIZE = 0x400  # as much of it as is read
CHR_CONTROL = 0x68
CHR_POISE = 0x250
CHR_POISE_MAX = 0x254
CHR_ENTITY_ID = 0x2B0
CHR_HP = 0x3E8
CHR_HP_MAX = 0x3EC
CHR_STAMINA = 0x3F8
CHR_STAMINA_MAX = 0x3FC

# ChrCtrl
CONTROL_SIZE = 0x50
CONTROL_OWNER = 0x10  # back to the ChrIns
CONTROL_POSITION = 0x28
CONTROL_ACTION = 0x48
ACTION_ANIMATION = 0x80
POSITION_ANGLE = 0x4
POSITION_XYZ = 0x10

# GameDataMan -> PlayerGameData
GAME_DATA_PLAYER = 0x10
STATS_HUMANITY = 0x84
STATS_LEVEL = 0x90
STATS_SOULS = 0x94

CAMERA_FOLLOW = 0x60
CAMERA_MATRICES = (0x10, 0x60)  # tried in turn; rows are right, up, forward, position
MAX_CAMERA_DISTANCE = 30.0
MENU_TITLE = 0x80
MENU_OPEN = 0x50
LOCK_ON_ACTIVE = 0x1430

MAX_SANE_HP = 1_000_000


class SignatureError(RuntimeError):
    """The game's code does not look as expected, so it is an unsupported version."""


class GameGone(RuntimeError):
    """The game exited."""


@dataclass
class Character:
    """The player, or anything else with a health bar (enemies, bosses, NPCs)."""

    id: str  # stays the same until the area is reloaded
    entity_id: int  # the game's own number for this placed character; -1 or 0 if none
    hp: int
    hp_max: int
    stamina: int
    stamina_max: int
    poise: float
    poise_max: float
    position: Vec3
    heading: float  # radians, as the engine stores it
    animation: int | None
    animation_s: float  # since the animation was first seen
    distance: float = 0.0  # metres from the player
    # Degrees clockwise from where the camera points: 0 is ahead, 90 right.
    bearing: float | None = None


@dataclass
class Stats:
    level: int
    souls: int
    humanity: int


@dataclass
class Camera:
    position: Vec3
    forward: tuple[float, float]  # on the ground plane (x, z), length 1
    right: tuple[float, float]


@dataclass
class Snapshot:
    """The engine's state at one moment."""

    t: float  # seconds on this computer's monotonic clock
    loaded: bool  # False at the title screen and while loading
    menu_open: bool | None = None
    locked_on: bool | None = None
    player: Character | None = None
    stats: Stats | None = None
    camera: Camera | None = None
    characters: list[Character] = field(default_factory=list)  # nearest first

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def find(self, target: str) -> Character | None:
        """A living character by `id`, by entity id, or "nearest"."""
        for c in self.characters:
            if c.hp > 0 and target in ("nearest", c.id, str(c.entity_id)):
                return c
        return None


def compile_signature(text: str) -> re.Pattern[bytes]:
    parts = [b"." if b == "?" else re.escape(bytes.fromhex(b)) for b in text.split()]
    return re.compile(b"".join(parts), re.DOTALL)


def code_section(mem: ProcessMemory) -> tuple[int, bytes]:
    """(address, bytes) of the executable's first section, its code."""
    header = mem.read(mem.base, 0x1000)
    pe = unpack("I", header, 0x3C)
    if header[:2] != b"MZ" or pe > 0xE00 or header[pe : pe + 4] != b"PE\0\0":
        raise SignatureError(f"no executable at {mem.base:#x}")
    section = pe + 24 + unpack("H", header, pe + 20)
    size, rva = unpack("I", header, section + 8), unpack("I", header, section + 12)
    return mem.base + rva, mem.read(mem.base + rva, size)


def find_globals(mem: ProcessMemory) -> dict[str, int]:
    """Addresses of the engine's global pointers."""
    start, code = code_section(mem)
    found: dict[str, int] = {}
    problems: list[str] = []
    for name, (signature, at) in SIGNATURES.items():
        targets = {
            start + m.start() + at + 4 + unpack("i", code, m.start() + at)
            for m in compile_signature(signature).finditer(code)
        }
        if len(targets) == 1:
            found[name] = targets.pop()
        else:
            problems.append(f"{name} ({len(targets)} matches)")
    if problems:
        raise SignatureError(
            "this version of the game is not supported; not found in its code: "
            + ", ".join(problems)
        )
    return found


def _finite(*values: float) -> bool:
    return all(math.isfinite(v) and abs(v) < 1e6 for v in values)


class Engine:
    def __init__(self, mem: ProcessMemory, clock: Callable[[], float] = time.monotonic):
        self.mem = mem
        self.clock = clock
        self.globals = find_globals(mem)
        # -1 if the camera's "right" turns out to be left (see Session.approach).
        self.mirror = 1
        self._player_address = 0
        self._known: dict[int, int] = {}  # character address: its vtable
        self._animations: dict[int, tuple[int | None, float]] = {}

    # -- memory helpers ----------------------------------------------------------------

    def _pointer(self, address: int) -> int:
        """The pointer stored at `address`, or 0 if there is no usable one."""
        try:
            value = int(unpack("Q", self.mem.read(address, 8)))
        except ReadError:
            return 0
        return value if 0x10000 <= value < 0x7FFFFFFFFFFF else 0

    def _value(self, fmt: str, address: int) -> Any:
        try:
            return unpack(fmt, self.mem.read(address, 8))
        except ReadError:
            return None

    def _global(self, name: str) -> int:
        return self._pointer(self.globals[name])

    # -- characters --------------------------------------------------------------------

    def _entries(self, address: int, count: int, size: int) -> list[int]:
        if not address or not 0 < count <= MAX_CHARACTERS:
            return []
        try:
            block = self.mem.read(address, count * size)
        except ReadError:
            return []
        return [int(unpack("Q", block, i * size)) for i in range(count)]

    def _addresses(self, world: int, player: int) -> list[int]:
        """Every character the engine lists, and those it listed before.

        The engine can drop a boss from its lists during the fight although
        the object lives on, so known characters are kept while they look alive.
        """
        found: dict[int, None] = {}
        listed = self._pointer(world + WORLD_MAP_CHARACTERS)
        if listed:
            count = self._value("i", listed) or 0
            entries = self._pointer(listed + 8)
            found.update(dict.fromkeys(self._entries(entries, count, MAP_ENTRY_SIZE)))
        for offset in WORLD_CHARACTER_SETS:
            count = self._value("i", world + offset + 0x10) or self._value("i", world + offset) or 0
            entries = self._pointer(world + offset + 8)
            found.update(dict.fromkeys(self._entries(entries, count, SET_ENTRY_SIZE)))
        for address, vtable in list(self._known.items()):
            if address in found:
                continue
            control = self._pointer(address + CHR_CONTROL)
            if (
                control
                and self._pointer(address) == vtable
                and self._pointer(control + CONTROL_OWNER) == address
            ):
                found[address] = None
            else:
                del self._known[address]
        return [a for a in found if a >= 0x10000 and a != player]

    def _character(self, address: int, now: float) -> Character | None:
        try:
            block = self.mem.read(address, CHR_SIZE)
            control = self.mem.read(unpack("Q", block, CHR_CONTROL), CONTROL_SIZE)
            place = self.mem.read(unpack("Q", control, CONTROL_POSITION), 0x20)
        except ReadError:
            return None
        hp, hp_max = unpack("i", block, CHR_HP), unpack("i", block, CHR_HP_MAX)
        x, y, z = (unpack("f", place, POSITION_XYZ + 4 * i) for i in range(3))
        heading = unpack("f", place, POSITION_ANGLE)
        poise, poise_max = unpack("f", block, CHR_POISE), unpack("f", block, CHR_POISE_MAX)
        if not 0 < hp_max <= MAX_SANE_HP or hp > hp_max or not _finite(x, y, z, heading):
            return None
        action = unpack("Q", control, CONTROL_ACTION)
        animation = self._value("i", action + ACTION_ANIMATION)
        seen = self._animations.get(address)
        if seen is None or seen[0] != animation:
            seen = self._animations[address] = (animation, now)
        self._known[address] = unpack("Q", block)
        return Character(
            id=f"{address:x}",
            entity_id=unpack("i", block, CHR_ENTITY_ID),
            hp=max(hp, 0),
            hp_max=hp_max,
            stamina=unpack("i", block, CHR_STAMINA),
            stamina_max=unpack("i", block, CHR_STAMINA_MAX),
            poise=round(poise, 2) if _finite(poise) else 0.0,
            poise_max=round(poise_max, 2) if _finite(poise_max) else 0.0,
            position=(x, y, z),
            heading=heading,
            animation=animation,
            animation_s=round(now - seen[1], 3),
        )

    # -- everything else ---------------------------------------------------------------

    def _stats(self) -> Stats | None:
        game_data = self._global("game_data")
        player = self._pointer(game_data + GAME_DATA_PLAYER) if game_data else 0
        if not player:
            return None
        try:
            block = self.mem.read(player, 0xA0)
        except ReadError:
            return None
        return Stats(
            level=unpack("i", block, STATS_LEVEL),
            souls=unpack("i", block, STATS_SOULS),
            humanity=unpack("i", block, STATS_HUMANITY),
        )

    def _camera(self, player: Vec3) -> Camera | None:
        holder = self._global("camera")
        follow = self._pointer(holder + CAMERA_FOLLOW) if holder else 0
        if not follow:
            return None
        for offset in CAMERA_MATRICES:
            try:
                block = self.mem.read(follow + offset, 64)
            except ReadError:
                continue
            m = [unpack("f", block, 4 * i) for i in range(16)]
            position = (m[12], m[13], m[14])
            if not _finite(*m) or math.dist(position, player) > MAX_CAMERA_DISTANCE:
                continue
            if any(abs(math.hypot(*m[r : r + 3]) - 1) > 0.05 for r in (0, 8)):
                continue
            forward, right = math.hypot(m[8], m[10]), math.hypot(m[0], m[2])
            if forward < 0.05 or right < 0.05:
                continue
            fx, fz = m[8] / forward, m[10] / forward
            # The camera follows the player, so the player is in front of it.
            if fx * (player[0] - m[12]) + fz * (player[2] - m[14]) < 0:
                fx, fz = -fx, -fz
            side = self.mirror / right
            return Camera(position, (fx, fz), (m[0] * side, m[2] * side))
        return None

    def snapshot(self) -> Snapshot:
        now = self.clock()
        try:
            self.mem.read(self.mem.base, 2)
        except ReadError as exc:
            raise GameGone("the game has exited") from exc
        world = self._global("world")
        address = self._pointer(world + WORLD_PLAYER) if world else 0
        if address != self._player_address:  # a new area or character
            self._player_address = address
            self._known.clear()
            self._animations.clear()
        player = self._character(address, now) if address else None
        menu = self._global("menu")
        title = self._value("i", menu + MENU_TITLE) if menu else None
        opened = self._value("i", menu + MENU_OPEN) if menu else None
        snap = Snapshot(
            t=now,
            loaded=player is not None,
            menu_open=None if title is None or opened is None else bool(title or opened),
        )
        if player is None:
            return snap
        snap.player = player
        snap.stats = self._stats()
        snap.camera = self._camera(player.position)
        lock = self._global("lock_on")
        locked = self._value("B", lock + LOCK_ON_ACTIVE) if lock else None
        snap.locked_on = None if locked is None else bool(locked)
        for a in self._addresses(world, address):
            c = self._character(a, now)
            if c is None:
                continue
            c.distance = round(math.dist(c.position, player.position), 2)
            if snap.camera:
                x, y = stick_towards(snap.camera, player.position, c.position)
                c.bearing = round(math.degrees(math.atan2(x, y)), 1)
            snap.characters.append(c)
        snap.characters.sort(key=lambda c: c.distance)
        return snap


def stick_towards(camera: Camera, start: Vec3, end: Vec3) -> tuple[float, float]:
    """The left stick position (x, y) that walks from `start` towards `end`."""
    dx, dz = end[0] - start[0], end[2] - start[2]
    length = math.hypot(dx, dz)
    if length < 1e-6:
        return 0.0, 0.0
    x = (dx * camera.right[0] + dz * camera.right[1]) / length
    y = (dx * camera.forward[0] + dz * camera.forward[1]) / length
    size = math.hypot(x, y) or 1.0
    return x / size, y / size
