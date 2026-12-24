"""Read-only access to the memory of the running game."""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path
from typing import Any, Protocol

PROCESS_NAME = "DarkSoulsRemastered.exe"
# The executable's preferred base. Wine loads it there; Windows may not.
DEFAULT_BASE = 0x140000000


class GameNotFound(RuntimeError):
    """The game is not running, or its memory cannot be opened."""


class ReadError(RuntimeError):
    """An address could not be read."""


class ProcessMemory(Protocol):
    base: int  # where the game's executable is loaded

    def read(self, address: int, size: int) -> bytes:
        """Exactly `size` bytes, or ReadError."""

    def close(self) -> None: ...


def find_pid(name: str = PROCESS_NAME, proc: Path = Path("/proc")) -> int | None:
    """The process whose own program is `name`.

    Steam's launcher processes also have the path of the game among their
    arguments, so only the first argument counts.
    """
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv0 = (entry / "cmdline").read_bytes().split(b"\0", 1)[0]
        except OSError:
            continue  # it exited, or belongs to someone else
        program = argv0.decode("utf-8", "replace").replace("\\", "/").rsplit("/", 1)[-1]
        if program.lower() == name.lower():
            return int(entry.name)
    return None


def module_base(maps: str, name: str = PROCESS_NAME) -> int:
    """Where `name` is mapped, from the text of /proc/<pid>/maps."""
    starts = [
        int(line.split("-", 1)[0], 16)
        for line in maps.splitlines()
        if line.lower().endswith("/" + name.lower())
    ]
    return min(starts, default=DEFAULT_BASE)


class LinuxProcess:
    """The game under Proton, read through /proc/<pid>/mem (opened read-only)."""

    def __init__(self, pid: int, name: str = PROCESS_NAME):
        self.pid = pid
        try:
            self.base = module_base(Path(f"/proc/{pid}/maps").read_text("utf-8", "replace"), name)
            self._fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)
        except PermissionError as exc:
            raise GameNotFound(
                f"not allowed to read the memory of process {pid}. If "
                "/proc/sys/kernel/yama/ptrace_scope is not 0, `sudo sysctl "
                "kernel.yama.ptrace_scope=0` allows it until the next restart"
            ) from exc
        except OSError as exc:
            raise GameNotFound(f"process {pid} has gone") from exc

    def read(self, address: int, size: int) -> bytes:
        try:
            data = os.pread(self._fd, size, address)
        except (OSError, OverflowError, ValueError) as exc:
            raise ReadError(f"cannot read {size} bytes at {address:#x}") from exc
        if len(data) != size:
            raise ReadError(f"cannot read {size} bytes at {address:#x}")
        return data

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1


class WindowsProcess:  # pragma: no cover - needs Windows
    """The game on Windows, read with pymem."""

    def __init__(self, name: str = PROCESS_NAME):
        import pymem

        try:
            self._pm: Any = pymem.Pymem(name)
            module = pymem.process.module_from_name(self._pm.process_handle, name)
        except Exception as exc:
            raise GameNotFound(f"cannot open {name}: {exc}") from exc
        self.base = int(module.lpBaseOfDll)

    def read(self, address: int, size: int) -> bytes:
        try:
            data = bytes(self._pm.read_bytes(address, size))
        except Exception as exc:
            raise ReadError(f"cannot read {size} bytes at {address:#x}") from exc
        if len(data) != size:
            raise ReadError(f"cannot read {size} bytes at {address:#x}")
        return data

    def close(self) -> None:
        self._pm.close_process()


def open_game() -> ProcessMemory:
    if sys.platform == "win32":  # pragma: no cover
        return WindowsProcess()
    pid = find_pid()
    if pid is None:
        raise GameNotFound(f"{PROCESS_NAME} is not running")
    return LinuxProcess(pid)


def unpack(fmt: str, data: bytes, offset: int = 0) -> Any:
    """One little-endian value from a block of memory."""
    return struct.unpack_from("<" + fmt, data, offset)[0]
