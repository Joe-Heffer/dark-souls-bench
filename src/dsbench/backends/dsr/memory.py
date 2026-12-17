"""Optional read-only memory access for exact HP values.

Pixel reading (pixels.py) is the default state source. Memory reading is more
precise but depends on pointer chains that change between game versions, so
they live in the config file rather than in code. Each entry is:

    player_hp: {module_offset: 0x1C77E50, offsets: [0x68, 0x3E8], type: int32}

The address is resolved as: read pointer at module_base + module_offset, then
for each offset except the last, add it and dereference; add the last offset
and read the value. Only reads are performed; nothing is written.
"""

from __future__ import annotations

from typing import Any

PROCESS_NAME = "DarkSoulsRemastered.exe"


class MemoryReader:
    def __init__(self, chains: dict[str, dict[str, Any]], process_name: str = PROCESS_NAME):
        import pymem

        self.pm = pymem.Pymem(process_name)
        self.base = pymem.process.module_from_name(self.pm.process_handle, process_name).lpBaseOfDll
        self.chains = {k: v for k, v in chains.items() if v and v.get("module_offset") is not None}

    def available(self) -> list[str]:
        return sorted(self.chains)

    def _address(self, chain: dict[str, Any]) -> int:
        offsets = [int(o) for o in chain.get("offsets", [])]
        addr = self.pm.read_longlong(self.base + int(chain["module_offset"]))
        for off in offsets[:-1]:
            addr = self.pm.read_longlong(addr + off)
        return int(addr + (offsets[-1] if offsets else 0))

    def read(self, name: str) -> float | None:
        chain = self.chains.get(name)
        if chain is None:
            return None
        try:
            addr = self._address(chain)
            kind = chain.get("type", "int32")
            if kind == "float":
                return float(self.pm.read_float(addr))
            if kind == "uint8":
                return float(self.pm.read_uchar(addr))
            return float(self.pm.read_int(addr))
        except Exception:
            return None  # pointer not valid right now (loading screen, etc.)
