"""Read-Only, Size-Capped (<= 64 KB) Console Executable & Asset Container Header Inspector."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


class ConsoleAssetInspector:
    """Identifies XEX2, XBE, ELF32/64, PS3 SELF/SCE, PS4/PS5 PKG, XWB WaveBank, PS2 VAG, and Zlib headers safely."""

    MAX_BYTES = 64 * 1024

    def inspect_bytes(self, data: bytes) -> dict[str, Any]:
        head = data[: self.MAX_BYTES]
        if head.startswith(b"XEX2") or head.startswith(b"XEX1"):
            return {"kind": "xbox360_xex", "magic": head[:4].decode("ascii"), "endian": "big", "arch_hint": "PPC32 Xenon"}
        if head.startswith(b"XBEH"):
            return {"kind": "og_xbox_xbe", "magic": "XBEH", "endian": "little", "arch_hint": "x86_32 Pentium III"}
        if head.startswith(b"\x7fELF") and len(head) >= 20:
            bits = 64 if head[4] == 2 else 32
            endian = "big" if head[5] == 2 else "little"
            e_machine = int.from_bytes(head[18:20], endian)
            arch_map = {20: "PPC32", 21: "PPC64", 23: "Cell_SPU", 8: "MIPS (PS2/N64)", 42: "SuperH (Dreamcast)", 62: "x86_64 (PS4/PS5/PC)", 183: "ARM64 (Switch)"}
            return {"kind": f"elf{bits}", "endian": endian, "e_machine": e_machine, "arch_hint": arch_map.get(e_machine, f"machine_{e_machine}")}
        if head.startswith(b"SCE\x00"):
            return {"kind": "ps3_self_or_prx", "endian": "big", "note": "Encrypted/signed SCE container"}
        if head.startswith(b"\x7fCNT") or head.startswith(b"\x7fPKG"):
            return {"kind": "playstation_pkg", "magic": head[:4].decode("latin1")}
        if head.startswith(b"WBND") or head.startswith(b"DNBW"):
            return {"kind": "xbox360_xact_wavebank", "endian": "big" if head.startswith(b"DNBW") else "little"}
        if head.startswith(b"VAGp"):
            return {"kind": "ps2_vag_adpcm", "endian": "big"}
        if head.startswith((b"\x78\x9c", b"\x78\xda", b"\x78\x01")):
            return {"kind": "zlib_stream"}
        return {"kind": "unknown", "magic_hex": head[:8].hex()}

    def inspect_file(self, path: str | Path) -> dict[str, Any]:
        p = Path(path)
        if not p.is_file():
            return {"ok": False, "error": f"file_not_found:{p}"}
        with p.open("rb") as f:
            raw = f.read(self.MAX_BYTES)
        return {"ok": True, "file": p.name, "size_bytes": p.stat().st_size, **self.inspect_bytes(raw)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Inspect console binary/asset headers read-only.")
    p.add_argument("file", nargs="?", default="")
    a = p.parse_args()
    ins = ConsoleAssetInspector()
    print(json.dumps(ins.inspect_file(a.file) if a.file else ins.inspect_bytes(b"XEX2\x00\x00\x00\x00"), indent=2))
