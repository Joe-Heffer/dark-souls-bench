"""Tests for the X-ray, against a small imitation of the game's memory."""

import http.client
import json
import math
import os
import struct
import subprocess
import sys
import threading
import time

import pytest

from dsbench.cli import main
from dsbench.types import Action, ActionError
from dsbench.xray import engine as eng
from dsbench.xray.engine import Camera, Engine, GameGone, SignatureError, stick_towards
from dsbench.xray.process import (
    DEFAULT_BASE,
    GameNotFound,
    LinuxProcess,
    ReadError,
    find_pid,
    module_base,
)
from dsbench.xray.server import XrayServer, _Handler
from dsbench.xray.session import Busy, NotReady, Session

BASE = DEFAULT_BASE
CODE = BASE + 0x1000
GLOBALS = BASE + 0x9000
WORLD, GAME_DATA, HOLDER, MENU, LOCK = (0x1000000 + i * 0x10000 for i in range(5))
PGD, FOLLOW, LISTED, ENTRIES = (0x2000000 + i * 0x10000 for i in range(4))
PLAYER, BOSS, RAT = 0x3000000, 0x3010000, 0x3020000


class FakeGame:
    """Sparse memory holding the structures the engine reads."""

    def __init__(self):
        self.base = BASE
        self.blocks = {}
        self.lock = threading.RLock()
        self.closed = False
        header = bytearray(0x1000)
        header[:2] = b"MZ"
        struct.pack_into("<I", header, 0x3C, 0x100)
        header[0x100:0x104] = b"PE\0\0"
        struct.pack_into("<H", header, 0x114, 0xF0)
        struct.pack_into("<II", header, 0x100 + 24 + 0xF0 + 8, 0x1000, 0x1000)
        self.blocks[BASE] = header
        code = bytearray(b"\xcc" * 0x1000)
        for i, (text, at) in enumerate(eng.SIGNATURES.values()):
            where = 0x100 * (i + 1)
            raw = bytes(0 if b == "?" else int(b, 16) for b in text.split())
            code[where : where + len(raw)] = raw
            rel = GLOBALS + 8 * i - (CODE + where + at + 4)
            struct.pack_into("<i", code, where + at, rel)
        self.blocks[CODE] = code
        for address in (GLOBALS, WORLD, GAME_DATA, HOLDER, MENU, LOCK, PGD, FOLLOW):
            self.blocks[address] = bytearray(0x2000)
        self.blocks[LISTED] = bytearray(0x100)
        self.blocks[ENTRIES] = bytearray(0x1000)
        for i, a in enumerate((WORLD, GAME_DATA, HOLDER, MENU, LOCK)):
            self.put(GLOBALS + 8 * i, "Q", a)
        self.put(WORLD + eng.WORLD_PLAYER, "Q", PLAYER)
        self.put(WORLD + eng.WORLD_MAP_CHARACTERS, "Q", LISTED)
        self.put(LISTED + 8, "Q", ENTRIES)
        self.put(GAME_DATA + 0x10, "Q", PGD)
        for offset, v in ((eng.STATS_LEVEL, 12), (eng.STATS_SOULS, 345), (eng.STATS_HUMANITY, 2)):
            self.put(PGD + offset, "i", v)
        self.put(HOLDER + 0x60, "Q", FOLLOW)
        # Camera 4 m behind the player, looking along +z.
        self.put(FOLLOW + 0x10, "16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 2, -4, 1)
        self.character(PLAYER, 0, 500, 600, (0, 0, 0))
        self.character(BOSS, 1810800, 800, 813, (3, 0, 4))
        self.character(RAT, -1, 0, 60, (1, 0, 0))
        self.listed(BOSS, RAT)

    def put(self, address, fmt, *values):
        with self.lock:
            for start, block in self.blocks.items():
                if start <= address < start + len(block):
                    struct.pack_into("<" + fmt, block, address - start, *values)
                    return
        raise AssertionError(hex(address))

    def character(self, a, entity, hp, hp_max, position):
        self.blocks[a] = bytearray(0x1000)
        control, place, action = a + 0x400, a + 0x500, a + 0x600
        self.put(a, "Q", 0x141300000)
        self.put(a + eng.CHR_CONTROL, "Q", control)
        self.put(a + eng.CHR_ENTITY_ID, "i", entity)
        self.put(a + eng.CHR_HP, "ii", hp, hp_max)
        self.put(a + eng.CHR_STAMINA, "ii", 90, 100)
        self.put(a + eng.CHR_POISE, "ff", 20, 40)
        self.put(control + eng.CONTROL_OWNER, "Q", a)
        self.put(control + eng.CONTROL_POSITION, "Q", place)
        self.put(control + eng.CONTROL_ACTION, "Q", action)
        self.put(action + eng.ACTION_ANIMATION, "i", 3000)
        self.move(a, *position)

    def move(self, a, x, y, z):
        self.put(a + 0x500 + eng.POSITION_XYZ, "fff", x, y, z)

    def position(self, a):
        return struct.unpack("<fff", self.read(a + 0x500 + eng.POSITION_XYZ, 12))

    def listed(self, *addresses):
        self.put(LISTED, "i", len(addresses))
        for i, a in enumerate(addresses):
            self.put(ENTRIES + i * eng.MAP_ENTRY_SIZE, "Q", a)

    def read(self, address, size):
        with self.lock:
            for start, block in self.blocks.items():
                if start <= address and address + size <= start + len(block):
                    return bytes(block[address - start : address - start + size])
        raise ReadError(hex(address))

    def close(self):
        self.closed = True


class WalkingPad:
    """Moves the imitation player as the left stick says."""

    def __init__(self, game, side=1.0, speed=0.3):
        self.game, self.side, self.speed = game, side, speed
        self.log = []

    def left_stick(self, x, y):
        self.log.append(("ls", x, y))
        px, py, pz = self.game.position(PLAYER)
        self.game.move(PLAYER, px + x * self.side * self.speed, py, pz + y * self.speed)

    def right_stick(self, x, y): ...
    def trigger(self, name, value): ...
    def press(self, button):
        self.log.append(("press", button))

    def release(self, button): ...
    def reset(self):
        self.log.append(("reset",))


@pytest.fixture
def game():
    return FakeGame()


@pytest.fixture
def play(game):
    """Start a session on the imitation game and wait for its first state."""
    sessions = []

    def start(pad=None, **kwargs):
        s = Session(pad, connect=lambda: Engine(game), poll_s=0.005, **kwargs).start()
        sessions.append(s)
        until(lambda: s.status != "starting")
        return s

    yield start
    for s in sessions:
        s.close()


def until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


# -- process ---------------------------------------------------------------------------


def test_find_pid_ignores_launchers(tmp_path):
    for pid, argv in {
        "10": b"/usr/bin/reaper\0S:\\DarkSoulsRemastered.exe\0",
        "20": b"S:\\common\\DARK SOULS REMASTERED\\DarkSoulsRemastered.exe\0",
    }.items():
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "cmdline").write_bytes(argv)
    (tmp_path / "30").mkdir()
    (tmp_path / "self").mkdir()
    assert find_pid(proc=tmp_path) == 20
    assert find_pid("other.exe", proc=tmp_path) is None


def test_module_base():
    maps = "150001000-150002000 r-xp 0 0:0 1  /a b/DarkSoulsRemastered.exe\n"
    maps += "150000000-150001000 r--p 0 0:0 1  /a b/DarkSoulsRemastered.exe\n"
    assert module_base(maps) == 0x150000000
    assert module_base("") == DEFAULT_BASE


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
def test_linux_process_reads_another_process():
    code = (
        "import ctypes,sys; b=ctypes.create_string_buffer(b'praise the sun');"
        "print(ctypes.addressof(b),flush=True); sys.stdin.read()"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as child:
        address = int(child.stdout.readline())
        mem = LinuxProcess(child.pid)
        assert mem.read(address, 14) == b"praise the sun"
        for bad in (0, -1, 1 << 70):
            with pytest.raises(ReadError):
                mem.read(bad, 8)
        mem.close()
        mem.close()
        child.stdin.close()
    with pytest.raises(GameNotFound):
        LinuxProcess(child.pid)


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
def test_permission_error_says_what_to_do(monkeypatch):
    def refuse(*_):
        raise PermissionError

    monkeypatch.setattr("dsbench.xray.process.os.open", refuse)
    with pytest.raises(GameNotFound, match="ptrace_scope"):
        LinuxProcess(os.getpid())


# -- engine ----------------------------------------------------------------------------


def test_snapshot(game):
    snap = Engine(game).snapshot()
    assert snap.loaded
    assert snap.menu_open is False
    assert snap.locked_on is False
    assert (snap.player.hp, snap.player.hp_max, snap.player.stamina) == (500, 600, 90)
    assert (snap.stats.level, snap.stats.souls, snap.stats.humanity) == (12, 345, 2)
    assert snap.camera.forward == (0, 1)
    rat, boss = snap.characters
    assert (rat.hp, rat.distance, rat.bearing) == (0, 1.0, 90.0)
    assert (boss.entity_id, boss.distance) == (1810800, 5.0)
    assert boss.bearing == pytest.approx(math.degrees(math.atan2(3, 4)), abs=0.1)
    assert snap.find("nearest") is boss  # the rat is dead
    assert snap.find("1810800") is snap.find(boss.id) is boss
    assert snap.find("7") is None
    json.dumps(snap.to_dict(), allow_nan=False)


def test_animation_timer(game):
    now = [10.0]
    e = Engine(game, clock=lambda: now[0])
    e.snapshot()
    now[0] = 10.5
    assert e.snapshot().player.animation_s == 0.5
    game.put(PLAYER + 0x600 + eng.ACTION_ANIMATION, "i", 7)
    player = e.snapshot().player
    assert (player.animation, player.animation_s) == (7, 0)


def test_boss_dropped_from_the_list_is_kept_while_it_exists(game):
    e = Engine(game)
    e.snapshot()
    game.listed(RAT)
    assert e.snapshot().find("1810800")
    game.put(BOSS + 0x400 + eng.CONTROL_OWNER, "Q", 0)  # its memory was reused
    assert e.snapshot().find("1810800") is None


def test_not_loaded_and_bad_data(game):
    e = Engine(game)
    game.put(BOSS + 0x500 + eng.POSITION_XYZ, "f", math.nan)
    game.put(FOLLOW + 0x10, "f", 9.0)
    snap = e.snapshot()
    assert [c.entity_id for c in snap.characters] == [-1]
    assert snap.camera is None
    assert snap.characters[0].bearing is None
    game.put(WORLD + eng.WORLD_PLAYER, "Q", 0)
    snap = e.snapshot()
    assert not snap.loaded
    assert snap.characters == []
    del game.blocks[BASE]
    with pytest.raises(GameGone):
        e.snapshot()


def test_unsupported_version(game):
    game.blocks[CODE][0x100] = 0
    with pytest.raises(SignatureError, match=r"world \(0 matches\)"):
        Engine(game)
    game.blocks[BASE][0] = 0
    with pytest.raises(SignatureError, match="no executable"):
        Engine(game)


def test_stick_towards():
    camera = Camera((0, 0, 0), forward=(1, 0), right=(0, -1))
    assert stick_towards(camera, (0, 0, 0), (5, 9, 0)) == (0, 1)
    assert stick_towards(camera, (0, 0, 0), (0, 0, -2)) == (1, 0)
    assert stick_towards(camera, (0, 0, 0), (0, 3, 0)) == (0, 0)


# -- session ---------------------------------------------------------------------------


def test_events(game, play):
    s = play()
    seq = s.describe()["seq"]
    game.put(BOSS + 0x600 + eng.ACTION_ANIMATION, "i", 3004)
    (event,) = s.events(seq, wait_s=5)
    assert (event.kind, event.data["animation"]) == ("animation", 3004)
    game.put(BOSS + eng.CHR_HP, "i", 0)
    until(lambda: len(s.events(event.seq)) == 2)
    assert [e.kind for e in s.events(event.seq)] == ["hp", "died"]
    assert s.events(event.seq + 2, wait_s=0.01) == []


@pytest.mark.parametrize("side", [1.0, -1.0])
def test_approach_arrives_even_if_the_camera_is_mirrored(game, play, side):
    s = play(WalkingPad(game, side))
    game.move(BOSS, 9, 0, 3)
    until(lambda: s.state().find("1810800").distance > 9)
    assert s.approach("1810800", distance=1.5).result == "arrived"
    assert s.engine.mirror == side
    assert s.pad.log[-1] == ("reset",)


def test_approach_failures(game, play, monkeypatch):
    monkeypatch.setattr("dsbench.xray.session.STUCK_S", 0.1)
    s = play(WalkingPad(game, speed=0))
    assert s.approach("nobody").result == "target_lost"
    assert s.approach().result == "stuck"
    assert s.approach(timeout_s=0.05).result == "timeout"
    game.put(WORLD + eng.WORLD_PLAYER, "Q", 0)
    until(lambda: not s.state().loaded)
    assert s.approach().result == "not_loaded"


def test_perform_stops_when_hit_and_refuses_a_second_caller(game, play):
    focused = []
    s = play(WalkingPad(game), focus=lambda: focused.append(1))
    results = []
    wait = [Action.make("wait", "none", 1500)] * 4
    t = threading.Thread(target=lambda: results.append(s.perform(wait)))
    t.start()
    until(lambda: focused)
    with pytest.raises(Busy):
        s.perform(wait)
    game.put(PLAYER + eng.CHR_HP, "i", 300)
    t.join(5)
    assert (results[0].result, results[0].performed) == ("hit", 1)
    assert s.perform([Action.make("toggle_lock_on")]).result == "done"
    assert ("press", "RS") in s.pad.log
    with pytest.raises(ActionError):
        s.perform([])


def test_read_only_session_and_lost_game(game, play):
    s = play()
    with pytest.raises(NotReady, match="read-only"):
        s.approach()
    del game.blocks[BASE]
    until(lambda: "exited" in s.status)
    assert game.closed
    with pytest.raises(NotReady, match="exited"):
        s.state()


# -- server ----------------------------------------------------------------------------


@pytest.fixture
def ask(game, play):
    server = XrayServer(play(WalkingPad(game)), port=0, screen=lambda: b"jpeg")
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request(method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        if body is not None:
            headers = {"Content-Type": "application/json", **headers}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        reply = conn.getresponse()
        data = reply.read()
        conn.close()
        return reply.status, data if data == b"jpeg" else json.loads(data)

    yield request
    server.shutdown()
    server.server_close()


def test_server_reads(ask):
    assert ask("GET", "/")[1]["status"] == "in play"
    assert ask("GET", "/state")[1]["player"]["hp"] == 500
    assert ask("GET", "/events?since=0")[1]["events"][0]["kind"] == "loaded"
    assert ask("GET", "/screen") == (200, b"jpeg")


def test_server_controls(ask):
    status, reply = ask("POST", "/approach", {"target": "nearest", "distance": 1})
    assert (status, reply["result"]) == (200, "arrived")
    assert reply["state"]["loaded"]
    status, reply = ask("POST", "/act", {"actions": [{"type": "wait", "duration_ms": 100}]})
    assert (status, reply["result"], reply["performed"]) == (200, "done", 1)
    assert ask("POST", "/stop", {})[0] == 200


@pytest.mark.parametrize(
    ("method", "path", "body", "headers", "status"),
    [
        ("GET", "/nothing", None, {}, 404),
        ("GET", "/events?wait=nan", None, {}, 400),
        ("GET", "/state", None, {"Host": "evil.example:80"}, 403),
        ("POST", "/stop", {}, {"Content-Type": "text/plain"}, 400),
        ("POST", "/act", {"actions": [{"type": "fly"}]}, {}, 400),
        ("POST", "/act", {"actions": 1}, {}, 400),
        ("POST", "/act", [], {}, 400),
        ("POST", "/approach", {"distance": "far"}, {}, 400),
        ("POST", "/approach", {"stop_on_hit": "no"}, {}, 400),
    ],
)
def test_server_refuses(ask, method, path, body, headers, status):
    got, reply = ask(method, path, body, **headers)
    assert got == status
    assert reply["error"]


def test_server_ignores_a_caller_who_left():
    class Gone:
        def write(self, _):
            raise BrokenPipeError

    handler = _Handler.__new__(_Handler)
    handler.wfile, handler.path, handler.headers = Gone(), "/nothing", {"Host": "localhost:1"}
    handler.request_version, handler.requestline = "HTTP/1.1", "GET /nothing HTTP/1.1"
    handler.close_connection = False
    handler.do_GET()  # an error reply that cannot be delivered
    assert handler.close_connection


# -- command line ----------------------------------------------------------------------


def test_cli_state(game, monkeypatch, capsys):
    monkeypatch.setattr("dsbench.xray.session.open_game", lambda: game)
    assert main(["xray", "state"]) == 0
    assert json.loads(capsys.readouterr().out)["player"]["hp"] == 500
    assert game.closed


def test_cli_without_the_game(monkeypatch):
    def missing():
        raise GameNotFound("not running")

    monkeypatch.setattr("dsbench.xray.session.open_game", missing)
    with pytest.raises(SystemExit, match="not running"):
        main(["xray", "state"])


@pytest.mark.skipif(sys.platform != "linux", reason="Linux start-up order")
def test_cli_serve_will_not_plug_a_pad_into_a_running_game(monkeypatch):
    monkeypatch.setattr("dsbench.xray.process.find_pid", lambda: 1)
    with pytest.raises(SystemExit, match="already running"):
        main(["xray", "serve", "--port", "0"])
