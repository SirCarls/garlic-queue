#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: Xbox 360 Xenos (R500) PM4 Auditor & Oracle Queue Builder.

100% pure Python 3.11+ standard library - drop into `modules/` or `garlic_queue/extended_modules/`,
or run standalone:
    python3 -I x360_xenos_cmd_mod.py --self-test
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

NAME = "X360 Xenos GPU Command & Oracle"
ABOUT = "Decode Xbox 360 Xenos PM4 streams, audit 10 MiB eDRAM hazards, and build X360 oracle queues."
REQUEST_WORD = "XENOSCMD"

_REQUEST_MAX = 400
_MAX_HEX_BYTES = 256 * 1024
_MAX_PACKETS = 4096
_MAX_ORACLE_CASES = 20000
_MEM_MAX_BATCH = 150
_EDRAM_TOTAL_TILES = 2048
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on", "stop"})

PM4_TYPE3_OPCODES: dict[int, str] = {
    0x10: "PM4_NOP",
    0x15: "PM4_RECORD_TIMESTAMP",
    0x22: "PM4_DRAW_INDX",
    0x23: "PM4_DRAW_INDX_2",
    0x26: "PM4_VIZ_QUERY",
    0x27: "PM4_SET_STATE",
    0x2D: "PM4_SET_CONSTANT",
    0x2E: "PM4_LOAD_ALU_CONSTANT",
    0x2F: "PM4_IM_LOAD",
    0x30: "PM4_IM_LOAD_IMMEDIATE",
    0x33: "PM4_INVALIDATE_STATE",
    0x36: "PM4_DRAW_INDX_BIN",
    0x38: "PM4_DRAW_INDX_2_BIN",
    0x3B: "PM4_INDIRECT_BUFFER_PFD",
    0x3C: "PM4_WAIT_REG_MEM",
    0x3D: "PM4_MEM_WRITE",
    0x3F: "PM4_INDIRECT_BUFFER",
    0x43: "PM4_SURFACE_SYNC",
    0x46: "PM4_EVENT_WRITE",
    0x47: "PM4_EVENT_WRITE_SHD",
    0x48: "PM4_ME_INIT",
    0x4B: "PM4_COND_WRITE",
    0x55: "PM4_SET_SHADER_CONSTANTS",
    0x56: "PM4_SET_BIN_MASK_LO",
    0x57: "PM4_SET_BIN_MASK_HI",
    0x5A: "PM4_CONTEXT_UPDATE",
}

XENOS_REGS: dict[int, str] = {
    0x2000: "RB_SURFACE_INFO",
    0x2001: "RB_COLOR_INFO",
    0x2002: "RB_DEPTH_INFO",
    0x2003: "RB_COLOR1_INFO",
    0x2004: "RB_COLOR2_INFO",
    0x2005: "RB_COLOR3_INFO",
    0x200E: "PA_SC_WINDOW_OFFSET",
    0x200F: "PA_SC_WINDOW_SCISSOR_TL",
    0x2010: "PA_SC_WINDOW_SCISSOR_BR",
    0x2100: "PA_CL_VPORT_XSCALE",
    0x2101: "PA_CL_VPORT_XOFFSET",
    0x2102: "PA_CL_VPORT_YSCALE",
    0x2103: "PA_CL_VPORT_YOFFSET",
    0x2104: "PA_CL_VPORT_ZSCALE",
    0x2105: "PA_CL_VPORT_ZOFFSET",
    0x2180: "SQ_PROGRAM_CNTL",
    0x2181: "SQ_CONTEXT_MISC",
    0x2204: "RB_MODECONTROL",
    0x2205: "RB_COLOR_MASK",
    0x2206: "RB_BLENDCONTROL0",
    0x2208: "RB_DEPTHCONTROL",
    0x2308: "VGT_DRAW_INITIATOR",
    0x2312: "RB_COPY_CONTROL",
    0x2313: "RB_COPY_DEST_BASE",
    0x2314: "RB_COPY_DEST_PITCH",
    0x2315: "RB_COPY_DEST_INFO",
}

VGT_PRIM_TYPES: dict[int, str] = {
    0x01: "POINTLIST",
    0x02: "LINELIST",
    0x03: "LINESTRIP",
    0x04: "TRIANGLELIST",
    0x05: "TRIANGLEFAN",
    0x06: "TRIANGLESTRIP",
    0x08: "RECTLIST",
    0x0D: "QUADLIST",
    0x0E: "QUADSTRIP",
}

EDRAM_COLOR_FORMATS: dict[int, str] = {
    0: "A8R8G8B8",
    1: "A8R8G8B8_GAMMA",
    2: "A2B10G10R10",
    3: "A2B10G10R10F_EDRAM",
    4: "A16B16G16R16_EDRAM",
    5: "G16R16_EDRAM",
    6: "A16B16G16R16F",
    7: "G16R16F",
    14: "R32F",
    15: "G32R32F",
}

ENDIAN_SWAP_MODES: dict[int, str] = {
    0: "NONE",
    1: "8IN16",
    2: "8IN32",
    3: "16IN32",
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


def _parse_dwords(raw_input: Any, endian: str = "big") -> list[int]:
    if endian not in ("big", "little"):
        raise ValueError("endian must be 'big' or 'little'")
    if isinstance(raw_input, list):
        if len(raw_input) * 4 > _MAX_HEX_BYTES:
            raise ValueError(f"PM4 stream exceeds {_MAX_HEX_BYTES} byte cap")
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
                raise ValueError(f"PM4 stream exceeds {_MAX_HEX_BYTES} byte cap")
            return out
        clean = re.sub(r"[^0-9a-fA-F]", "", text)
        if len(clean) % 8 != 0:
            raise ValueError("hex PM4 stream must be a multiple of 8 hex chars (32-bit dwords)")
        raw = bytes.fromhex(clean)
        if len(raw) > _MAX_HEX_BYTES:
            raise ValueError(f"PM4 stream exceeds {_MAX_HEX_BYTES} byte cap")
        fmt = ">I" if endian == "big" else "<I"
        return [struct.unpack_from(fmt, raw, i)[0] for i in range(0, len(raw), 4)]
    raise ValueError("pm4 must be a hex string or list of uint32 dwords")


@dataclass
class DecodedPm4Packet:
    offset_bytes: int
    packet_type: int
    opcode_name: str
    count_dwords: int
    predicated: bool = False
    details: dict[str, Any] = field(default_factory=dict)


class XenosPm4Auditor:
    """Standalone Xbox 360 Xenos PM4 decoder & 10 MiB eDRAM / register auditor."""

    def __init__(self) -> None:
        self.registers: dict[int, int] = {}
        self.draws: list[dict[str, Any]] = []
        self.shader_loads: list[dict[str, Any]] = []
        self.hazards: list[str] = []

    @staticmethod
    def encode_type0(base_reg: int, values: list[int], *, one_reg: bool = False) -> list[int]:
        if not values:
            raise ValueError("Type-0 PM4 requires at least 1 dword")
        hdr = (((len(values) - 1) & 0x3FFF) << 16) | ((1 if one_reg else 0) << 15) | (base_reg & 0x7FFF)
        return [hdr, *(v & 0xFFFFFFFF for v in values)]

    @staticmethod
    def encode_type3(opcode: int, body: list[int], *, predicated: bool = False) -> list[int]:
        if not body:
            raise ValueError("Type-3 PM4 requires at least 1 body dword")
        hdr = (3 << 30) | (((len(body) - 1) & 0x3FFF) << 16) | ((opcode & 0x7F) << 8) | (1 if predicated else 0)
        return [hdr, *(v & 0xFFFFFFFF for v in body)]

    def _audit_edram(self) -> dict[str, Any]:
        surf = self.registers.get(0x2000, 0)
        color = self.registers.get(0x2001)
        depth = self.registers.get(0x2002)
        pitch = surf & 0x3FFF
        msaa = (surf >> 16) & 0x3
        info: dict[str, Any] = {"surface_pitch_px": pitch, "msaa_samples": {0: 1, 1: 2, 2: 4}.get(msaa, msaa)}

        color_base = None
        if color is not None:
            color_base = color & 0xFFF
            fmt_id = (color >> 16) & 0xF
            exp_bias = (color >> 20) & 0x3F
            if exp_bias >= 32:
                exp_bias -= 64
            info["color0"] = {
                "edram_base_tile": color_base,
                "format": EDRAM_COLOR_FORMATS.get(fmt_id, f"FMT_{fmt_id}"),
                "exp_bias": exp_bias,
            }
            if color_base >= _EDRAM_TOTAL_TILES:
                self.hazards.append(f"RB_COLOR_INFO eDRAM tile base {color_base} >= {_EDRAM_TOTAL_TILES} (10 MiB)")

        if depth is not None:
            depth_base = depth & 0xFFF
            dfmt = "D24FS8" if ((depth >> 16) & 0x1) else "D24S8"
            info["depth"] = {"edram_base_tile": depth_base, "format": dfmt}
            if depth_base >= _EDRAM_TOTAL_TILES:
                self.hazards.append(f"RB_DEPTH_INFO eDRAM tile base {depth_base} >= {_EDRAM_TOTAL_TILES} (10 MiB)")
            if color_base is not None and depth_base == color_base:
                self.hazards.append(f"eDRAM collision: RB_COLOR_INFO and RB_DEPTH_INFO share tile base {color_base}")

        if 0x2315 in self.registers:
            cdi = self.registers[0x2315]
            swap = cdi & 0x7
            info["copy_dest"] = {
                "endian_swap": ENDIAN_SWAP_MODES.get(swap, f"SWAP_{swap}"),
                "tiled": bool((cdi >> 3) & 1),
                "format": EDRAM_COLOR_FORMATS.get((cdi >> 4) & 0x3F, f"FMT_{(cdi >> 4) & 0x3F}"),
            }
        return info

    def _interpret_type3(self, opcode: int, op_name: str, body: list[int], off_b: int) -> dict[str, Any]:
        if opcode in (0x22, 0x23, 0x36, 0x38):
            if len(body) < 2:
                self.hazards.append(f"{op_name} at byte {off_b} has < 2 dwords")
                return {"raw_count": len(body)}
            init_word = body[1] if opcode in (0x22, 0x36) and len(body) >= 3 else body[0]
            num_idx = body[2] if opcode in (0x22, 0x36) and len(body) >= 3 else body[1]
            prim = VGT_PRIM_TYPES.get(init_word & 0x3F, f"PRIM_0x{init_word & 0x3F:02X}")
            src_sel = (init_word >> 6) & 0x3
            idx_32 = bool((init_word >> 11) & 1)
            swap = (init_word >> 19) & 0x3
            draw = {
                "opcode": op_name,
                "primitive": prim,
                "num_indices": num_idx,
                "index_size_bits": 32 if idx_32 else 16,
                "source_select": {0: "DMA", 1: "IMMEDIATE", 2: "AUTO_INDEX"}.get(src_sel, str(src_sel)),
                "endian_swap": ENDIAN_SWAP_MODES.get(swap, str(swap)),
            }
            if num_idx == 0:
                self.hazards.append(f"{op_name} at byte {off_b} has num_indices == 0")
            self.draws.append(draw)
            return draw
        if opcode in (0x2F, 0x30):
            shader_type = "VERTEX" if (body[0] & 0x3) == 0 else "PIXEL"
            rec = {"opcode": op_name, "shader_type": shader_type, "dwords": len(body)}
            self.shader_loads.append(rec)
            return rec
        if opcode in (0x3F, 0x3B):
            addr = body[0] if body else 0
            size = body[1] if len(body) > 1 else 0
            if addr & 0x3:
                self.hazards.append(f"{op_name} at byte {off_b} has unaligned IB address 0x{addr:08X}")
            return {"ib_addr": f"0x{addr:08X}", "ib_dwords": size}
        return {"dwords": len(body), "head": f"0x{body[0]:08X}"}

    def decode(self, dwords: list[int]) -> dict[str, Any]:
        packets: list[DecodedPm4Packet] = []
        idx = 0
        n = len(dwords)
        while idx < n:
            if len(packets) >= _MAX_PACKETS:
                self.hazards.append(f"Stopped decoding at {_MAX_PACKETS} packet cap")
                break
            hdr = dwords[idx]
            pkt_type = (hdr >> 30) & 0x3
            off_b = idx * 4

            if pkt_type == 2:
                packets.append(DecodedPm4Packet(off_b, 2, "PM4_TYPE2_NOP", 0))
                idx += 1
                continue

            if pkt_type == 0:
                count = ((hdr >> 16) & 0x3FFF) + 1
                base_reg = hdr & 0x7FFF
                one_reg = bool((hdr >> 15) & 1)
                if idx + 1 + count > n:
                    raise ValueError(f"Truncated Type-0 PM4 at byte {off_b} (needs {count} dwords)")
                writes = []
                for j in range(count):
                    reg = base_reg if one_reg else (base_reg + j)
                    val = dwords[idx + 1 + j]
                    self.registers[reg] = val
                    entry: dict[str, Any] = {
                        "reg": f"0x{reg:04X}",
                        "name": XENOS_REGS.get(reg, "UNKNOWN"),
                        "val": f"0x{val:08X}",
                    }
                    if 0x2100 <= reg <= 0x2105:
                        fv = _u32_to_f32(val)
                        entry["f32"] = fv if math.isfinite(fv) else str(fv)
                    writes.append(entry)
                packets.append(DecodedPm4Packet(off_b, 0, "PM4_TYPE0_REG_WRITE", count, False, {"writes": writes}))
                idx += 1 + count
                continue

            if pkt_type == 3:
                count = ((hdr >> 16) & 0x3FFF) + 1
                opcode = (hdr >> 8) & 0x7F
                pred = bool(hdr & 1)
                op_name = PM4_TYPE3_OPCODES.get(opcode, f"PM4_TYPE3_0x{opcode:02X}")
                if idx + 1 + count > n:
                    raise ValueError(f"Truncated Type-3 PM4 {op_name} at byte {off_b} (needs {count} dwords)")
                body = dwords[idx + 1 : idx + 1 + count]
                details = self._interpret_type3(opcode, op_name, body, off_b)
                packets.append(DecodedPm4Packet(off_b, 3, op_name, count, pred, details))
                idx += 1 + count
                continue

            raise ValueError(f"Reserved PM4 Type-1 packet 0x{hdr:08X} at byte {off_b}")

        edram = self._audit_edram()
        return {
            "target": "x360",
            "gpu": "Xenos (R500)",
            "dwords_decoded": n,
            "packet_count": len(packets),
            "draw_count": len(self.draws),
            "shader_load_count": len(self.shader_loads),
            "draws": self.draws,
            "edram_audit": edram,
            "hazards": self.hazards,
            "packets": [asdict(p) for p in packets],
        }


def build_x360_oracle_queue(
    decoded: dict[str, Any] | None = None,
    *,
    profile: str = "xenos_full",
    compare_ps3: bool = False,
    max_cases: int = 32,
    chunk_size: int = 4,
) -> dict[str, Any]:
    cap = max(1, min(int(max_cases), _MAX_ORACLE_CASES))
    cases: list[dict[str, Any]] = []

    mem_cases: list[dict[str, Any]] = [
        {
            "op": "lwbrx",
            "operands": {"rb": "4", "mem": "0x00112233445566778899aabbccddeeff"},
            "tag": "xenos_pm4_ring_lwbrx",
            "on": "x360",
            "exec_mem": True,
        },
        {
            "op": "lhbrx",
            "operands": {"rb": "2", "mem": "0x0011223344556677"},
            "tag": "xenos_idx16_lhbrx",
            "on": "x360",
            "exec_mem": True,
        },
        {
            "op": "stwbrx",
            "operands": {"rd": "0xc0022200", "rb": "8"},
            "tag": "xenos_pm4_hdr_stwbrx",
            "on": "x360",
            "exec_mem": True,
        },
        {
            "op": "dcbz",
            "operands": {"rb": "32"},
            "tag": "x360_l1_dcbz_32b",
            "on": "x360",
            "exec_mem": True,
        },
        {
            "op": "dcbz128",
            "operands": {"rb": "0"},
            "tag": "x360_l2_dcbz128_128b",
            "on": "x360",
            "exec_mem": True,
        },
    ]

    vmx128_cases: list[dict[str, Any]] = [
        {
            "op": "vpkd3d128",
            "operands": {"vb": "0x3f800000bf8000003f00000000000000"},
            "imm": [0, 2, 0],
            "tag": "xenos_d3d_color_vpkd3d128",
            "on": "x360",
        },
        {
            "op": "vupkd3d128",
            "operands": {"vb": "0x0000000000000000000000003ff003ff"},
            "imm": [0],
            "tag": "xenos_d3d_vupkd3d128",
            "on": "x360",
        },
        {
            "op": "vmaddfp128",
            "operands": {
                "va": "0x3f80000040000000bf8000003f000000",
                "vb": "0x400000003f0000004040000040800000",
                "vc": "0x3f000000bf0000003f80000000000000",
            },
            "tag": "xenos_vtx_xform_vmaddfp128",
            "on": "x360",
        },
        {
            "op": "vrsqrtefp128",
            "operands": {"vb": "0x3f80000040000000408000003d000000"},
            "tag": "xenos_norm_vrsqrtefp128",
            "on": "x360",
        },
        {
            "op": "addc",
            "operands": {"ra": "0xffffffff", "rb": "0x00000001"},
            "tag": "x360_32bit_carry_addc",
            "on": "x360",
        },
    ]

    shared_on = "compare" if compare_ps3 else "x360"
    shared_cases: list[dict[str, Any]] = [
        {
            "op": "vmaxfp",
            "operands": {
                "va": "0x7fc00000800000003f800000ff800000",
                "vb": "0x3f800000000000007fc00000bf800000",
            },
            "tag": "xenos_clamp_vmaxfp",
            "on": shared_on,
        },
        {
            "op": "vrsqrtefp",
            "operands": {"vb": "0x3f80000040000000408000003d000000"},
            "tag": "xenos_shared_vrsqrtefp",
            "on": shared_on,
        },
    ]

    if profile == "mem_only":
        cases.extend(mem_cases)
    elif profile == "vmx128_only":
        cases.extend(vmx128_cases)
    else:
        cases.extend(vmx128_cases)
        cases.extend(mem_cases)
        cases.extend(shared_cases)

    mem_seen = 0
    filtered: list[dict[str, Any]] = []
    for c in cases:
        if c.get("exec_mem"):
            if mem_seen >= _MEM_MAX_BATCH:
                continue
            mem_seen += 1
        filtered.append(c)
        if len(filtered) >= cap:
            break

    jsonl_lines = []
    for c in filtered:
        row: dict[str, Any] = {"op": c["op"], "operands": c["operands"], "tag": c["tag"]}
        if c.get("imm"):
            row["imm"] = c["imm"]
        jsonl_lines.append(json.dumps(row, sort_keys=True))

    task_tests = []
    for i, c in enumerate(filtered):
        t: dict[str, Any] = {
            "test_id": f"x360-xenos-{i + 1:03d}-{c['tag']}",
            "op": c["op"],
            "operands": c["operands"],
            "on": c["on"],
            "tags": ["x360", "xenos", profile],
        }
        if c.get("imm"):
            t["imm"] = c["imm"]
        task_tests.append(t)

    exec_lines = []
    for c in filtered:
        parts = [c["op"]] + [f"{k}={v}" for k, v in c["operands"].items()]
        if c.get("imm"):
            parts.append("imm=" + ",".join(str(x) for x in c["imm"]))
        parts.append(f"on={c['on']}")
        exec_lines.append("ORACLE_EXEC: " + " ".join(parts))

    consoles_needed = ["ps3", "x360"] if any(c["on"] == "compare" for c in filtered) else ["x360"]
    return {
        "ok": True,
        "target": "x360",
        "profile": profile,
        "case_count": len(filtered),
        "exec_mem_count": mem_seen,
        "edram_hazards_seen": len((decoded or {}).get("hazards") or ()),
        "oracle_batch_jsonl": "\n".join(jsonl_lines) + "\n",
        "queue_task_spec": {
            "kind": "oracle_batch",
            "name": f"X360 Xenos GPU Oracle ({profile})",
            "consoles": consoles_needed,
            "chunk_size": max(1, min(int(chunk_size), 32)),
            "tests": task_tests,
        },
        "oracle_exec_lines": exec_lines,
        "notes": "VMX128, /exec-mem (<=150/batch), and 32-bit carry ops are strictly pinned to on=x360.",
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
        "name": "xenos_pm4_audit",
        "description": "Decode Xbox 360 Xenos PM4 packets and audit 10 MiB eDRAM, draws, and endian swaps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pm4": {"description": "Hex string or list of uint32 PM4 dwords"},
                "endian": {"type": "string", "enum": ["big", "little"], "default": "big"},
            },
            "required": ["pm4"],
        },
    },
    {
        "name": "xenos_oracle_queue",
        "description": "Build an Xbox 360 oracle_batch JSONL & JobStore queue spec from Xenos PM4 or profile.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pm4": {"description": "Optional hex string or uint32 list of PM4 dwords"},
                "profile": {
                    "type": "string",
                    "enum": ["xenos_full", "vmx128_only", "mem_only"],
                    "default": "xenos_full",
                },
                "compare_ps3": {"type": "boolean", "default": False},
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
    if name == "xenos_pm4_audit":
        if "pm4" not in args:
            raise ValueError("missing required argument 'pm4'")
        dwords = _parse_dwords(args["pm4"], str(args.get("endian", "big")))
        return XenosPm4Auditor().decode(dwords)
    if name == "xenos_oracle_queue":
        decoded = None
        if args.get("pm4"):
            dwords = _parse_dwords(args["pm4"], str(args.get("endian", "big")))
            decoded = XenosPm4Auditor().decode(dwords)
        return build_x360_oracle_queue(
            decoded,
            profile=str(args.get("profile", "xenos_full")),
            compare_ps3=bool(args.get("compare_ps3", False)),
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
        tool = str(obj.pop("tool", "xenos_pm4_audit"))
        return json.dumps(call(tool, obj), sort_keys=True)
    if text.lower().startswith("queue"):
        return json.dumps(call("xenos_oracle_queue", {"profile": "xenos_full"}), sort_keys=True)
    return json.dumps(call("xenos_pm4_audit", {"pm4": text}), sort_keys=True)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_helper,
        "`XENOSCMD: <hex_dwords | queue | json>` audits X360 Xenos PM4 buffers or builds an X360 oracle queue",
        rounds=4,
    )


def _self_test() -> int:
    pm4: list[int] = []
    pm4 += XenosPm4Auditor.encode_type0(0x2000, [1280, 0x00000000, 0x00010200])
    pm4 += XenosPm4Auditor.encode_type0(0x2100, [_f32_to_u32(640.0), _f32_to_u32(640.0)])
    pm4 += XenosPm4Auditor.encode_type3(0x22, [0, 0x04, 36])
    pm4 += [0x80000000]

    dec = call("xenos_pm4_audit", {"pm4": pm4})
    assert dec["draw_count"] == 1
    assert dec["draws"][0]["primitive"] == "TRIANGLELIST"
    assert dec["draws"][0]["num_indices"] == 36
    assert dec["edram_audit"]["depth"]["format"] == "D24FS8"
    assert dec["hazards"] == []

    q = call("xenos_oracle_queue", {"pm4": pm4, "profile": "xenos_full", "compare_ps3": True})
    assert q["ok"] and q["case_count"] == 12
    assert q["queue_task_spec"]["consoles"] == ["ps3", "x360"]
    assert all(line.startswith("{") for line in q["oracle_batch_jsonl"].strip().splitlines())
    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--audit", default="", help="Hex PM4 dwords")
    ap.add_argument("--queue", action="store_true", help="Emit X360 oracle_batch queue JSON")
    ap.add_argument("--compare-ps3", action="store_true", help="Mark shared VMX/FPU cases for compare mode")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.audit:
        print(json.dumps(call("xenos_pm4_audit", {"pm4": args.audit}), indent=2))
        return 0
    if args.queue:
        print(json.dumps(call("xenos_oracle_queue", {"profile": "xenos_full", "compare_ps3": args.compare_ps3}), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
