#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PS3 RSX (NV47) GPU Command Decoder & Oracle Queue Builder.

100% pure Python 3.11+ standard library - drop into `modules/` or `garlic_queue/extended_modules/`,
or run standalone:
    python3 -I ps3_rsx_cmd_mod.py --self-test
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import re
import struct
from typing import Any, Callable

NAME = "PS3 RSX GPU Command & Oracle"
ABOUT = "Decode PS3 RSX FIFO pushbuffers, audit state hazards, and build PS3 oracle queues."
REQUEST_WORD = "RSXCMD"

_REQUEST_MAX = 400
_MAX_HEX_BYTES = 256 * 1024
_MAX_PACKETS = 4096
_MAX_ORACLE_CASES = 20000
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on", "stop"})

RSX_METHODS: dict[int, str] = {
    0x0000: "NV406E_SET_OBJECT",
    0x0010: "NV406E_SEMAPHORE_OFFSET",
    0x0014: "NV406E_SEMAPHORE_ACQUIRE",
    0x0018: "NV406E_SEMAPHORE_RELEASE",
    0x0100: "NV4097_NO_OPERATION",
    0x0110: "NV4097_WAIT_FOR_IDLE",
    0x0184: "NV4097_SET_CONTEXT_DMA_COLOR_A",
    0x0188: "NV4097_SET_CONTEXT_DMA_COLOR_B",
    0x0194: "NV4097_SET_CONTEXT_DMA_ZETA",
    0x0200: "NV4097_SET_SURFACE_CLIP_HORIZONTAL",
    0x0204: "NV4097_SET_SURFACE_CLIP_VERTICAL",
    0x0208: "NV4097_SET_SURFACE_FORMAT",
    0x020C: "NV4097_SET_SURFACE_PITCH_A",
    0x0210: "NV4097_SET_SURFACE_COLOR_AOFFSET",
    0x0214: "NV4097_SET_SURFACE_ZETA_OFFSET",
    0x0218: "NV4097_SET_SURFACE_COLOR_BOFFSET",
    0x021C: "NV4097_SET_SURFACE_PITCH_B",
    0x0220: "NV4097_SET_SURFACE_COLOR_TARGET",
    0x022C: "NV4097_SET_SURFACE_PITCH_Z",
    0x0300: "NV4097_SET_ALPHA_TEST_ENABLE",
    0x0310: "NV4097_SET_BLEND_ENABLE",
    0x031C: "NV4097_SET_BLEND_FUNC_SFACTOR",
    0x0320: "NV4097_SET_BLEND_FUNC_DFACTOR",
    0x032C: "NV4097_SET_BLEND_EQUATION",
    0x08C0: "NV4097_SET_SCISSOR_HORIZONTAL",
    0x08C4: "NV4097_SET_SCISSOR_VERTICAL",
    0x08E4: "NV4097_SET_SHADER_PROGRAM",
    0x0A00: "NV4097_SET_VIEWPORT_HORIZONTAL",
    0x0A04: "NV4097_SET_VIEWPORT_VERTICAL",
    0x0A20: "NV4097_SET_VIEWPORT_OFFSET_X",
    0x0A24: "NV4097_SET_VIEWPORT_OFFSET_Y",
    0x0A28: "NV4097_SET_VIEWPORT_OFFSET_Z",
    0x0A2C: "NV4097_SET_VIEWPORT_OFFSET_W",
    0x0A30: "NV4097_SET_VIEWPORT_SCALE_X",
    0x0A34: "NV4097_SET_VIEWPORT_SCALE_Y",
    0x0A38: "NV4097_SET_VIEWPORT_SCALE_Z",
    0x0A3C: "NV4097_SET_VIEWPORT_SCALE_W",
    0x0A6C: "NV4097_SET_DEPTH_TEST_ENABLE",
    0x0A74: "NV4097_SET_DEPTH_FUNC",
    0x0B80: "NV4097_SET_TRANSFORM_PROGRAM_LOAD",
    0x0B84: "NV4097_SET_TRANSFORM_PROGRAM_START",
    0x1710: "NV4097_SET_VERTEX_DATA_ARRAY_OFFSET_0",
    0x1740: "NV4097_SET_VERTEX_DATA_ARRAY_FORMAT_0",
    0x1808: "NV4097_SET_BEGIN_END",
    0x1814: "NV4097_DRAW_ARRAYS",
    0x1824: "NV4097_DRAW_INDEX_ARRAY",
    0x1830: "NV4097_INLINE_ARRAY",
    0x1A00: "NV4097_SET_TEXTURE_OFFSET_0",
    0x1A04: "NV4097_SET_TEXTURE_FORMAT_0",
    0x1D6C: "NV4097_SET_SEMAPHORE_OFFSET",
    0x1D70: "NV4097_BACK_END_WRITE_SEMAPHORE_RELEASE",
    0x1D74: "NV4097_TEXTURE_READ_SEMAPHORE_RELEASE",
    0x1D94: "NV4097_CLEAR_SURFACE",
}

RSX_PRIMITIVES: dict[int, str] = {
    0x00: "END",
    0x01: "POINTS",
    0x02: "LINES",
    0x03: "LINE_LOOP",
    0x04: "LINE_STRIP",
    0x05: "TRIANGLES",
    0x06: "TRIANGLE_STRIP",
    0x07: "TRIANGLE_FAN",
    0x08: "QUADS",
    0x09: "QUAD_STRIP",
    0x0A: "POLYGON",
}

RSX_COLOR_FORMATS: dict[int, str] = {
    0x01: "X1R5G5B5_Z1R5G5B5",
    0x02: "X1R5G5B5_O1R5G5B5",
    0x03: "R5G6B5",
    0x04: "X8R8G8B8_Z8R8G8B8",
    0x05: "X8R8G8B8_O8R8G8B8",
    0x08: "A8R8G8B8",
    0x09: "B8",
    0x0A: "G8B8",
    0x0B: "F_W16Z16Y16X16",
    0x0C: "F_W32Z32Y32X32",
    0x0D: "F_X32",
    0x0E: "X8B8G8R8_Z8B8G8R8",
    0x0F: "X8B8G8R8_O8B8G8R8",
    0x10: "A8B8G8R8",
}

RSX_DEPTH_FORMATS: dict[int, str] = {
    0x01: "Z16",
    0x02: "Z24S8",
}

RSX_SURFACE_TYPES: dict[int, str] = {
    0x01: "PITCH_LINEAR",
    0x02: "SWIZZLE",
}


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in _TRUTHY_ENV:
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
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", "GARLIC_MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                p = root / rel
                if p.is_file() and not p.is_symlink():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


def _u32_to_f32(word: int) -> float:
    return struct.unpack(">f", struct.pack(">I", word & 0xFFFFFFFF))[0]


def _f32_to_u32(val: float) -> int:
    return struct.unpack(">I", struct.pack(">f", float(val)))[0]


def _f32_hex_for_ppc_f64(word32: int) -> str:
    w = word32 & 0xFFFFFFFF
    sign = (w >> 31) << 63
    exp = (w >> 23) & 0xFF
    frac = w & 0x7FFFFF
    if exp == 0xFF:
        bits = sign | (0x7FF << 52) | (frac << 29)
    elif exp == 0:
        if frac == 0:
            bits = sign
        else:
            e = 1
            while not (frac & 0x800000):
                frac <<= 1
                e -= 1
            frac &= 0x7FFFFF
            bits = sign | ((e - 127 + 1023) << 52) | (frac << 29)
    else:
        bits = sign | ((exp - 127 + 1023) << 52) | (frac << 29)
    return f"0x{bits:016x}"


def _parse_dwords(raw_input: Any, endian: str = "big") -> list[int]:
    if endian not in ("big", "little"):
        raise ValueError("endian must be 'big' or 'little'")
    if isinstance(raw_input, list):
        if len(raw_input) * 4 > _MAX_HEX_BYTES:
            raise ValueError(f"FIFO stream exceeds {_MAX_HEX_BYTES} byte cap")
        out: list[int] = []
        for idx, item in enumerate(raw_input):
            if isinstance(item, bool):
                raise ValueError(f"word[{idx}] cannot be bool")
            val = int(item, 0) if isinstance(item, str) else int(item)
            if not 0 <= val <= 0xFFFFFFFF:
                raise ValueError(f"word[{idx}] out of uint32 range")
            out.append(val)
        return out
    if isinstance(raw_input, str):
        text = raw_input.strip()
        if not text:
            return []
        tokens = re.split(r"[\s,;]+", text)
        if len(tokens) > 1 or text.lower().startswith("0x"):
            out = []
            for tok in tokens:
                if not tok:
                    continue
                val = int(tok, 16 if not tok.lower().startswith("0x") else 0)
                if not 0 <= val <= 0xFFFFFFFF:
                    raise ValueError(f"dword {tok!r} out of uint32 range")
                out.append(val)
            if len(out) * 4 > _MAX_HEX_BYTES:
                raise ValueError(f"FIFO stream exceeds {_MAX_HEX_BYTES} byte cap")
            return out
        clean = re.sub(r"[^0-9a-fA-F]", "", text)
        if len(clean) % 8 != 0:
            raise ValueError("hex FIFO stream must be a multiple of 8 hex chars (32-bit dwords)")
        raw = bytes.fromhex(clean)
        if len(raw) > _MAX_HEX_BYTES:
            raise ValueError(f"FIFO stream exceeds {_MAX_HEX_BYTES} byte cap")
        fmt = ">I" if endian == "big" else "<I"
        return [struct.unpack_from(fmt, raw, i)[0] for i in range(0, len(raw), 4)]
    raise ValueError("fifo must be a hex string or list of uint32 dwords")


@dataclass
class DecodedRsxCommand:
    offset_bytes: int
    kind: str
    subchannel: int
    method: int
    method_name: str
    count: int
    details: dict[str, Any] = field(default_factory=dict)


class RsxFifoDecoder:
    """Stateful PS3 RSX FIFO pushbuffer decoder & hazard auditor."""

    def __init__(self) -> None:
        self.registers: dict[int, int] = {}
        self.draws: list[dict[str, Any]] = []
        self.hazards: list[str] = []
        self._in_begin_end: str | None = None
        self._semaphore_offset_set: bool = False
        self._call_depth: int = 0

    @staticmethod
    def encode_inc(method: int, values: list[int], subchannel: int = 0) -> list[int]:
        if not 0 <= subchannel <= 7:
            raise ValueError("subchannel must be 0..7")
        if method & 0x3 or method > 0x1FFC:
            raise ValueError(f"invalid RSX method 0x{method:04X}")
        hdr = ((len(values) & 0x7FF) << 18) | ((subchannel & 0x7) << 13) | (method & 0x1FFC)
        return [hdr, *(v & 0xFFFFFFFF for v in values)]

    @staticmethod
    def encode_non_inc(method: int, values: list[int], subchannel: int = 0) -> list[int]:
        if not 0 <= subchannel <= 7:
            raise ValueError("subchannel must be 0..7")
        hdr = 0x40000000 | ((len(values) & 0x7FF) << 18) | ((subchannel & 0x7) << 13) | (method & 0x1FFC)
        return [hdr, *(v & 0xFFFFFFFF for v in values)]

    def _decode_surface_format(self, val: int) -> dict[str, Any]:
        color_id = val & 0x1F
        depth_id = (val >> 5) & 0x7
        surf_type = (val >> 8) & 0xF
        aa_id = (val >> 12) & 0xF
        width_log2 = (val >> 16) & 0xFF
        height_log2 = (val >> 24) & 0xFF
        info = {
            "color_format": RSX_COLOR_FORMATS.get(color_id, f"UNKNOWN_0x{color_id:02X}"),
            "depth_format": RSX_DEPTH_FORMATS.get(depth_id, f"UNKNOWN_0x{depth_id:02X}"),
            "surface_type": RSX_SURFACE_TYPES.get(surf_type, f"UNKNOWN_0x{surf_type:X}"),
            "antialias_mode": aa_id,
            "swizzle_w": (1 << width_log2) if width_log2 <= 12 else 0,
            "swizzle_h": (1 << height_log2) if height_log2 <= 12 else 0,
        }
        if surf_type == 0x02 and (width_log2 > 12 or height_log2 > 12):
            self.hazards.append(f"RSX swizzled surface log2 dims out of 4096x4096 range ({width_log2},{height_log2})")
        return info

    def _apply_method(self, reg: int, val: int) -> dict[str, Any]:
        self.registers[reg] = val
        name = RSX_METHODS.get(reg, f"METHOD_0x{reg:04X}")
        extra: dict[str, Any] = {}
        if reg == 0x0208:
            extra["surface"] = self._decode_surface_format(val)
        elif reg in (0x0A00, 0x0A04, 0x0200, 0x0204, 0x08C0, 0x08C4):
            extra["origin"] = val & 0xFFFF
            extra["extent"] = (val >> 16) & 0xFFFF
        elif 0x0A20 <= reg <= 0x0A3C:
            fv = _u32_to_f32(val)
            extra["f32"] = fv if math.isfinite(fv) else str(fv)
        elif reg == 0x1808:
            prim = RSX_PRIMITIVES.get(val & 0xFF, f"PRIM_0x{val:02X}")
            extra["primitive"] = prim
            if (val & 0xFF) == 0:
                if self._in_begin_end is None:
                    self.hazards.append("NV4097_SET_BEGIN_END(END) without active BEGIN")
                self._in_begin_end = None
            else:
                if self._in_begin_end is not None:
                    self.hazards.append(f"Nested SET_BEGIN_END({prim}) while {self._in_begin_end} still open")
                self._in_begin_end = prim
        elif reg in (0x1814, 0x1824):
            first = val & 0xFFFFFF
            count = ((val >> 24) & 0xFF) + 1
            draw = {
                "kind": "DRAW_ARRAYS" if reg == 0x1814 else "DRAW_INDEX_ARRAY",
                "primitive": self._in_begin_end or "UNSET",
                "first": first,
                "count": count,
            }
            if self._in_begin_end is None:
                self.hazards.append(f"{name} issued outside SET_BEGIN_END block")
            self.draws.append(draw)
            extra["draw"] = draw
        elif reg in (0x0010, 0x1D6C):
            self._semaphore_offset_set = True
        elif reg in (0x1D70, 0x1D74) and not self._semaphore_offset_set:
            self.hazards.append(f"{name} issued before SET_SEMAPHORE_OFFSET")
        return {"method": f"0x{reg:04X}", "name": name, "val": f"0x{val:08X}", **extra}

    def decode(self, dwords: list[int]) -> dict[str, Any]:
        cmds: list[DecodedRsxCommand] = []
        idx = 0
        n = len(dwords)
        while idx < n:
            if len(cmds) >= _MAX_PACKETS:
                self.hazards.append(f"Stopped decoding at {_MAX_PACKETS} packet cap")
                break
            hdr = dwords[idx]
            off = idx * 4

            if hdr == 0:
                cmds.append(DecodedRsxCommand(off, "NOP", 0, 0, "NOP", 0))
                idx += 1
                continue

            if hdr == 0x00020000:
                if self._call_depth == 0:
                    self.hazards.append(f"FIFO RETURN at byte {off} with empty call stack")
                else:
                    self._call_depth -= 1
                cmds.append(DecodedRsxCommand(off, "RETURN", 0, 0, "RSX_FIFO_RETURN", 0))
                idx += 1
                continue

            if (hdr & 0xE0000003) == 0x20000000:
                target = hdr & 0x1FFFFFFC
                cmds.append(DecodedRsxCommand(off, "JUMP", 0, 0, "RSX_FIFO_JUMP", 0, {"target": f"0x{target:08X}"}))
                idx += 1
                continue

            if (hdr & 0x00000003) == 0x00000002:
                target = hdr & 0xFFFFFFFC
                self._call_depth += 1
                cmds.append(DecodedRsxCommand(off, "CALL", 0, 0, "RSX_FIFO_CALL", 0, {"target": f"0x{target:08X}"}))
                idx += 1
                continue

            if (hdr & 0xE0000003) == 0x00000001:
                target = hdr & 0x1FFFFFFC
                cmds.append(DecodedRsxCommand(off, "OLD_JUMP", 0, 0, "RSX_FIFO_OLD_JUMP", 0, {"target": f"0x{target:08X}"}))
                idx += 1
                continue

            top = (hdr >> 29) & 0x7
            if top not in (0, 2):
                raise ValueError(f"Unknown RSX FIFO header 0x{hdr:08X} at byte {off}")

            non_inc = top == 2
            count = (hdr >> 18) & 0x7FF
            subch = (hdr >> 13) & 0x7
            base_method = hdr & 0x1FFC
            if idx + 1 + count > n:
                raise ValueError(
                    f"Truncated RSX FIFO command 0x{base_method:04X} at byte {off} (needs {count} dwords, have {n - idx - 1})"
                )
            writes = []
            for j in range(count):
                reg = base_method if non_inc else (base_method + j * 4)
                writes.append(self._apply_method(reg, dwords[idx + 1 + j]))
            cmds.append(
                DecodedRsxCommand(
                    offset_bytes=off,
                    kind="NON_INC" if non_inc else "INC",
                    subchannel=subch,
                    method=base_method,
                    method_name=RSX_METHODS.get(base_method, f"METHOD_0x{base_method:04X}"),
                    count=count,
                    details={"writes": writes},
                )
            )
            idx += 1 + count

        if self._in_begin_end is not None:
            self.hazards.append(f"Unclosed SET_BEGIN_END({self._in_begin_end}) at end of FIFO stream")

        return {
            "target": "ps3",
            "gpu": "RSX (NV47)",
            "dwords_decoded": n,
            "packet_count": len(cmds),
            "draw_count": len(self.draws),
            "draws": self.draws,
            "hazards": self.hazards,
            "state_summary": self._state_summary(),
            "packets": [asdict(c) for c in cmds],
        }

    def _state_summary(self) -> dict[str, Any]:
        vp_scale = [_u32_to_f32(self.registers[r]) for r in (0x0A30, 0x0A34, 0x0A38, 0x0A3C) if r in self.registers]
        vp_off = [_u32_to_f32(self.registers[r]) for r in (0x0A20, 0x0A24, 0x0A28, 0x0A2C) if r in self.registers]
        surf = self._decode_surface_format(self.registers[0x0208]) if 0x0208 in self.registers else None
        return {
            "surface": surf,
            "viewport_scale_f32": [v if math.isfinite(v) else str(v) for v in vp_scale],
            "viewport_offset_f32": [v if math.isfinite(v) else str(v) for v in vp_off],
            "shader_program": f"0x{self.registers[0x08E4]:08X}" if 0x08E4 in self.registers else None,
            "register_count": len(self.registers),
        }


def build_ps3_oracle_queue(
    decoded: dict[str, Any] | None = None,
    *,
    profile: str = "rsx_full",
    max_cases: int = 32,
    chunk_size: int = 4,
) -> dict[str, Any]:
    cap = max(1, min(int(max_cases), _MAX_ORACLE_CASES))
    cases: list[dict[str, Any]] = []

    if decoded and isinstance(decoded.get("state_summary"), dict):
        st = decoded["state_summary"]
        scales = st.get("viewport_scale_f32") or []
        offsets = st.get("viewport_offset_f32") or []
        for axis, idx in (("x", 0), ("y", 1), ("z", 2)):
            if idx < len(scales) and idx < len(offsets):
                if isinstance(scales[idx], (int, float)) and isinstance(offsets[idx], (int, float)):
                    fa = _f32_hex_for_ppc_f64(_f32_to_u32(0.5))
                    fc = _f32_hex_for_ppc_f64(_f32_to_u32(float(scales[idx])))
                    fb = _f32_hex_for_ppc_f64(_f32_to_u32(float(offsets[idx])))
                    cases.append({
                        "op": "fmadds",
                        "operands": {"fa": fa, "fc": fc, "fb": fb},
                        "tag": f"rsx_vp_{axis}_ndc_0.5",
                        "on": "ps3",
                    })

    base_cases: list[dict[str, Any]] = [
        {
            "op": "vmaddfp",
            "operands": {
                "va": "0x3f80000040000000bf8000003f000000",
                "vc": "0x400000003f0000004040000040800000",
                "vb": "0x3f000000bf0000003f80000000000000",
            },
            "tag": "rsx_clip_matrix_vmaddfp",
            "on": "ps3",
        },
        {
            "op": "vmaxfp",
            "operands": {
                "va": "0x7fc00000800000003f800000ff800000",
                "vb": "0x3f800000000000007fc00000bf800000",
            },
            "tag": "rsx_depth_clamp_nan_signed_zero",
            "on": "ps3",
        },
        {
            "op": "vrsqrtefp",
            "operands": {"vb": "0x3f80000040000000408000003d000000"},
            "tag": "rsx_normal_vrsqrtefp_est",
            "on": "ps3",
        },
        {
            "op": "vrefp",
            "operands": {"vb": "0x3f8000004040000042c800003e800000"},
            "tag": "rsx_rcp_w_divide_vrefp",
            "on": "ps3",
        },
        {
            "op": "vpkuhum",
            "operands": {
                "va": "0x00ff00800040000000fe007f003f0001",
                "vb": "0x00100020003000400050006000700080",
            },
            "tag": "rsx_rgba8_pack_vpkuhum",
            "on": "ps3",
        },
        {
            "op": "vupkhsh",
            "operands": {"vb": "0x7fff80000001ffff4000c00000000002"},
            "tag": "rsx_snorm16_unpack_vupkhsh",
            "on": "ps3",
        },
        {
            "op": "fmadds",
            "operands": {
                "fa": "0x3ff0000000000000",
                "fc": "0x4084000000000000",
                "fb": "0x4084000000000000",
            },
            "tag": "rsx_720p_vp_x_fma",
            "on": "ps3",
        },
    ]

    if profile == "viewport_only":
        cases = cases or [base_cases[-1]]
    else:
        cases.extend(base_cases)
    cases = cases[:cap]

    jsonl_lines = [
        json.dumps({"op": c["op"], "operands": c["operands"], "tag": c["tag"]}, sort_keys=True)
        for c in cases
    ]
    task_tests = [
        {
            "test_id": f"ps3-rsx-{i + 1:03d}-{c['tag']}",
            "op": c["op"],
            "operands": c["operands"],
            "on": "ps3",
            "tags": ["ps3", "rsx", profile],
        }
        for i, c in enumerate(cases)
    ]
    exec_lines = [
        "ORACLE_EXEC: "
        + c["op"]
        + " "
        + " ".join(f"{k}={v}" for k, v in c["operands"].items())
        + " on=ps3"
        for c in cases
    ]

    return {
        "ok": True,
        "target": "ps3",
        "profile": profile,
        "case_count": len(cases),
        "oracle_batch_jsonl": "\n".join(jsonl_lines) + "\n",
        "queue_task_spec": {
            "kind": "oracle_batch",
            "name": f"PS3 RSX GPU Oracle ({profile})",
            "consoles": ["ps3"],
            "chunk_size": max(1, min(int(chunk_size), 32)),
            "tests": task_tests,
        },
        "oracle_exec_lines": exec_lines,
        "notes": "PS3-safe ops only: excludes X360-only VMX128 (*128) and PS3 non-reference CR0/carry ops.",
    }


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 4) -> None:
        self.word = word
        self.solve = solve
        self.how = how
        self.rounds = rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$")

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."[:400]

    def prompt(self) -> str:
        return (
            "You have a helper. Reply with one line of the form shown, then stop; "
            "you get the result back and can then answer. If you don't need it, just answer.\n\n"
            + self.describe()
        )[:800]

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
            res = f"not done: {exc}"
        out = prefix + str(res)
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


TOOLS: list[dict[str, Any]] = [
    {
        "name": "rsx_fifo_decode",
        "description": "Decode a big-endian PS3 RSX FIFO pushbuffer and audit draw/surface/semaphore hazards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fifo": {"description": "Hex string or list of uint32 FIFO dwords"},
                "endian": {"type": "string", "enum": ["big", "little"], "default": "big"},
            },
            "required": ["fifo"],
        },
    },
    {
        "name": "rsx_oracle_queue",
        "description": "Build a PS3 oracle_batch JSONL & JobStore queue spec from an RSX FIFO or profile.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fifo": {"description": "Optional hex string or uint32 list of RSX FIFO dwords"},
                "profile": {"type": "string", "enum": ["rsx_full", "viewport_only"], "default": "rsx_full"},
                "max_cases": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 32},
                "chunk_size": {"type": "integer", "minimum": 1, "maximum": 32, "default": 4},
            },
        },
    },
]


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def call(name: str, args: dict[str, Any], settings: Any = None) -> dict[str, Any]:
    ks = _killswitch_reason(settings)
    if ks:
        raise ValueError(ks)
    if not isinstance(args, dict):
        raise ValueError("args must be a JSON object")
    if name == "rsx_fifo_decode":
        if "fifo" not in args:
            raise ValueError("missing required argument 'fifo'")
        dwords = _parse_dwords(args["fifo"], str(args.get("endian", "big")))
        return RsxFifoDecoder().decode(dwords)
    if name == "rsx_oracle_queue":
        decoded = None
        if args.get("fifo"):
            dwords = _parse_dwords(args["fifo"], str(args.get("endian", "big")))
            decoded = RsxFifoDecoder().decode(dwords)
        return build_ps3_oracle_queue(
            decoded,
            profile=str(args.get("profile", "rsx_full")),
            max_cases=int(args.get("max_cases", 32)),
            chunk_size=int(args.get("chunk_size", 4)),
        )
    raise ValueError(f"unknown tool {name!r}")


def _solve_helper(raw: str) -> str:
    ks = _killswitch_reason(None)
    if ks:
        raise ValueError(ks)
    text = raw.strip()
    if text.startswith("{"):
        obj = json.loads(text)
        tool = str(obj.pop("tool", "rsx_fifo_decode"))
        return json.dumps(call(tool, obj), sort_keys=True)
    if text.lower().startswith("queue"):
        return json.dumps(call("rsx_oracle_queue", {"profile": "rsx_full"}), sort_keys=True)
    return json.dumps(call("rsx_fifo_decode", {"fifo": text}), sort_keys=True)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_helper,
        "`RSXCMD: <hex_dwords | queue | json>` decodes PS3 RSX FIFO commands or builds a PS3 oracle queue",
        rounds=4,
    )


def _self_test() -> int:
    fifo: list[int] = []
    fifo += RsxFifoDecoder.encode_inc(0x0208, [(0x08) | (0x02 << 5) | (0x01 << 8)])
    fifo += RsxFifoDecoder.encode_inc(0x0A30, [_f32_to_u32(640.0), _f32_to_u32(-360.0), _f32_to_u32(0.5)])
    fifo += RsxFifoDecoder.encode_inc(0x0A20, [_f32_to_u32(640.0), _f32_to_u32(360.0), _f32_to_u32(0.5)])
    fifo += RsxFifoDecoder.encode_inc(0x1808, [0x05])
    fifo += RsxFifoDecoder.encode_inc(0x1814, [(2 << 24) | 0])
    fifo += RsxFifoDecoder.encode_inc(0x1808, [0x00])
    fifo += [0x00000000]

    dec = call("rsx_fifo_decode", {"fifo": fifo})
    assert dec["draw_count"] == 1
    assert dec["draws"][0]["primitive"] == "TRIANGLES"
    assert dec["draws"][0]["count"] == 3
    assert dec["hazards"] == []

    q = call("rsx_oracle_queue", {"fifo": fifo, "profile": "rsx_full"})
    assert q["ok"] and q["case_count"] >= 7
    assert q["queue_task_spec"]["consoles"] == ["ps3"]
    assert all(line.startswith("{") for line in q["oracle_batch_jsonl"].strip().splitlines())
    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--decode", default="", help="Hex RSX FIFO dwords")
    ap.add_argument("--queue", action="store_true", help="Emit PS3 oracle_batch queue JSON")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.decode:
        print(json.dumps(call("rsx_fifo_decode", {"fifo": args.decode}), indent=2))
        return 0
    if args.queue:
        print(json.dumps(call("rsx_oracle_queue", {"profile": "rsx_full"}), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
