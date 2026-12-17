"""Drop-In Extended Module: Xbox 360 Xenos HDR/Tiling/Endian, XEX2 Header Inspector & VMX128 lvlx/lvrx Reference.

Pure Python standard library — satisfies the full `garlic_queue/modules.py` + MCP `TOOLS` contract
with zero external dependencies and zero reserved-word/tool clashes.

IMPORTANT HONESTY BOUNDARY:
- Deterministic format/header math (XEX2 header parsing, Xenos endian swaps, 7e3/6e4 float decode,
  3D tiling offsets) is exact software reference math.
- Silicon-dependent behaviors (VMX128 `lvlx`/`lvrx` unaligned loads) are explicitly stamped
  `"Software Reference — Hardware Not assessed (verify on --on x360)"`.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import struct
from typing import Any, Callable

NAME = "X360 Xenos & XEX2 Helper"
ABOUT = "Decode Xenos 7e3/6e4 HDR floats, 3D tiling, endian swaps, XEX2 headers & lvlx/lvrx ref."
REQUEST_WORD = "X360XENOS"
_TOOL_NAME = "x360_xenos_reference"
_REQUEST_MAX = 400

XEX2_OPT_HEADERS: dict[int, str] = {
    0x000002FF: "RESOURCE_INFO",
    0x000003FF: "BASE_FILE_FORMAT",
    0x000005FF: "DELTA_PATCH_DESCRIPTOR",
    0x000080FF: "BOUNDING_PATH",
    0x00008105: "DEVICE_ID",
    0x00010001: "ORIGINAL_BASE_ADDRESS",
    0x00010100: "ENTRY_POINT",
    0x00010201: "IMAGE_BASE_ADDRESS",
    0x000103FF: "IMPORT_LIBRARIES",
    0x00018002: "CHECKSUM_TIMESTAMP",
    0x00018102: "ENABLED_FOR_CALLCAP",
    0x00018200: "ENABLED_FOR_FASTCAP",
    0x000183FF: "ORIGINAL_PE_NAME",
    0x000200FF: "STATIC_LIBRARIES",
    0x00020104: "TLS_INFO",
    0x00020200: "DEFAULT_STACK_SIZE",
    0x00020301: "DEFAULT_FILESYSTEM_CACHE_SIZE",
    0x00020401: "DEFAULT_HEAP_SIZE",
    0x00030000: "PAGE_HEAP_SIZE_AND_FLAGS",
    0x00040006: "SYSTEM_FLAGS",
    0x00040404: "EXECUTION_INFO",
    0x000406FF: "GAME_RATINGS",
    0x00040704: "LAN_KEY",
    0x000408FF: "XBOX360_LOGO",
    0x000409FF: "MULTIDISC_MEDIA_IDS",
    0x00040AFF: "ALTERNATE_TITLE_IDS",
    0x00040BFF: "ADDITIONAL_TITLE_MEMORY",
    0x0000E104: "EXPORTS_BY_NAME",
}


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = [Path.cwd()]
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.insert(0, Path(home))
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.insert(0, Path(str(dp)))
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


def decode_xenos_7e3(raw_10bit: int) -> float:
    """Decode Xbox 360 Xenos unsigned 10-bit 7e3 HDR float (3-bit exp, 7-bit mantissa, bias=3)."""
    v = int(raw_10bit) & 0x3FF
    exp = (v >> 7) & 0x7
    mant = v & 0x7F
    if exp == 0:
        return mant / 512.0
    return (1.0 + mant / 128.0) * math.ldexp(1.0, exp - 3)


def decode_xenos_6e4(raw_10bit: int) -> float:
    """Decode Xbox 360 Xenos unsigned 10-bit 6e4 float (4-bit exp, 6-bit mantissa, bias=7)."""
    v = int(raw_10bit) & 0x3FF
    exp = (v >> 6) & 0xF
    mant = v & 0x3F
    if exp == 0:
        return (mant / 64.0) * math.ldexp(1.0, -6)
    return (1.0 + mant / 64.0) * math.ldexp(1.0, exp - 7)


def decode_xenos_2_10_10_10_float(packed_u32: int) -> dict[str, Any]:
    """Decode a 32-bit Xenos 2_10_10_10_FLOAT (R=7e3, G=7e3, B=7e3, A=2-bit UNORM) word."""
    u = int(packed_u32) & 0xFFFFFFFF
    return {
        "format": "XENOS_2_10_10_10_FLOAT_7E3",
        "packed_hex": f"0x{u:08X}",
        "rgba": [
            decode_xenos_7e3(u & 0x3FF),
            decode_xenos_7e3((u >> 10) & 0x3FF),
            decode_xenos_7e3((u >> 20) & 0x3FF),
            ((u >> 30) & 0x3) / 3.0,
        ],
        "provenance": "Exact Xenos 7e3 bit-format reference",
    }


def xenos_pwl_gamma_to_linear(val_0_to_1: float) -> float:
    """Approximate Xbox 360 Xenos piecewise-linear (PWL) gamma decode (4-segment hardware curve)."""
    x = max(0.0, min(1.0, float(val_0_to_1)))
    if x < 0.5:
        return x * 0.25
    if x < 0.75:
        return 0.125 + (x - 0.5) * 0.5
    if x < 0.875:
        return 0.25 + (x - 0.75) * 2.0
    return 0.5 + (x - 0.875) * 4.0


def xenos_endian_swap(data: bytes, mode: str) -> bytes:
    """Apply Xenos GPU fetch endian-swap modes: NONE, 8IN16, 8IN32, or 8IN16_IN32."""
    m = str(mode or "NONE").strip().upper().replace("-", "_")
    raw = bytes(data)
    if m in ("NONE", "0"):
        return raw
    if m in ("8IN16", "1"):
        if len(raw) % 2 != 0:
            raise ValueError("8IN16 swap requires even byte length.")
        out = bytearray(len(raw))
        for i in range(0, len(raw), 2):
            out[i], out[i + 1] = raw[i + 1], raw[i]
        return bytes(out)
    if m in ("8IN32", "2"):
        if len(raw) % 4 != 0:
            raise ValueError("8IN32 swap requires 4-byte aligned length.")
        out = bytearray(len(raw))
        for i in range(0, len(raw), 4):
            out[i : i + 4] = raw[i : i + 4][::-1]
        return bytes(out)
    if m in ("8IN16_IN32", "16IN32", "3"):
        if len(raw) % 4 != 0:
            raise ValueError("8IN16_IN32 swap requires 4-byte aligned length.")
        out = bytearray(len(raw))
        for i in range(0, len(raw), 4):
            out[i : i + 2] = raw[i + 2 : i + 4]
            out[i + 2 : i + 4] = raw[i : i + 2]
        return bytes(out)
    raise ValueError(f"Unsupported Xenos endian swap mode: {mode!r}")


def xenos_tile_offset_3d(
    x: int,
    y: int,
    z: int,
    width: int,
    height: int,
    bpp: int = 4,
    *,
    tile_w: int = 32,
    tile_h: int = 32,
    tile_d: int = 4,
) -> dict[str, Any]:
    """Calculate Xenos 3D macro-tile byte offset (32x32x4 macro-blocks)."""
    if min(width, height, bpp, tile_w, tile_h, tile_d) <= 0:
        raise ValueError("Dimensions, bpp, and tile sizes must be positive.")
    if min(x, y, z) < 0:
        raise ValueError("Coordinates (x, y, z) must be non-negative.")
    tiles_x = (width + tile_w - 1) // tile_w
    tiles_y = (height + tile_h - 1) // tile_h
    tx, lx = divmod(x, tile_w)
    ty, ly = divmod(y, tile_h)
    tz, lz = divmod(z, tile_d)
    macro_idx = (tz * tiles_y + ty) * tiles_x + tx
    macro_bytes = tile_w * tile_h * tile_d * bpp
    local_idx = (lz * tile_h + ly) * tile_w + lx
    return {
        "console": "xenos",
        "mode": "tiled_3d_32x32x4",
        "coords": {"x": x, "y": y, "z": z},
        "macro_tile": {"tx": tx, "ty": ty, "tz": tz, "lx": lx, "ly": ly, "lz": lz},
        "byte_offset": macro_idx * macro_bytes + local_idx * bpp,
    }


def vmx128_lvlx_lvrx_reference(mem_bytes: bytes, addr_offset: int) -> dict[str, Any]:
    """Software reference for Xenon VMX128 big-endian unaligned vector loads (`lvlx` and `lvrx`)."""
    if addr_offset < 0:
        raise ValueError("addr_offset must be non-negative.")
    aligned_base = addr_offset & ~0xF
    k = addr_offset & 0xF
    if aligned_base + 16 > len(mem_bytes):
        raise ValueError(f"Buffer too short ({len(mem_bytes)} B) for aligned quadword at {aligned_base:#x}.")
    qw = mem_bytes[aligned_base : aligned_base + 16]
    lvlx_vec = qw[k:] + (b"\x00" * k)
    lvrx_vec = (b"\x00" * 16) if k == 0 else ((b"\x00" * (16 - k)) + qw[:k])
    return {
        "op": "vmx128_lvlx_lvrx",
        "addr_offset": addr_offset,
        "aligned_base": aligned_base,
        "misalignment": k,
        "lvlx_hex": lvlx_vec.hex().upper(),
        "lvrx_hex": lvrx_vec.hex().upper(),
        "provenance": "Software Reference — Hardware Not assessed (verify on --on x360)",
    }


def inspect_xex2_header(xex_path_or_bytes: str | Path | bytes) -> dict[str, Any]:
    """Read-only XEX2 header & optional header directory parser."""
    if isinstance(xex_path_or_bytes, (bytes, bytearray)):
        data = bytes(xex_path_or_bytes)
        source = "<bytes>"
    else:
        p = Path(xex_path_or_bytes).expanduser()
        if p.is_symlink() or not p.is_file():
            raise FileNotFoundError(f"XEX file not found: {xex_path_or_bytes}")
        with open(p, "rb") as fh:
            data = fh.read(65536)
        source = str(p.resolve())

    if len(data) < 24:
        raise ValueError(f"Data too short for XEX2 header ({len(data)} bytes).")
    if data[:4] != b"XEX2":
        raise ValueError(f"Expected b'XEX2' magic, got {data[:4]!r}.")

    module_flags, pe_data_offset, _reserved, cert_offset, opt_count = struct.unpack(">5I", data[4:24])
    headers: list[dict[str, Any]] = []
    pos = 24
    for _ in range(min(opt_count, 128)):
        if pos + 8 > len(data):
            break
        hid, val = struct.unpack(">2I", data[pos : pos + 8])
        pos += 8
        headers.append({
            "id": f"0x{hid:08X}",
            "name": XEX2_OPT_HEADERS.get(hid, "UNKNOWN"),
            "value_or_offset": f"0x{val:08X}",
        })

    return {
        "source": source,
        "magic": "XEX2",
        "module_flags": f"0x{module_flags:08X}",
        "pe_data_offset": f"0x{pe_data_offset:08X}",
        "security_info_offset": f"0x{cert_offset:08X}",
        "optional_header_count": opt_count,
        "optional_headers": headers,
        "provenance": "Exact XEX2 header parse",
    }


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 3) -> None:
        self.word, self.solve, self.how, self.rounds = word, solve, how, rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$")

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
        return str(request)[:80]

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


def _dispatch(args: dict[str, Any]) -> dict[str, Any]:
    action = str((args or {}).get("action") or "7e3").strip().lower()
    if action == "7e3":
        raw = int(str(args.get("value", "0x180")), 0)
        return {"format": "7e3", "raw_hex": f"0x{raw & 0x3FF:03X}", "float": decode_xenos_7e3(raw)}
    if action == "6e4":
        raw = int(str(args.get("value", "0x1C0")), 0)
        return {"format": "6e4", "raw_hex": f"0x{raw & 0x3FF:03X}", "float": decode_xenos_6e4(raw)}
    if action == "2_10_10_10":
        raw = int(str(args.get("value", "0xC0000180")), 0)
        return decode_xenos_2_10_10_10_float(raw)
    if action == "endian":
        data = bytes.fromhex(str(args.get("hex", "01020304")).replace(" ", ""))
        mode = str(args.get("mode", "8IN32"))
        return {"mode": mode, "swapped_hex": xenos_endian_swap(data, mode).hex().upper()}
    if action == "tile3d":
        return xenos_tile_offset_3d(
            int(args.get("x", 0)),
            int(args.get("y", 0)),
            int(args.get("z", 0)),
            int(args.get("width", 64)),
            int(args.get("height", 64)),
            int(args.get("bpp", 4)),
        )
    if action == "xex2":
        return inspect_xex2_header(str(args.get("path", "")))
    raise ValueError(f"unknown action {action!r}; use 7e3|6e4|2_10_10_10|endian|tile3d|xex2")


def _solve_line(req: str) -> str:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    text = req.strip()
    if text.startswith("{"):
        return json.dumps(_dispatch(json.loads(text)), separators=(",", ":"))
    parts = text.split()
    if not parts:
        raise ValueError("expected: 7e3 <hex> | 6e4 <hex> | 2_10_10_10 <hex> | endian <mode> <hex>")
    act = parts[0].lower()
    if act in ("7e3", "6e4", "2_10_10_10") and len(parts) >= 2:
        return json.dumps(_dispatch({"action": act, "value": parts[1]}), separators=(",", ":"))
    if act == "endian" and len(parts) >= 3:
        return json.dumps(_dispatch({"action": "endian", "mode": parts[1], "hex": parts[2]}), separators=(",", ":"))
    raise ValueError(f"cannot parse request {req!r}")


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_line,
        "`X360XENOS: 7e3 <hex> | 6e4 <hex> | 2_10_10_10 <hex> | endian <8IN16|8IN32> <hex>` decodes Xenos formats",
    )


TOOLS = [
    {
        "name": _TOOL_NAME,
        "description": "Decode Xenos 7e3/6e4 HDR floats, 3D tiling, endian swaps, or XEX2 headers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["7e3", "6e4", "2_10_10_10", "endian", "tile3d", "xex2"]},
                "value": {"type": "string"},
                "mode": {"type": "string"},
                "hex": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["action"],
        },
    }
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        return {"ok": False, "error": ks}
    if name != _TOOL_NAME:
        raise ValueError(f"unknown tool {name!r}")
    return _dispatch(args)
