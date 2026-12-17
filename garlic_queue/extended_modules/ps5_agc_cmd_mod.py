#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PS5 RDNA2 (Oberon / AGC) PM4 Command & Quirk Auditor.

100% pure Python 3.11+ standard library - drop into `modules/` or `garlic_queue/extended_modules/`,
or run standalone:
    python3 -I ps5_agc_cmd_mod.py --self-test

Deep PlayStation 5 (Oberon / RDNA2 / gfx1013 / libSceAgcDriver) coverage:
  - Little-endian PM4 Type-3 decoder for Direct Command Buffers (DCB) & Async Compute Buffers (ACB):
    SET_SH_REG (0x76), SET_CONTEXT_REG (0x69), SET_UCONFIG_REG (0x79), DISPATCH_DIRECT (0x15),
    DISPATCH_INDIRECT (0x16), DRAW_INDEX_2 (0x27), DRAW_INDEX_AUTO (0x2D), WRITE_DATA (0x37),
    WAIT_REG_MEM (0x3C), INDIRECT_BUFFER (0x3F), EVENT_WRITE (0x46), RELEASE_MEM (0x49),
    DISPATCH_MESH_INDIRECT_MULTI (0x4C), DISPATCH_MESH_DIRECT (0x4D), ACQUIRE_MEM (0x58).
  - Decodes RDNA2 COMPUTE_PGM_RSRC1/2/3 (Wave32 vs Wave64, WGP mode, shared VGPRs, LDS, user SGPRs)
    and RDNA2 128-bit V# Buffer descriptors (OOB_SELECT, 7-bit FORMAT, SWIZZLE_ENABLE).
  - Audits hard-to-mimic / non-portable PS5 RDNA2 / AGC behaviors:
      * GPU-written Indirect Buffers & indirect dispatch args gated by WAIT_REG_MEM (0x3C)
      * NGG Primitive Shaders & Mesh/Geometry LDS compaction
      * Wave32 vs. Wave64 subgroup ballot/DPP portability hazards
      * Direct compute aliasing of DCC / HTILE / FMASK compression metadata
      * Raw hardware BVH4/Box16/Box32 ray-intersection instructions (image_bvh64_intersect_ray)
      * Packed 4_4_4_4 / 11_11_10 late-kill depth-write merges & misaligned indirect argument blocks
  - Emits PS5 x86-64/Vulkan verification plans (strictly NEVER routes PS5 to PS3/X360 PPC oracles).
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import struct
from typing import Any, Callable

NAME = "PS5 RDNA2 AGC Command & Auditor"
ABOUT = "Decode PS5 RDNA2/AGC PM4 DCB/ACB packets, NGG/Wave32/RT/DCC hazards, and build PS5 audit plans."
REQUEST_WORD = "AGCCMD"

_REQUEST_MAX = 400
_MAX_HEX_BYTES = 256 * 1024
_MAX_PACKETS = 4096
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on", "stop"})

AGC_PM4_OPCODES: dict[int, str] = {
    0x10: "IT_NOP",
    0x12: "IT_SET_BASE",
    0x13: "IT_CLEAR_STATE",
    0x15: "IT_DISPATCH_DIRECT",
    0x16: "IT_DISPATCH_INDIRECT",
    0x1D: "IT_ATOMIC_GDS",
    0x27: "IT_DRAW_INDEX_2",
    0x28: "IT_CONTEXT_CONTROL",
    0x2D: "IT_DRAW_INDEX_AUTO",
    0x2F: "IT_NUM_INSTANCES",
    0x37: "IT_WRITE_DATA",
    0x3C: "IT_WAIT_REG_MEM",
    0x3F: "IT_INDIRECT_BUFFER",
    0x40: "IT_COPY_DATA",
    0x46: "IT_EVENT_WRITE",
    0x47: "IT_EVENT_WRITE_EOP",
    0x49: "IT_RELEASE_MEM",
    0x4C: "IT_DISPATCH_MESH_INDIRECT_MULTI",
    0x4D: "IT_DISPATCH_MESH_DIRECT",
    0x50: "IT_DMA_DATA",
    0x58: "IT_ACQUIRE_MEM",
    0x69: "IT_SET_CONTEXT_REG",
    0x76: "IT_SET_SH_REG",
    0x79: "IT_SET_UCONFIG_REG",
}

AGC_SH_REGS: dict[int, str] = {
    0x204: "COMPUTE_START_X",
    0x207: "COMPUTE_NUM_THREAD_X",
    0x208: "COMPUTE_NUM_THREAD_Y",
    0x209: "COMPUTE_NUM_THREAD_Z",
    0x20C: "COMPUTE_PGM_LO",
    0x20D: "COMPUTE_PGM_HI",
    0x212: "COMPUTE_PGM_RSRC1",
    0x213: "COMPUTE_PGM_RSRC2",
    0x215: "COMPUTE_RESOURCE_LIMITS",
    0x228: "COMPUTE_PGM_RSRC3",
    0x240: "COMPUTE_USER_DATA_0",
    0x241: "COMPUTE_USER_DATA_1",
    0x242: "COMPUTE_USER_DATA_2",
    0x243: "COMPUTE_USER_DATA_3",
}

AGC_CONTEXT_REGS: dict[int, str] = {
    0x000: "DB_RENDER_CONTROL",
    0x005: "DB_HTILE_DATA_BASE",
    0x080: "CB_TARGET_MASK",
    0x200: "DB_DEPTH_CONTROL",
    0x201: "DB_EQAA",
    0x284: "GE_CNTL",
    0x2B0: "DB_SHADER_CONTROL",
    0x31C: "CB_COLOR0_INFO",
    0x325: "CB_COLOR0_DCC_BASE",
}

PS5_UNIQUE_QUIRKS: dict[str, dict[str, Any]] = {
    "agc_gpu_written_ib_and_queued_writer": {
        "difficulty": "hard",
        "hardware_fact": "Compute dispatches or queued draw-pipeline writes can patch an INDIRECT_BUFFER (0x3F) or DISPATCH_INDIRECT (0x16) argument block right before a WAIT_REG_MEM (0x3C) gate releases.",
        "pc_gap": "Vulkan/DX12 command buffers are immutable after recording; host drivers cannot execute GPU-mutated command packets directly.",
        "mitigation": "Track guest memory write ranges across ACB/DCB queues; drain/stall at WAIT_REG_MEM and re-parse target IB/args on host after completion.",
    },
    "rdna2_ngg_primitive_shaders": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "PS5 Oberon executes geometry via Next-Generation Geometry (NGG) primitive shaders (fused VS+GS in WGP-wide waves with LDS vertex/primitive compaction and GDS counters).",
        "pc_gap": "Vulkan VK_EXT_mesh_shader has different threadgroup/export semantics and lacks direct AMD NGG primitive-ID/LDS compaction intrinsics.",
        "mitigation": "Lower NGG primitive shaders to Vulkan mesh shaders or compute-prepass + indirect draw, flagging GDS/export edge cases.",
    },
    "rdna2_hardware_bvh_ray_intersect": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "Oberon exposes raw image_bvh64_intersect_ray instructions traversing game-managed AMD BVH4 (Box16/Box32) nodes directly in GDDR6.",
        "pc_gap": "Vulkan VK_KHR_ray_query / DXR completely hides acceleration structure memory layouts and forbids raw BVH node pointer traversal.",
        "mitigation": "Emulate image_bvh64_intersect_ray in software compute/shader math (box/triangle intersection) or rebuild shadow VK acceleration structures.",
    },
    "rdna2_dcc_htile_compute_metadata": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "PS5 games read/write Delta Color Compression (DCC) metadata (CB_COLOR0_DCC_BASE), HTILE, and FMASK directly from compute shaders and fast-clear via WRITE_DATA/DMA.",
        "pc_gap": "PC Vulkan/DX12 drivers keep DCC/HTILE compression layouts strictly opaque and vendor-specific.",
        "mitigation": "Intercept DCC/HTILE clear patterns and decompress/re-encode or maintain shadow metadata buffers for compute readers.",
    },
    "rdna2_wave32_vs_wave64_dpp": {
        "difficulty": "hard",
        "hardware_fact": "Oberon dynamically runs Wave32 or Wave64 per shader with WGP mode, DPP swizzles, ds_bpermute, and s_sendmsg.",
        "pc_gap": "NVIDIA GPUs are fixed Wave32; Wave64 ballot masks (uint64_t) and cross-lane reductions break if naively lowered to 32-lane warps.",
        "mitigation": "Emit subgroup-size-aware SPIR-V (VK_EXT_subgroup_size_control) or emulate Wave64 via paired Wave32 + LDS exchange.",
    },
    "agc_unregistered_label_and_misaligned_indirect": {
        "difficulty": "hard",
        "hardware_fact": "ACB/DCB label writes (IT_RELEASE_MEM 0x49 / IT_WRITE_DATA 0x37) and GPU-written indirect argument blocks operate on unified 16 GiB GDDR6 with strict 4B/256B alignment and guest allocation registration.",
        "pc_gap": "Writing GPU labels to unregistered host mappings or misaligned indirect arg offsets causes silent corruption or Vulkan device-lost.",
        "mitigation": "Validate every label/indirect address against registered guest memory ranges and check 4-byte/64-KiB alignment before submission.",
    },
    "agc_packed_color_late_kill_merge": {
        "difficulty": "hard",
        "hardware_fact": "1-sample packed color target merges (4_4_4_4, 11_11_10) with late pixel kill + depth write evaluate depth after kill.",
        "pc_gap": "Forcing EarlyFragmentTests on PC GPUs writes depth for killed fragments and miscounts occlusion queries.",
        "mitigation": "Split draw into depth pass + EQUAL-depth color merge pass, or require fragmentShaderPixelInterlock.",
    },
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


def _parse_dwords(raw_input: Any, endian: str = "little") -> list[int]:
    if endian not in ("little", "big"):
        raise ValueError("endian must be 'little' or 'big'")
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
        fmt = "<I" if endian == "little" else ">I"
        return [struct.unpack_from(fmt, raw, i)[0] for i in range(0, len(raw), 4)]
    raise ValueError("pm4 must be a hex string or list of uint32 dwords")


def decode_rdna2_compute_rsrc(rsrc1: int, rsrc2: int, rsrc3: int = 0) -> dict[str, Any]:
    """Decode RDNA2 / Oberon COMPUTE_PGM_RSRC1/2/3."""
    vgpr_gran = 8  # Wave32 uses 8-VGPR granularity on RDNA2 (4 for Wave64)
    vgprs = ((rsrc1 & 0x3F) + 1) * vgpr_gran
    wgp_mode = bool((rsrc1 >> 29) & 1)
    mem_ordered = bool((rsrc1 >> 30) & 1)
    fwd_progress = bool((rsrc1 >> 31) & 1)
    user_sgprs = (rsrc2 >> 1) & 0x1F
    tgid_x = bool((rsrc2 >> 7) & 1)
    tgid_y = bool((rsrc2 >> 8) & 1)
    tgid_z = bool((rsrc2 >> 9) & 1)
    lds_bytes = ((rsrc2 >> 15) & 0x1FF) * 512
    shared_vgprs = (rsrc3 & 0xF) * 8
    return {
        "vgprs_wave32_est": vgprs,
        "wgp_mode": wgp_mode,
        "mem_ordered": mem_ordered,
        "fwd_progress": fwd_progress,
        "user_sgprs": user_sgprs,
        "tgid_xyz": [tgid_x, tgid_y, tgid_z],
        "lds_bytes": lds_bytes,
        "shared_vgprs": shared_vgprs,
    }


def decode_rdna2_vsharp(words: list[int]) -> dict[str, Any]:
    """Decode RDNA2 128-bit (4-dword) V# Buffer Descriptor."""
    if len(words) != 4:
        raise ValueError("RDNA2 V# descriptor requires exactly 4 uint32 words")
    w0, w1, w2, w3 = (w & 0xFFFFFFFF for w in words)
    base_addr = w0 | ((w1 & 0xFFFF) << 32)
    stride = (w1 >> 16) & 0x3FFF
    swizzle_en = bool((w1 >> 31) & 1)
    num_records = w2
    sel_map = {0: "0", 1: "1", 4: "R", 5: "G", 6: "B", 7: "A"}
    dst_sel = "".join(sel_map.get((w3 >> (i * 3)) & 0x7, "?") for i in range(4))
    fmt7 = (w3 >> 12) & 0x7F
    oob_sel = (w3 >> 28) & 0x3
    oob_names = {0: "INDEX_OR_OFFSET", 1: "OFFSET_ONLY", 2: "CHECKED_DISABLED", 3: "COMPLETE_STRUCT"}
    return {
        "kind": "RDNA2_V#",
        "base_addr": f"0x{base_addr:012X}",
        "stride_bytes": stride,
        "num_records": num_records,
        "dst_sel": dst_sel,
        "format_7bit": fmt7,
        "oob_select": oob_names.get(oob_sel, str(oob_sel)),
        "swizzle_enable": swizzle_en,
        "aligned_256b": (base_addr & 0xFF) == 0,
    }


@dataclass
class DecodedAgcPacket:
    offset_bytes: int
    opcode: int
    opcode_name: str
    count_dwords: int
    compute_bit: bool
    details: dict[str, Any] = field(default_factory=dict)


class AgcPm4Auditor:
    """Stateful PS5 RDNA2/AGC PM4 DCB/ACB decoder & hardware-quirk auditor."""

    def __init__(self) -> None:
        self.sh_regs: dict[int, int] = {}
        self.ctx_regs: dict[int, int] = {}
        self.draws: list[dict[str, Any]] = []
        self.dispatches: list[dict[str, Any]] = []
        self.hazards: list[str] = []
        self._saw_compute_write = False
        self._saw_wait_gate = False

    @staticmethod
    def encode_pkt3(opcode: int, body: list[int], *, compute: bool = False) -> list[int]:
        if not body:
            raise ValueError("AGC PM4 Type-3 packet requires at least 1 body dword")
        hdr = (3 << 30) | (((len(body) - 1) & 0x3FFF) << 16) | ((opcode & 0xFF) << 8) | (2 if compute else 0)
        return [hdr, *(v & 0xFFFFFFFF for v in body)]

    def _audit_graphics_state(self) -> None:
        if 0x325 in self.ctx_regs and self.ctx_regs[0x325] != 0:
            self.hazards.append("CB_COLOR0_DCC_BASE active: verify no compute shader directly aliases opaque DCC metadata")
        if 0x005 in self.ctx_regs and self.ctx_regs[0x005] != 0:
            self.hazards.append("DB_HTILE_DATA_BASE active: verify no compute shader directly aliases opaque HTILE metadata")
        kill_en = bool((self.ctx_regs.get(0x2B0, 0) >> 6) & 1)
        z_write = bool((self.ctx_regs.get(0x200, 0) >> 2) & 1)
        if kill_en and z_write:
            self.hazards.append("Late-kill + depth-write draw: requires two-pass EQUAL split or pixel interlock on PC GPUs")

    def decode(self, dwords: list[int]) -> dict[str, Any]:
        packets: list[DecodedAgcPacket] = []
        idx = 0
        n = len(dwords)
        while idx < n:
            if len(packets) >= _MAX_PACKETS:
                self.hazards.append(f"Stopped decoding at {_MAX_PACKETS} packet cap")
                break
            hdr = dwords[idx]
            off = idx * 4
            pkt_type = (hdr >> 30) & 0x3
            if pkt_type == 2:
                packets.append(DecodedAgcPacket(off, 0x10, "IT_TYPE2_NOP", 0, False))
                idx += 1
                continue
            if pkt_type != 3:
                raise ValueError(f"Unsupported AGC PM4 Type-{pkt_type} header 0x{hdr:08X} at byte {off}")

            if hdr == 0xFFFF1000:
                packets.append(DecodedAgcPacket(off, 0x10, "IT_NOP_1DW", 0, False))
                idx += 1
                continue

            count = ((hdr >> 16) & 0x3FFF) + 1
            opcode = (hdr >> 8) & 0xFF
            compute = bool((hdr >> 1) & 1)
            op_name = AGC_PM4_OPCODES.get(opcode, f"IT_UNKNOWN_0x{opcode:02X}")
            if idx + 1 + count > n:
                raise ValueError(f"Truncated AGC PM4 {op_name} at byte {off} (needs {count} dwords)")
            body = dwords[idx + 1 : idx + 1 + count]
            details: dict[str, Any] = {}

            if opcode == 0x76:  # SET_SH_REG
                base = body[0] & 0xFFFF
                writes = []
                for j, val in enumerate(body[1:]):
                    reg = base + j
                    self.sh_regs[reg] = val
                    writes.append({"reg": f"0x{reg:03X}", "name": AGC_SH_REGS.get(reg, "SH_REG"), "val": f"0x{val:08X}"})
                details["writes"] = writes
            elif opcode == 0x69:  # SET_CONTEXT_REG
                base = body[0] & 0xFFFF
                writes = []
                for j, val in enumerate(body[1:]):
                    reg = base + j
                    self.ctx_regs[reg] = val
                    writes.append({"reg": f"0x{reg:03X}", "name": AGC_CONTEXT_REGS.get(reg, "CTX_REG"), "val": f"0x{val:08X}"})
                details["writes"] = writes
            elif opcode == 0x15:  # DISPATCH_DIRECT
                init = body[3] if len(body) >= 4 else 0
                wave32 = bool((init >> 15) & 1)
                disp = {"opcode": op_name, "groups": body[:3], "wave_mode": "Wave32" if wave32 else "Wave64"}
                if not wave32:
                    self.hazards.append(f"IT_DISPATCH_DIRECT at byte {off} uses Wave64: check subgroup ballot portability on Wave32 GPUs")
                if 0x212 in self.sh_regs or 0x213 in self.sh_regs:
                    disp["rsrc"] = decode_rdna2_compute_rsrc(
                        self.sh_regs.get(0x212, 0), self.sh_regs.get(0x213, 0), self.sh_regs.get(0x228, 0)
                    )
                self.dispatches.append(disp)
                self._saw_compute_write = True
                details = disp
            elif opcode == 0x16:  # DISPATCH_INDIRECT
                addr = (body[0] | ((body[1] & 0xFFFF) << 32)) if len(body) >= 2 else 0
                if addr & 0x3:
                    self.hazards.append(f"IT_DISPATCH_INDIRECT at byte {off} has misaligned args address 0x{addr:012X}")
                if self._saw_compute_write:
                    self.hazards.append(f"IT_DISPATCH_INDIRECT at byte {off} follows compute dispatch: GPU-written indirect args hazard")
                disp = {"opcode": op_name, "args_addr": f"0x{addr:012X}"}
                self.dispatches.append(disp)
                details = disp
            elif opcode == 0x3C:  # WAIT_REG_MEM
                self._saw_wait_gate = True
                details = {"engine_op": f"0x{body[0]:08X}", "dwords": len(body)}
            elif opcode == 0x3F:  # INDIRECT_BUFFER
                addr = (body[0] | ((body[1] & 0xFFFF) << 32)) if len(body) >= 2 else 0
                size = (body[2] & 0xFFFFF) if len(body) >= 3 else 0
                if self._saw_compute_write or self._saw_wait_gate:
                    self.hazards.append(
                        f"IT_INDIRECT_BUFFER at byte {off} after compute/WAIT_REG_MEM: GPU-written IB requires host stall & re-parse"
                    )
                details = {"ib_addr": f"0x{addr:012X}", "ib_dwords": size}
            elif opcode in (0x37, 0x49):  # WRITE_DATA / RELEASE_MEM (labels)
                details = {"label_op": op_name, "dwords": len(body), "head": f"0x{body[0]:08X}"}
            elif opcode in (0x4C, 0x4D):  # DISPATCH_MESH_* (NGG / Mesh)
                self._audit_graphics_state()
                self.hazards.append(f"{op_name} at byte {off}: NGG/Mesh dispatch requires VK_EXT_mesh_shader lowering")
                draw = {"opcode": op_name, "dwords": len(body)}
                self.draws.append(draw)
                details = draw
            elif opcode in (0x27, 0x2D):  # DRAW_INDEX_*
                self._audit_graphics_state()
                draw = {"opcode": op_name, "dwords": len(body), "count_arg": body[0] if body else 0}
                self.draws.append(draw)
                details = draw
            else:
                details = {"dwords": len(body), "head": f"0x{body[0]:08X}"}

            packets.append(DecodedAgcPacket(off, opcode, op_name, count, compute, details))
            idx += 1 + count

        return {
            "target": "ps5",
            "gpu": "Oberon RDNA2 (gfx1013 / AGC)",
            "dwords_decoded": n,
            "packet_count": len(packets),
            "draw_count": len(self.draws),
            "dispatch_count": len(self.dispatches),
            "draws": self.draws,
            "dispatches": self.dispatches,
            "hazards": self.hazards,
            "packets": [asdict(p) for p in packets],
        }


def build_ps5_verification_queue(profile: str = "agc_full") -> dict[str, Any]:
    keys = list(PS5_UNIQUE_QUIRKS.keys()) if profile == "agc_full" else [
        "agc_gpu_written_ib_and_queued_writer",
        "rdna2_ngg_primitive_shaders",
        "rdna2_hardware_bvh_ray_intersect",
    ]
    return {
        "ok": True,
        "target": "ps5",
        "arch": "Zen 2 x86_64 + Oberon RDNA2 (gfx1013 / AGC)",
        "profile": profile,
        "hardware_boundary": "PS5 uses host x86_64 / Vulkan test device or real PS5 homebrew ELF; NEVER substitute --on ps3 or --on x360.",
        "quirks_to_audit": {k: PS5_UNIQUE_QUIRKS[k] for k in keys},
    }


class PortableHelper:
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
        "name": "ps5_agc_pm4_audit",
        "description": "Decode PS5 RDNA2/AGC PM4 DCB/ACB packets and audit GPU-written IB, Wave64, NGG, DCC, and late-kill hazards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pm4": {"description": "Hex string or list of uint32 PM4 dwords"},
                "endian": {"type": "string", "enum": ["little", "big"], "default": "little"},
            },
            "required": ["pm4"],
        },
    },
    {
        "name": "ps5_agc_rsrc_decode",
        "description": "Decode PS5 RDNA2 COMPUTE_PGM_RSRC1/2/3 or a 128-bit RDNA2 V# buffer descriptor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rsrc1": {"type": "integer"},
                "rsrc2": {"type": "integer"},
                "rsrc3": {"type": "integer", "default": 0},
                "vsharp": {"type": "array", "items": {"type": "integer"}},
            },
        },
    },
    {
        "name": "ps5_agc_quirks_queue",
        "description": "List PS5 RDNA2/AGC non-portable hardware quirks (NGG, BVH4 RT, DCC, GPU-IB) and verification rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "enum": ["agc_full", "hardest_only"], "default": "agc_full"},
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
    if name == "ps5_agc_pm4_audit":
        if "pm4" not in args:
            raise ValueError("missing required argument 'pm4'")
        dwords = _parse_dwords(args["pm4"], str(args.get("endian", "little")))
        return AgcPm4Auditor().decode(dwords)
    if name == "ps5_agc_rsrc_decode":
        out: dict[str, Any] = {"ok": True}
        if "rsrc1" in args or "rsrc2" in args:
            out["compute_rsrc"] = decode_rdna2_compute_rsrc(
                int(args.get("rsrc1", 0)), int(args.get("rsrc2", 0)), int(args.get("rsrc3", 0))
            )
        if "vsharp" in args:
            words = [int(x, 0) if isinstance(x, str) else int(x) for x in args["vsharp"]]
            out["vsharp"] = decode_rdna2_vsharp(words)
        return out
    if name == "ps5_agc_quirks_queue":
        return build_ps5_verification_queue(profile=str(args.get("profile", "agc_full")))
    raise ValueError(f"unknown tool {name!r}")


def _solve_helper(raw: str) -> str:
    ks = _killswitch_reason(None)
    if ks:
        raise ValueError(ks)
    text = raw.strip()
    if text.startswith("{"):
        obj = json.loads(text)
        tool = str(obj.pop("tool", "ps5_agc_pm4_audit"))
        return json.dumps(call(tool, obj), sort_keys=True)
    if text.lower().startswith("quirk"):
        return json.dumps(call("ps5_agc_quirks_queue", {"profile": "agc_full"}), sort_keys=True)
    return json.dumps(call("ps5_agc_pm4_audit", {"pm4": text}), sort_keys=True)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_helper,
        "`AGCCMD: <hex_dwords | quirks | json>` audits PS5 RDNA2/AGC PM4 buffers, RSRC/V#, and quirks",
        rounds=4,
    )


def _self_test() -> int:
    # Clean Wave32 compute dispatch + label write
    clean: list[int] = []
    clean += AgcPm4Auditor.encode_pkt3(0x76, [0x20C, 0x001000, 0x00])
    clean += AgcPm4Auditor.encode_pkt3(0x15, [1, 1, 1, 0x8041], compute=True)  # bit 15 = Wave32
    clean += AgcPm4Auditor.encode_pkt3(0x37, [0x00100200, 0x00200000, 0x00000000, 1])
    dec = call("ps5_agc_pm4_audit", {"pm4": clean})
    assert dec["dispatch_count"] == 1 and dec["dispatches"][0]["wave_mode"] == "Wave32"
    assert dec["hazards"] == []

    r = call("ps5_agc_rsrc_decode", {"rsrc1": 0xE0000003, "rsrc2": 0x00000088, "vsharp": [0x00100000, 0x00100000, 64, 0x31016FAC]})
    assert r["compute_rsrc"]["wgp_mode"] is True and r["vsharp"]["aligned_256b"] is True

    q = call("ps5_agc_quirks_queue", {"profile": "agc_full"})
    assert q["ok"] and "rdna2_hardware_bvh_ray_intersect" in q["quirks_to_audit"]
    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--audit", default="", help="Hex PM4 dwords")
    ap.add_argument("--quirks", action="store_true", help="Dump PS5 RDNA2/AGC quirks")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.audit:
        print(json.dumps(call("ps5_agc_pm4_audit", {"pm4": args.audit}), indent=2))
        return 0
    if args.quirks:
        print(json.dumps(call("ps5_agc_quirks_queue", {"profile": "agc_full"}), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
