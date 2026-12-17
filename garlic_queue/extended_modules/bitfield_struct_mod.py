#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: Bitfield & Struct Layout Auditor (BITSTRUCT).

100% pure Python standard library — drop this single file into garlic-queue's
``modules/`` or ``garlic_queue/extended_modules/`` folder, or run standalone:
    python3 -I bitfield_struct_mod.py --self-test

Solves common multi-console decompilation / recompilation traps:
- PowerPC big-endian MSB-first bit numbering (Xbox 360 / PS3) vs. LSB-first (x86 / PS2 / ARM64)
- Hardware register bitfield decoding (PPC CR/XER/FPSCR, x87 CW/SW, MXCSR, IEEE-754 f32)
- 32-bit guest (X360/PS2/OG Xbox) vs. 64-bit host (x86-64/ARM64) C struct layout & pointer shift audits
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable

NAME = "Bitfield & Struct Auditor"
ABOUT = "Decode PPC/x86 bitfields & hardware registers; audit 32-bit vs 64-bit C struct layouts."
REQUEST_WORD = "BITSTRUCT"
_REQUEST_MAX = 400


def _killswitch_reason(settings: Any = None) -> str | None:
    """Fail-closed check against garlic-queue / suite Master Killswitch."""
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        val = os.environ.get(env_name, "").strip().lower()
        if val in ("1", "true", "yes", "on"):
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

    def __init__(
        self,
        word: str,
        solve: Callable[[str], str],
        how: str,
        rounds: int = 3,
        takes_room: bool = False,
    ) -> None:
        self.word = word
        self.solve = solve
        self.how = how
        self.rounds = rounds
        self.takes_room = takes_room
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


@dataclass(frozen=True)
class RegisterField:
    """One named bit-slice inside a hardware status/control register."""

    name: str
    lsb: int
    width: int
    meaning: str = ""


class BitfieldCodec:
    """Decodes bit slices in LSB-first or IBM/PowerPC MSB-first numbering and common CPU registers."""

    REGISTER_TABLES: dict[str, tuple[int, tuple[RegisterField, ...]]] = {
        "x87_cw": (
            16,
            (
                RegisterField("IM", 0, 1, "Invalid op mask"),
                RegisterField("DM", 1, 1, "Denormal mask"),
                RegisterField("ZM", 2, 1, "Zero-divide mask"),
                RegisterField("OM", 3, 1, "Overflow mask"),
                RegisterField("UM", 4, 1, "Underflow mask"),
                RegisterField("PM", 5, 1, "Precision mask"),
                RegisterField("PC", 8, 2, "Precision: 0=24b, 2=53b, 3=64b"),
                RegisterField("RC", 10, 2, "Rounding: 0=RN, 1=RD, 2=RU, 3=RZ"),
            ),
        ),
        "mxcsr": (
            32,
            (
                RegisterField("IE_PE", 0, 6, "Sticky flags IE..PE"),
                RegisterField("DAZ", 6, 1, "Denormals Are Zero"),
                RegisterField("MASKS", 7, 6, "Exception masks IM..PM"),
                RegisterField("RC", 13, 2, "Rounding: 0=RN, 1=RD, 2=RU, 3=RZ"),
                RegisterField("FTZ", 15, 1, "Flush To Zero"),
            ),
        ),
        "ppc_xer": (
            32,
            (
                RegisterField("BYTE_COUNT", 0, 7, "lswx/stswx byte count (IBM 25..31)"),
                RegisterField("CA", 29, 1, "Carry bit (IBM bit 2)"),
                RegisterField("OV", 30, 1, "Overflow bit (IBM bit 1)"),
                RegisterField("SO", 31, 1, "Summary Overflow (IBM bit 0)"),
            ),
        ),
        "ppc_fpscr": (
            32,
            (
                RegisterField("RN", 0, 2, "Rounding: 0=RN, 1=RZ, 2=+Inf, 3=-Inf (IBM 30..31)"),
                RegisterField("NI", 2, 1, "Non-IEEE mode (IBM bit 29)"),
                RegisterField("XE_VE", 3, 5, "Exception enables (IBM 24..28)"),
                RegisterField("FPRF", 15, 5, "FP Result Flags (IBM 12..16)"),
                RegisterField("FX_VX", 24, 8, "Summary/sticky exception bits (IBM 0..7)"),
            ),
        ),
        "f32": (
            32,
            (
                RegisterField("mantissa", 0, 23, "Explicit significand"),
                RegisterField("exponent", 23, 8, "Biased exponent (bias 127)"),
                RegisterField("sign", 31, 1, "Sign bit"),
            ),
        ),
    }

    @staticmethod
    def parse_int(raw: Any, label: str = "value") -> int:
        if isinstance(raw, bool) or raw is None:
            raise ValueError(f"{label} must be an integer or 0x hex string")
        if isinstance(raw, int):
            return raw
        text = str(raw).strip().replace("_", "")
        try:
            return int(text, 0)
        except ValueError:
            raise ValueError(f"{label} is not a valid integer: {raw!r}") from None

    def extract_slice(
        self,
        value: int,
        start_bit: int,
        end_bit: int,
        *,
        width: int = 32,
        numbering: str = "lsb",
    ) -> dict[str, Any]:
        """Extract inclusive bit slice [start_bit..end_bit] under 'lsb' or 'ppc'/'msb' numbering."""
        if width not in (8, 16, 32, 64):
            raise ValueError("width must be 8, 16, 32, or 64")
        num = numbering.strip().lower()
        if num not in ("lsb", "msb", "ppc", "ibm"):
            raise ValueError("numbering must be 'lsb' or 'ppc'/'msb'")
        mask_full = (1 << width) - 1
        uval = value & mask_full
        if num == "lsb":
            lo, hi = min(start_bit, end_bit), max(start_bit, end_bit)
            if lo < 0 or hi >= width:
                raise ValueError(f"bit range {lo}..{hi} out of bounds for {width}-bit word")
            bit_len = hi - lo + 1
            extracted = (uval >> lo) & ((1 << bit_len) - 1)
            c_expr = f"((val >> {lo}) & 0x{(1 << bit_len) - 1:X}u)"
        else:
            ms, me = start_bit, end_bit
            if not (0 <= ms <= me < width):
                raise ValueError(f"PPC/MSB range {ms}..{me} must satisfy 0 <= start <= end < {width}")
            bit_len = me - ms + 1
            shift = (width - 1) - me
            extracted = (uval >> shift) & ((1 << bit_len) - 1)
            c_expr = f"((val >> {shift}) & 0x{(1 << bit_len) - 1:X}u)"
        signed = extracted - (1 << bit_len) if (extracted & (1 << (bit_len - 1))) else extracted
        return {
            "input_hex": f"0x{uval:0{width // 4}X}",
            "numbering": "ppc_msb" if num != "lsb" else "lsb",
            "bits": f"{start_bit}..{end_bit}",
            "bit_len": bit_len,
            "unsigned": extracted,
            "hex": f"0x{extracted:X}",
            "signed": signed,
            "c_expr": c_expr,
        }

    def decode_register(self, reg: str, value: int) -> dict[str, Any]:
        """Decode a named CPU/FPU register word into its fields."""
        key = reg.strip().lower()
        if key == "ppc_cr":
            uval = value & 0xFFFFFFFF
            fields = {}
            for idx in range(8):
                nib = (uval >> (28 - 4 * idx)) & 0xF
                flags = "".join(
                    ch for bit, ch in ((8, "LT"), (4, "GT"), (2, "EQ"), (1, "SO")) if nib & bit
                ) or "0"
                fields[f"CR{idx}"] = f"0x{nib:X} ({flags})"
            return {"register": "ppc_cr", "value_hex": f"0x{uval:08X}", "fields": fields}
        if key not in self.REGISTER_TABLES:
            known = ", ".join(sorted(list(self.REGISTER_TABLES) + ["ppc_cr"]))
            raise ValueError(f"unknown register {reg!r}; choose one of: {known}")
        width, table = self.REGISTER_TABLES[key]
        uval = value & ((1 << width) - 1)
        decoded: dict[str, Any] = {}
        for f in table:
            v = (uval >> f.lsb) & ((1 << f.width) - 1)
            decoded[f.name] = {"value": v, "hex": f"0x{v:X}", "meaning": f.meaning}
        return {"register": key, "value_hex": f"0x{uval:0{width // 4}X}", "fields": decoded}


@dataclass(frozen=True)
class FieldLayout:
    """Computed offset, size, and alignment of one C struct member."""

    name: str
    ctype: str
    offset: int
    size: int
    align: int


class StructLayoutAuditor:
    """Compares 32-bit console guest vs. 64-bit host C struct layouts and pointer shifts."""

    BASE_TYPES: dict[str, tuple[int, int]] = {
        "bool": (1, 1),
        "char": (1, 1),
        "i8": (1, 1),
        "u8": (1, 1),
        "i16": (2, 2),
        "u16": (2, 2),
        "i32": (4, 4),
        "u32": (4, 4),
        "f32": (4, 4),
        "i64": (8, 8),
        "u64": (8, 8),
        "f64": (8, 8),
        "vec128": (16, 16),
    }

    @classmethod
    def _type_info(cls, ctype: str, ptr_size: int) -> tuple[int, int]:
        raw = ctype.strip()
        arr_match = re.fullmatch(r"(.+?)\[(\d+)\]", raw)
        count = 1
        if arr_match:
            raw = arr_match.group(1).strip()
            count = int(arr_match.group(2))
            if count <= 0 or count > 1_000_000:
                raise ValueError(f"invalid array count in {ctype!r}")
        low = raw.lower()
        if low in ("ptr", "void*", "char*", "pointer") or low.endswith("*"):
            sz, al = ptr_size, ptr_size
        elif low in cls.BASE_TYPES:
            sz, al = cls.BASE_TYPES[low]
        else:
            raise ValueError(
                f"unknown field type {ctype!r}; use u8/i8/u16/i16/u32/i32/f32/u64/i64/f64/vec128/ptr or type[N]"
            )
        return sz * count, al

    def layout(
        self,
        fields: list[list[str] | tuple[str, str]],
        *,
        ptr_size: int = 4,
        pack: int = 0,
    ) -> dict[str, Any]:
        if not fields or len(fields) > 256:
            raise ValueError("fields must contain 1..256 [name, type] pairs")
        if pack not in (0, 1, 2, 4, 8, 16):
            raise ValueError("pack must be 0 (natural) or 1, 2, 4, 8, 16")
        offset = 0
        max_align = 1
        out: list[dict[str, Any]] = []
        for item in fields:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("each field must be [name, type]")
            fname, ftype = str(item[0]).strip(), str(item[1]).strip()
            if not fname:
                raise ValueError("field name cannot be empty")
            sz, al = self._type_info(ftype, ptr_size)
            eff_al = min(al, pack) if pack else al
            if offset % eff_al:
                offset += eff_al - (offset % eff_al)
            out.append(asdict(FieldLayout(fname, ftype, offset, sz, eff_al)))
            offset += sz
            max_align = max(max_align, eff_al)
        total = offset + ((max_align - (offset % max_align)) % max_align)
        return {"ptr_bits": ptr_size * 8, "pack": pack, "size": total, "align": max_align, "fields": out}

    def audit_32_vs_64(
        self,
        fields: list[list[str] | tuple[str, str]],
        *,
        pack: int = 0,
    ) -> dict[str, Any]:
        l32 = self.layout(fields, ptr_size=4, pack=pack)
        l64 = self.layout(fields, ptr_size=8, pack=pack)
        drifts = []
        for a, b in zip(l32["fields"], l64["fields"]):
            if a["offset"] != b["offset"] or a["size"] != b["size"]:
                drifts.append(
                    {
                        "field": a["name"],
                        "guest32_off": f"0x{a['offset']:X}",
                        "host64_off": f"0x{b['offset']:X}",
                        "delta": b["offset"] - a["offset"],
                    }
                )
        return {
            "guest32_size": l32["size"],
            "host64_size": l64["size"],
            "size_delta": l64["size"] - l32["size"],
            "pointer_drift_count": len(drifts),
            "drifts": drifts,
            "recommendation": (
                "Keep guest 32-bit offsets via uint32_t guest handles/offsets (be<uint32_t> on PPC) "
                "instead of raw host pointers."
                if drifts
                else "Layout matches identically between 32-bit guest and 64-bit host."
            ),
        }


def _solve_line(request: str) -> str:
    """Compact ask-loop parser for BITSTRUCT."""
    text = request.strip()
    if not text:
        raise ValueError("provide JSON or 'reg <name> <hex>' / 'slice <hex> <start> <end> [ppc|lsb]'")
    codec = BitfieldCodec()
    auditor = StructLayoutAuditor()
    if text.startswith("{"):
        data = json.loads(text)
        if "fields" in data:
            return json.dumps(auditor.audit_32_vs_64(data["fields"], pack=int(data.get("pack", 0))), separators=(",", ":"))
        if "register" in data:
            return json.dumps(codec.decode_register(data["register"], codec.parse_int(data["value"])), separators=(",", ":"))
        return json.dumps(
            codec.extract_slice(
                codec.parse_int(data["value"]),
                int(data["start"]),
                int(data["end"]),
                width=int(data.get("width", 32)),
                numbering=str(data.get("numbering", "lsb")),
            ),
            separators=(",", ":"),
        )
    parts = text.split()
    cmd = parts[0].lower()
    if cmd == "reg" and len(parts) >= 3:
        return json.dumps(codec.decode_register(parts[1], codec.parse_int(parts[2])), separators=(",", ":"))
    if cmd == "slice" and len(parts) >= 4:
        num = parts[4] if len(parts) >= 5 else "lsb"
        width = int(parts[5]) if len(parts) >= 6 else 32
        return json.dumps(
            codec.extract_slice(codec.parse_int(parts[1]), int(parts[2]), int(parts[3]), width=width, numbering=num),
            separators=(",", ":"),
        )
    raise ValueError("use 'reg <x87_cw|mxcsr|ppc_cr|ppc_xer|ppc_fpscr|f32> <hex>' or 'slice <hex> <start> <end> [ppc|lsb]'")


HOW = (
    "`BITSTRUCT: reg <x87_cw|mxcsr|ppc_cr|ppc_xer|ppc_fpscr|f32> <hex>` or "
    '`BITSTRUCT: slice <hex> <start> <end> [ppc|lsb]` or JSON `{"fields":[["p","ptr"],["x","u32"]]}`'
)


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(REQUEST_WORD, _solve_line, HOW, rounds=4)


TOOLS = [
    {
        "name": "bitfield_decode",
        "description": "Decode LSB or PowerPC MSB-first bit slices, or CPU registers (x87_cw, mxcsr, ppc_cr, ppc_xer, ppc_fpscr, f32).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "value": {"type": "string", "description": "Integer or 0x hex word"},
                "register": {"type": "string", "description": "Optional register name"},
                "start": {"type": "integer"},
                "end": {"type": "integer"},
                "width": {"type": "integer"},
                "numbering": {"type": "string", "enum": ["lsb", "ppc", "msb"]},
            },
            "required": ["value"],
        },
    },
    {
        "name": "struct_layout_audit",
        "description": "Compare 32-bit console guest vs. 64-bit host C struct offsets, padding, and pointer drift.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fields": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                "pack": {"type": "integer"},
            },
            "required": ["fields"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    args = args or {}
    if name == "bitfield_decode":
        codec = BitfieldCodec()
        val = codec.parse_int(args.get("value"))
        if args.get("register"):
            return codec.decode_register(str(args["register"]), val)
        if "start" not in args or "end" not in args:
            raise ValueError("provide either 'register' or both 'start' and 'end' bit indices")
        return codec.extract_slice(
            val,
            int(args["start"]),
            int(args["end"]),
            width=int(args.get("width", 32)),
            numbering=str(args.get("numbering", "lsb")),
        )
    if name == "struct_layout_audit":
        return StructLayoutAuditor().audit_32_vs_64(
            list(args.get("fields") or []),
            pack=int(args.get("pack", 0)),
        )
    raise ValueError(f"unknown tool {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=ABOUT)
    parser.add_argument("--self-test", action="store_true", help="Run built-in verification checks")
    parser.add_argument("--reg", default="", help="Decode register name")
    parser.add_argument("--value", default="0x027F", help="Register/word value")
    ns = parser.parse_args(argv)
    if ns.self_test:
        c = BitfieldCodec()
        r1 = c.extract_slice(0x80000001, 0, 0, width=32, numbering="ppc")
        assert r1["unsigned"] == 1
        r2 = c.decode_register("ppc_xer", 0x20000000)
        assert r2["fields"]["CA"]["value"] == 1
        a = StructLayoutAuditor().audit_32_vs_64([["vtable", "ptr"], ["flags", "u32"]])
        assert a["pointer_drift_count"] == 2
        print("BITSTRUCT_SELFTEST_OK")
        return 0
    if ns.reg:
        print(json.dumps(call("bitfield_decode", {"register": ns.reg, "value": ns.value}), indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
