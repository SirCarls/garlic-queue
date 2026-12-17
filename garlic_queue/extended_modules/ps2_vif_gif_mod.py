#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PS2 VIFcode & GIFtag Packet Decoder (PS2PKT).

100% pure Python standard library — drop directly into garlic-queue's ``modules/``
or ``garlic_queue/extended_modules/``, or run standalone:
    python3 -I ps2_vif_gif_mod.py --self-test

Decodes PlayStation 2 Emotion Engine VIF 32-bit packet commands (including UNPACK
vn/vl/usn/flg/m formats) and 128-bit GS GIFtag headers (NLOOP/EOP/PRE/PRIM/FLG/REGS).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

NAME = "PS2 VIF & GIF Decoder"
ABOUT = "Decode PS2 VIFcode (UNPACK/MSCAL/DIRECT) words & 128-bit GS GIFtag headers."
REQUEST_WORD = "PS2PKT"
_REQUEST_MAX = 400


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = []
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.append(Path(str(dp)))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 3) -> None:
        self.word, self.solve, self.how, self.rounds = word, solve, how, rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(
            r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$"
        )

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self) -> str:
        return (
            "You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; "
            "you get the result back and can then answer or use it again. If you don't need it, just answer.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        match = self._request.search(answer or "")
        req = match.group(1).strip().strip('`*"').strip() if match else ""
        return req[:_REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return request[:80]

    def run(self, request: str, room: int | None = None) -> str:
        prefix = f"{self.word}_RESULT: "
        try:
            res = self.solve(request)
        except ValueError as exc:
            res = f"not done: {exc}. Fix the request, or answer without it."
        out = prefix + str(res)
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


class VifCommandDecoder:
    """Decodes 32-bit PS2 VIFcode command words (EE User's Manual Ch. 5)."""

    SIMPLE_CMDS: dict[int, str] = {
        0x00: "NOP",
        0x01: "STCYCL",
        0x02: "OFFSET",
        0x03: "BASE",
        0x04: "ITOP",
        0x05: "STMOD",
        0x06: "MSKPATH3",
        0x07: "MARK",
        0x10: "FLUSHE",
        0x11: "FLUSH",
        0x13: "FLUSHA",
        0x14: "MSCAL",
        0x15: "MSCALF",
        0x17: "MSCNT",
        0x20: "STMASK",
        0x30: "STROW",
        0x31: "STCOL",
        0x4A: "MPG",
        0x50: "DIRECT",
        0x51: "DIRECTHL",
    }
    VN_NAMES = {0: "S", 1: "V2", 2: "V3", 3: "V4"}
    VL_BITS = {0: 32, 1: 16, 2: 8, 3: 5}

    @classmethod
    def decode(cls, word_raw: Any) -> dict[str, Any]:
        word = int(str(word_raw).strip(), 0) if not isinstance(word_raw, int) else word_raw
        word &= 0xFFFFFFFF
        cmd_raw = (word >> 24) & 0xFF
        irq = bool(cmd_raw & 0x80)
        cmd = cmd_raw & 0x7F
        num = (word >> 16) & 0xFF
        imm = word & 0xFFFF
        if (cmd & 0x60) == 0x60:
            vn = (cmd >> 2) & 0x3
            vl = cmd & 0x3
            masked = bool(cmd & 0x10)
            addr = imm & 0x3FF
            usn = bool((imm >> 14) & 1)
            flg = bool((imm >> 15) & 1)
            fmt = "V4-5" if (vn == 3 and vl == 3) else f"{cls.VN_NAMES[vn]}-{cls.VL_BITS[vl]}"
            return {
                "word_hex": f"0x{word:08X}",
                "op": "UNPACK",
                "format": fmt,
                "num": num if num else 256,
                "vu_addr_qwords": f"0x{addr:03X}",
                "unsigned_zero_ext": usn,
                "add_tops_flg": flg,
                "masked_m": masked,
                "irq": irq,
            }
        name = cls.SIMPLE_CMDS.get(cmd, f"UNKNOWN_0x{cmd:02X}")
        extra: dict[str, Any] = {}
        if name == "STCYCL":
            extra = {"CL": imm & 0xFF, "WL": (imm >> 8) & 0xFF}
        elif name in ("DIRECT", "DIRECTHL"):
            extra = {"qwords": imm if imm else 65536}
        return {
            "word_hex": f"0x{word:08X}",
            "op": name,
            "cmd_hex": f"0x{cmd:02X}",
            "num": num,
            "imm_hex": f"0x{imm:04X}",
            "irq": irq,
            **extra,
        }


class GifTagDecoder:
    """Decodes 128-bit PS2 GS GIFtag headers (lo64 + hi64)."""

    FLG_NAMES = {0: "PACKED", 1: "REGLIST", 2: "IMAGE", 3: "DISABLE"}
    REG_NAMES = {
        0x0: "PRIM",
        0x1: "RGBAQ",
        0x2: "ST",
        0x3: "UV",
        0x4: "XYZF2",
        0x5: "XYZ2",
        0x6: "TEX0_1",
        0x7: "TEX0_2",
        0x8: "CLAMP_1",
        0x9: "CLAMP_2",
        0xA: "FOG",
        0xC: "XYZF3",
        0xD: "XYZ3",
        0xE: "A+D",
        0xF: "NOP",
    }

    @classmethod
    def decode(cls, lo64_raw: Any, hi64_raw: Any) -> dict[str, Any]:
        lo = (int(str(lo64_raw).strip(), 0) if not isinstance(lo64_raw, int) else lo64_raw) & 0xFFFFFFFFFFFFFFFF
        hi = (int(str(hi64_raw).strip(), 0) if not isinstance(hi64_raw, int) else hi64_raw) & 0xFFFFFFFFFFFFFFFF
        nloop = lo & 0x7FFF
        eop = bool((lo >> 15) & 1)
        pre = bool((lo >> 46) & 1)
        prim = (lo >> 47) & 0x7FF
        flg = (lo >> 58) & 0x3
        nreg = (lo >> 60) & 0xF
        nreg_eff = 16 if nreg == 0 else nreg
        regs = [cls.REG_NAMES.get((hi >> (4 * i)) & 0xF, f"0x{(hi >> (4 * i)) & 0xF:X}") for i in range(nreg_eff)]
        return {
            "lo64": f"0x{lo:016X}",
            "hi64": f"0x{hi:016X}",
            "NLOOP": nloop,
            "EOP": eop,
            "PRE": pre,
            "PRIM_hex": f"0x{prim:03X}",
            "FLG": cls.FLG_NAMES[flg],
            "NREG": nreg_eff,
            "REGS": regs,
        }


def _solve_line(request: str) -> str:
    text = request.strip()
    if text.startswith("{"):
        d = json.loads(text)
        if "word" in d:
            return json.dumps(VifCommandDecoder.decode(d["word"]), separators=(",", ":"))
        return json.dumps(GifTagDecoder.decode(d["lo64"], d["hi64"]), separators=(",", ":"))
    parts = text.split()
    if len(parts) == 2 and parts[0].lower() == "vif":
        return json.dumps(VifCommandDecoder.decode(parts[1]), separators=(",", ":"))
    if len(parts) == 3 and parts[0].lower() == "gif":
        return json.dumps(GifTagDecoder.decode(parts[1], parts[2]), separators=(",", ":"))
    raise ValueError("use 'vif <0x32bit>' or 'gif <0xlo64> <0xhi64>'")


HOW = "`PS2PKT: vif 0x6C048000` decodes a 32-bit VIFcode; `PS2PKT: gif 0x1000000000008004 0x000000000000000E` decodes a 128-bit GIFtag"


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(REQUEST_WORD, _solve_line, HOW, rounds=4)


TOOLS = [
    {
        "name": "ps2_decode_vif_cmd",
        "description": "Decode a 32-bit PS2 Emotion Engine VIFcode word (including UNPACK vn/vl/usn/flg/m).",
        "inputSchema": {
            "type": "object",
            "properties": {"word": {"type": "string"}},
            "required": ["word"],
        },
    },
    {
        "name": "ps2_decode_gif_tag",
        "description": "Decode a 128-bit PS2 GS GIFtag (lo64 + hi64) into NLOOP, EOP, PRE, PRIM, FLG, and REGS.",
        "inputSchema": {
            "type": "object",
            "properties": {"lo64": {"type": "string"}, "hi64": {"type": "string"}},
            "required": ["lo64", "hi64"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    args = args or {}
    if name == "ps2_decode_vif_cmd":
        return VifCommandDecoder.decode(args.get("word"))
    if name == "ps2_decode_gif_tag":
        return GifTagDecoder.decode(args.get("lo64"), args.get("hi64"))
    raise ValueError(f"unknown tool {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=ABOUT)
    parser.add_argument("--self-test", action="store_true")
    ns = parser.parse_args(argv)
    if ns.self_test:
        v = VifCommandDecoder.decode("0x6C048000")
        assert v["op"] == "UNPACK" and v["format"] == "V4-32" and v["num"] == 4 and v["add_tops_flg"]
        g = GifTagDecoder.decode("0x1000000000008004", "0x000000000000000E")
        assert g["NLOOP"] == 4 and g["EOP"] and g["FLG"] == "PACKED" and g["REGS"] == ["A+D"]
        print("PS2PKT_SELFTEST_OK")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
