#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PS4 GCN (Liverpool / GNM) PM4 Command & Quirk Auditor.

100% pure Python 3.11+ standard library - drop into `modules/` or `garlic_queue/extended_modules/`,
or run standalone:
    python3 -I ps4_gcn_cmd_mod.py --self-test

Deep PS4 (Sea Islands / gfx701 Liverpool) hardware coverage:
  - Little-endian PM4 Type-3 decoder (SET_SH_REG 0x76, SET_CONTEXT_REG 0x69, SET_UCONFIG_REG 0x79,
    DRAW_INDEX_2 0x27, DRAW_INDEX_AUTO 0x2D, DISPATCH_DIRECT 0x15, DISPATCH_INDIRECT 0x16,
    EVENT_WRITE 0x46, EVENT_WRITE_EOP 0x47, ACQUIRE_MEM 0x58, WAIT_REG_MEM 0x3C, WRITE_DATA 0x37,
    INDIRECT_BUFFER 0x3F, CONTEXT_CONTROL 0x28, and GNM NOP hint packets 0x10).
  - Decodes 128-bit V# (Buffer) & 256-bit T# (Texture) descriptors, PGM_RSRC1/PGM_RSRC2
    VGPR/SGPR/LDS budgets, and 256-byte-aligned shader addresses.
  - Audits hard-to-mimic / non-portable PS4 GPU behaviors:
      * Non-coherent per-CU TCL1 / K$ caches across compute dispatches (missing ACQUIRE_MEM)
      * GPU-written / self-modifying Indirect Buffers & indirect dispatch args
      * HTILE (Hi-Z / fast-clear / compute-accessible depth metadata) & CMASK/FMASK (EQAA)
      * Late-kill packed color target merges (4_4_4_4 / 11_11_10) with depth writes
      * Onion (CPU-coherent) vs. Garlic (GPU-fast, non-coherent) unified GDDR5 memory hazards
  - Emits PS4-safe verification queues (ps4_helper_8082 / pc_x86 x86-64 checks + GNM audit plans;
    strictly NEVER routes PS4 x86-64/GCN to PS3/X360 PowerPC oracles).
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

NAME = "PS4 GCN GPU Command & Auditor"
ABOUT = "Decode PS4 GNM/GCN PM4 packets, V#/T# descriptors, cache/HTILE/EQAA hazards, and build test plans."
REQUEST_WORD = "GCNCMD"

_REQUEST_MAX = 400
_MAX_HEX_BYTES = 256 * 1024
_MAX_PACKETS = 4096
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on", "stop"})

# Key Sea Islands / Liverpool (gfx701) PM4 Type-3 opcodes
GCN_PM4_OPCODES: dict[int, str] = {
    0x10: "IT_NOP",
    0x12: "IT_SET_BASE",
    0x13: "IT_CLEAR_STATE",
    0x14: "IT_INDEX_BUFFER_SIZE",
    0x15: "IT_DISPATCH_DIRECT",
    0x16: "IT_DISPATCH_INDIRECT",
    0x1D: "IT_ATOMIC_GDS",
    0x27: "IT_DRAW_INDEX_2",
    0x28: "IT_CONTEXT_CONTROL",
    0x2A: "IT_INDEX_TYPE",
    0x2D: "IT_DRAW_INDEX_AUTO",
    0x2E: "IT_DRAW_INDEX_IMMD",
    0x2F: "IT_NUM_INSTANCES",
    0x37: "IT_WRITE_DATA",
    0x3C: "IT_WAIT_REG_MEM",
    0x3F: "IT_INDIRECT_BUFFER",
    0x40: "IT_COPY_DATA",
    0x46: "IT_EVENT_WRITE",
    0x47: "IT_EVENT_WRITE_EOP",
    0x48: "IT_EVENT_WRITE_EOS",
    0x49: "IT_RELEASE_MEM",
    0x50: "IT_DMA_DATA",
    0x58: "IT_ACQUIRE_MEM",
    0x69: "IT_SET_CONTEXT_REG",
    0x76: "IT_SET_SH_REG",
    0x79: "IT_SET_UCONFIG_REG",
}

# SH register offsets (relative to 0x2C00 / 0xB000 byte base)
GCN_SH_REGS: dict[int, str] = {
    0x204: "COMPUTE_START_X",
    0x205: "COMPUTE_START_Y",
    0x206: "COMPUTE_START_Z",
    0x207: "COMPUTE_NUM_THREAD_X",
    0x208: "COMPUTE_NUM_THREAD_Y",
    0x209: "COMPUTE_NUM_THREAD_Z",
    0x20C: "COMPUTE_PGM_LO",
    0x20D: "COMPUTE_PGM_HI",
    0x212: "COMPUTE_PGM_RSRC1",
    0x213: "COMPUTE_PGM_RSRC2",
    0x215: "COMPUTE_RESOURCE_LIMITS",
    0x216: "COMPUTE_STATIC_THREAD_MGMT_SE0",
    0x217: "COMPUTE_STATIC_THREAD_MGMT_SE1",
    0x218: "COMPUTE_TMPRING_SIZE",
    0x240: "COMPUTE_USER_DATA_0",
    0x241: "COMPUTE_USER_DATA_1",
    0x242: "COMPUTE_USER_DATA_2",
    0x243: "COMPUTE_USER_DATA_3",
    0x008: "SPI_SHADER_PGM_LO_PS",
    0x009: "SPI_SHADER_PGM_HI_PS",
    0x00A: "SPI_SHADER_PGM_RSRC1_PS",
    0x00B: "SPI_SHADER_PGM_RSRC2_PS",
    0x048: "SPI_SHADER_PGM_LO_VS",
    0x049: "SPI_SHADER_PGM_HI_VS",
    0x04A: "SPI_SHADER_PGM_RSRC1_VS",
    0x04B: "SPI_SHADER_PGM_RSRC2_VS",
}

# Context register offsets (relative to 0xA000 / 0x28000 byte base)
GCN_CONTEXT_REGS: dict[int, str] = {
    0x000: "DB_RENDER_CONTROL",
    0x001: "DB_COUNT_CONTROL",
    0x002: "DB_DEPTH_VIEW",
    0x003: "DB_RENDER_OVERRIDE",
    0x004: "DB_RENDER_OVERRIDE2",
    0x005: "DB_HTILE_DATA_BASE",
    0x00F: "DB_Z_INFO",
    0x010: "DB_STENCIL_INFO",
    0x011: "DB_Z_READ_BASE",
    0x013: "DB_Z_WRITE_BASE",
    0x080: "CB_TARGET_MASK",
    0x081: "CB_SHADER_MASK",
    0x08E: "CB_COLOR_CONTROL",
    0x1C0: "SPI_SHADER_Z_FORMAT",
    0x1C1: "SPI_SHADER_COL_FORMAT",
    0x200: "DB_DEPTH_CONTROL",
    0x201: "DB_EQAA",
    0x2B0: "DB_SHADER_CONTROL",
    0x318: "CB_COLOR0_BASE",
    0x319: "CB_COLOR0_PITCH",
    0x31A: "CB_COLOR0_SLICE",
    0x31B: "CB_COLOR0_VIEW",
    0x31C: "CB_COLOR0_INFO",
    0x31D: "CB_COLOR0_ATTRIB",
    0x31F: "CB_COLOR0_CMASK",
    0x321: "CB_COLOR0_FMASK",
}

# UCONFIG register offsets (relative to 0xC000)
GCN_UCONFIG_REGS: dict[int, str] = {
    0x242: "VGT_PRIMITIVE_TYPE",
    0x243: "VGT_INDEX_TYPE",
}

# Deep catalog of PS4 GCN quirks that are hard or impossible to mimic 1:1 on PC APIs
PS4_UNIQUE_QUIRKS: dict[str, dict[str, Any]] = {
    "tcl1_kcache_non_coherent": {
        "difficulty": "hard",
        "hardware_fact": "Per-CU Vector L1 (TCL1) and Scalar Cache (K$) are NOT coherent across compute dispatches.",
        "pc_gap": "PC Vulkan/DX12 drivers often hide L1 flushes behind coarse barriers; missing ACQUIRE_MEM (bits 22|27) causes silent stale reads on PS4.",
        "mitigation": "Emit IT_ACQUIRE_MEM with CP_COHER_CNTL=(1<<22)|(1<<27) or EVENT_WRITE_EOP cache flush between producer/consumer dispatches.",
    },
    "eqaa_fmask_decoupled_samples": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "Liverpool DB_EQAA decouples coverage samples (up to 16x) from stored color fragments (2x/4x/8x) via FMASK indirection.",
        "pc_gap": "Standard Vulkan/DX12 MSAA couples coverage and fragment count 1:1; AMD-only VK_AMD_mixed_attachment_samples is absent on NVIDIA/Intel.",
        "mitigation": "Fallback to full-rate MSAA or custom resolve compute shader reading emulated FMASK table; mark coverage-only fidelity as approximated.",
    },
    "htile_compute_metadata": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "HTILE stores per-8x8-tile min/max Z, Z-mask, and fast-clear bits in Garlic RAM; PS4 games read/write HTILE directly in compute shaders.",
        "pc_gap": "Vulkan/DX12 forbid raw CPU/shader access to vendor-opaque Hi-Z compression metadata.",
        "mitigation": "Intercept HTILE clear/decompress patterns (DB_RENDER_CONTROL) or maintain a shadow software HTILE buffer for compute readers.",
    },
    "gpu_written_indirect_buffer": {
        "difficulty": "hard",
        "hardware_fact": "Compute dispatches can write raw PM4 packets into a DCB/IB right before WAIT_REG_MEM + INDIRECT_BUFFER executes them.",
        "pc_gap": "Vulkan/DX12 command buffers are immutable after recording; GPU cannot generate arbitrary host command packets.",
        "mitigation": "Detect WRITE_DATA/compute writes targeting IB address ranges and stall/re-parse the IB on host after the gate resolves.",
    },
    "late_kill_packed_color_merge": {
        "difficulty": "hard",
        "hardware_fact": "Packed 4_4_4_4 / 11_11_10 partial-write merges with shader discard (kill) + depth write evaluate depth after kill on PS4.",
        "pc_gap": "Forcing EarlyFragmentTests on PC (e.g. NVIDIA) writes depth for killed fragments or miscounts occlusion queries.",
        "mitigation": "Split draw into depth-only + EQUAL-depth color-merge pass or require fragmentShaderPixelInterlock.",
    },
    "onion_vs_garlic_coherency": {
        "difficulty": "hard",
        "hardware_fact": "Unified 8 GiB GDDR5 is split into Onion (CPU-coherent, slower GPU bus) and Garlic (GPU-fast, non-coherent with CPU).",
        "pc_gap": "Discrete PC GPUs use separate VRAM + PCIe BAR; UMA aliasing & zero-copy pointer sharing require explicit write-watch / flush tracking.",
        "mitigation": "Track guest memory allocations, enforce 256B alignment, and flush GPU writes before CPU label/buffer reads.",
    },
    "addrlb_micro_macro_tiling": {
        "difficulty": "hard",
        "hardware_fact": "Liverpool uses 8x8 micro-tiles + pipe/bank/macro-tile swizzling (32 tile modes) that shaders can alias as raw buffers.",
        "pc_gap": "Host Vulkan/DX12 optimal tiling layouts are opaque and differ by vendor.",
        "mitigation": "Detile/retile on CPU/compute using exact Sea Islands AddrLib pipe/bank equations on buffer/image alias boundaries.",
    },
}

COHER_TCL1_BIT = 1 << 22
COHER_KCACHE_BIT = 1 << 27
COHER_CB_BIT = 1 << 6
COHER_DB_BIT = 1 << 7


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


def decode_vsharp(words: list[int]) -> dict[str, Any]:
    """Decode a 128-bit (4-dword) GCN V# Buffer Resource Descriptor."""
    if len(words) != 4:
        raise ValueError("V# descriptor requires exactly 4 uint32 words")
    w0, w1, w2, w3 = (w & 0xFFFFFFFF for w in words)
    base_addr = w0 | ((w1 & 0xFFFF) << 32)
    stride = (w1 >> 16) & 0x3FFF
    cache_swizzle = bool((w1 >> 30) & 1)
    swizzle_enable = bool((w1 >> 31) & 1)
    num_records = w2
    sel_map = {0: "0", 1: "1", 4: "R", 5: "G", 6: "B", 7: "A"}
    dst_sel = "".join(sel_map.get((w3 >> (i * 3)) & 0x7, "?") for i in range(4))
    num_fmt = (w3 >> 12) & 0x7
    data_fmt = (w3 >> 15) & 0xF
    add_tid = bool((w3 >> 23) & 1)
    return {
        "kind": "V#",
        "base_addr": f"0x{base_addr:012X}",
        "stride_bytes": stride,
        "num_records": num_records,
        "total_bytes": (num_records * stride) if stride else num_records,
        "dst_sel": dst_sel,
        "num_format_id": num_fmt,
        "data_format_id": data_fmt,
        "cache_swizzle": cache_swizzle,
        "swizzle_enable": swizzle_enable,
        "add_tid_enable": add_tid,
        "aligned_256b": (base_addr & 0xFF) == 0,
    }


def decode_tsharp(words: list[int]) -> dict[str, Any]:
    """Decode a 256-bit (8-dword) GCN T# Image/Texture Resource Descriptor."""
    if len(words) != 8:
        raise ValueError("T# descriptor requires exactly 8 uint32 words")
    w = [x & 0xFFFFFFFF for x in words]
    base_addr = (w[0] | ((w[1] & 0xFF) << 32)) << 8
    data_fmt = (w[1] >> 20) & 0x3F
    num_fmt = (w[1] >> 26) & 0xF
    width = (w[2] & 0x3FFF) + 1
    height = ((w[2] >> 14) & 0x3FFF) + 1
    sel_map = {0: "0", 1: "1", 4: "R", 5: "G", 6: "B", 7: "A"}
    dst_sel = "".join(sel_map.get((w[3] >> (i * 3)) & 0x7, "?") for i in range(4))
    base_level = (w[3] >> 12) & 0xF
    last_level = (w[3] >> 16) & 0xF
    tiling_idx = (w[3] >> 20) & 0x1F
    pow2_pad = bool((w[3] >> 25) & 1)
    tex_type = (w[3] >> 28) & 0xF
    depth = (w[4] & 0x1FFF) + 1
    pitch = ((w[4] >> 13) & 0x3FFF) + 1
    type_names = {
        8: "1D", 9: "2D", 10: "3D", 11: "CUBE",
        12: "1D_ARRAY", 13: "2D_ARRAY", 14: "2D_MSAA", 15: "2D_MSAA_ARRAY",
    }
    return {
        "kind": "T#",
        "base_addr": f"0x{base_addr:012X}",
        "type": type_names.get(tex_type, f"TYPE_{tex_type}"),
        "width": width,
        "height": height,
        "depth_or_slices": depth,
        "pitch": pitch,
        "mip_range": [base_level, last_level],
        "tiling_index": tiling_idx,
        "pow2_pad": pow2_pad,
        "dst_sel": dst_sel,
        "data_format_id": data_fmt,
        "num_format_id": num_fmt,
    }


def decode_compute_rsrc(rsrc1: int, rsrc2: int) -> dict[str, Any]:
    """Decode Liverpool COMPUTE_PGM_RSRC1 / RSRC2 register budgets."""
    vgprs = ((rsrc1 & 0x3F) + 1) * 4
    sgprs = (((rsrc1 >> 6) & 0xF) + 1) * 8
    float_mode = (rsrc1 >> 12) & 0xFF
    dx10_clamp = bool((rsrc1 >> 21) & 1)
    user_sgprs = (rsrc2 >> 1) & 0x1F
    tgid_x = bool((rsrc2 >> 7) & 1)
    tgid_y = bool((rsrc2 >> 8) & 1)
    tgid_z = bool((rsrc2 >> 9) & 1)
    lds_blocks = (rsrc2 >> 15) & 0x1FF
    return {
        "vgprs": vgprs,
        "sgprs": sgprs,
        "float_mode": f"0x{float_mode:02X}",
        "dx10_clamp": dx10_clamp,
        "user_sgprs": user_sgprs,
        "tgid_xyz": [tgid_x, tgid_y, tgid_z],
        "lds_bytes": lds_blocks * 512,
    }


@dataclass
class DecodedGcnPacket:
    offset_bytes: int
    opcode: int
    opcode_name: str
    count_dwords: int
    compute_bit: bool
    predicated: bool
    details: dict[str, Any] = field(default_factory=dict)


class GcnPm4Auditor:
    """Stateful PS4 Liverpool (gfx701) PM4 command-buffer decoder & hazard auditor."""

    def __init__(self) -> None:
        self.sh_regs: dict[int, int] = {}
        self.ctx_regs: dict[int, int] = {}
        self.uconfig_regs: dict[int, int] = {}
        self.draws: list[dict[str, Any]] = []
        self.dispatches: list[dict[str, Any]] = []
        self.hazards: list[str] = []
        self._dirty_compute_l1 = False
        self._saw_wait_reg_mem = False

    @staticmethod
    def encode_pkt3(opcode: int, body: list[int], *, compute: bool = False, predicated: bool = False) -> list[int]:
        if not body:
            raise ValueError("GCN PM4 Type-3 packet requires at least 1 body dword")
        hdr = (
            (3 << 30)
            | (((len(body) - 1) & 0x3FFF) << 16)
            | ((opcode & 0xFF) << 8)
            | (2 if compute else 0)
            | (1 if predicated else 0)
        )
        return [hdr, *(v & 0xFFFFFFFF for v in body)]

    def _check_compute_resources(self) -> dict[str, Any]:
        lo = self.sh_regs.get(0x20C, 0)
        hi = self.sh_regs.get(0x20D, 0)
        addr = ((hi & 0xFF) << 40) | (lo << 8)
        rsrc = None
        if 0x212 in self.sh_regs or 0x213 in self.sh_regs:
            rsrc = decode_compute_rsrc(self.sh_regs.get(0x212, 0), self.sh_regs.get(0x213, 0))
            if rsrc["lds_bytes"] > 65536:
                self.hazards.append(f"COMPUTE_PGM_RSRC2 LDS allocation {rsrc['lds_bytes']}B exceeds 64 KiB CU limit")
            if rsrc["user_sgprs"] > 16:
                self.hazards.append(f"COMPUTE_PGM_RSRC2 user_sgprs={rsrc['user_sgprs']} exceeds 16 USER_DATA slots")
        return {"pgm_addr": f"0x{addr:012X}", "rsrc": rsrc}

    def _audit_graphics_quirks(self) -> None:
        # Check EQAA (decoupled samples)
        eqaa = self.ctx_regs.get(0x201)
        if eqaa is not None:
            max_anchor = (eqaa >> 0) & 0x7
            ps_iter = (eqaa >> 4) & 0x7
            cov_samples = (eqaa >> 8) & 0x7
            if cov_samples > max_anchor or cov_samples > ps_iter:
                self.hazards.append(
                    f"DB_EQAA decoupled coverage ({1 << cov_samples}x) vs fragments ({1 << max_anchor}x): cannot mimic 1:1 on standard Vulkan/DX12 MSAA"
                )
        # Check HTILE base
        if 0x005 in self.ctx_regs and self.ctx_regs[0x005] != 0:
            self.hazards.append("DB_HTILE_DATA_BASE active: verify no compute shader directly aliases opaque HTILE metadata")
        # Check late-kill + depth-write hazard
        db_shader = self.ctx_regs.get(0x2B0, 0)
        db_ctrl = self.ctx_regs.get(0x200, 0)
        kill_enable = bool((db_shader >> 6) & 1)
        z_write = bool((db_ctrl >> 2) & 1)
        if kill_enable and z_write:
            self.hazards.append(
                "DB_SHADER_CONTROL.KILL_ENABLE + DB_DEPTH_CONTROL.Z_WRITE_ENABLE: late-kill depth write requires split pass or interlock on PC GPUs"
            )

    def decode(self, dwords: list[int]) -> dict[str, Any]:
        packets: list[DecodedGcnPacket] = []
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
                packets.append(DecodedGcnPacket(off, 0x10, "IT_TYPE2_NOP", 0, False, False))
                idx += 1
                continue
            if pkt_type != 3:
                raise ValueError(f"Unsupported GCN PM4 Type-{pkt_type} header 0x{hdr:08X} at byte {off}")

            count = ((hdr >> 16) & 0x3FFF) + 1
            opcode = (hdr >> 8) & 0xFF
            compute = bool((hdr >> 1) & 1)
            pred = bool(hdr & 1)
            op_name = GCN_PM4_OPCODES.get(opcode, f"IT_UNKNOWN_0x{opcode:02X}")

            # Special-case 1-dword Type-3 NOP (0xC0001000 with count=0x3FFF -> 0 body dwords)
            if hdr == 0xFFFF1000:
                packets.append(DecodedGcnPacket(off, opcode, "IT_NOP_1DW", 0, compute, pred))
                idx += 1
                continue

            if idx + 1 + count > n:
                raise ValueError(f"Truncated GCN PM4 {op_name} at byte {off} (needs {count} dwords, have {n - idx - 1})")
            body = dwords[idx + 1 : idx + 1 + count]
            details: dict[str, Any] = {}

            if opcode == 0x76:  # SET_SH_REG
                base = body[0] & 0xFFFF
                writes = []
                for j, val in enumerate(body[1:]):
                    reg = base + j
                    self.sh_regs[reg] = val
                    writes.append({"reg": f"0x{reg:03X}", "name": GCN_SH_REGS.get(reg, "SH_REG"), "val": f"0x{val:08X}"})
                details["writes"] = writes
            elif opcode == 0x69:  # SET_CONTEXT_REG
                base = body[0] & 0xFFFF
                writes = []
                for j, val in enumerate(body[1:]):
                    reg = base + j
                    self.ctx_regs[reg] = val
                    writes.append({"reg": f"0x{reg:03X}", "name": GCN_CONTEXT_REGS.get(reg, "CTX_REG"), "val": f"0x{val:08X}"})
                details["writes"] = writes
            elif opcode == 0x79:  # SET_UCONFIG_REG
                base = body[0] & 0xFFFF
                writes = []
                for j, val in enumerate(body[1:]):
                    reg = base + j
                    self.uconfig_regs[reg] = val
                    writes.append({"reg": f"0x{reg:03X}", "name": GCN_UCONFIG_REGS.get(reg, "UCONFIG_REG"), "val": f"0x{val:08X}"})
                details["writes"] = writes
            elif opcode in (0x15, 0x16):  # DISPATCH_DIRECT / DISPATCH_INDIRECT
                if self._dirty_compute_l1:
                    self.hazards.append(
                        f"{op_name} at byte {off} follows a prior compute dispatch with no ACQUIRE_MEM (TCL1/K$ non-coherent on PS4)"
                    )
                if opcode == 0x15 and len(body) >= 4:
                    disp = {"opcode": op_name, "groups": [body[0], body[1], body[2]], "initiator": f"0x{body[3]:08X}"}
                else:
                    disp = {"opcode": op_name, "indirect_addr": f"0x{body[0]:08X}"}
                    if self._dirty_compute_l1:
                        self.hazards.append(f"GPU-written indirect dispatch args possible at byte {off}")
                disp.update(self._check_compute_resources())
                self.dispatches.append(disp)
                self._dirty_compute_l1 = True
                details = disp
            elif opcode == 0x58:  # ACQUIRE_MEM
                coher = body[0] if body else 0
                flushed_l1 = bool(coher & COHER_TCL1_BIT) and bool(coher & COHER_KCACHE_BIT)
                if flushed_l1:
                    self._dirty_compute_l1 = False
                else:
                    self.hazards.append(f"IT_ACQUIRE_MEM at byte {off} missing TCL1 (bit 22) or K$ (bit 27) invalidation")
                details = {"coher_cntl": f"0x{coher:08X}", "tcl1_kcache_invalidated": flushed_l1}
            elif opcode == 0x47:  # EVENT_WRITE_EOP
                event = body[0] if body else 0
                addr = (body[1] | ((body[2] & 0xFFFF) << 32)) if len(body) >= 3 else 0
                data_sel = (body[2] >> 29) & 0x7 if len(body) >= 3 else 0
                if (event & 0x3F) == 0x14:  # CACHE_FLUSH_AND_INV_TS
                    self._dirty_compute_l1 = False
                details = {"event": f"0x{event:08X}", "addr": f"0x{addr:012X}", "data_sel": data_sel}
            elif opcode == 0x3C:  # WAIT_REG_MEM
                self._saw_wait_reg_mem = True
                details = {"engine_op": f"0x{body[0]:08X}", "dwords": len(body)}
            elif opcode == 0x3F:  # INDIRECT_BUFFER
                ib_addr = (body[0] | ((body[1] & 0xFFFF) << 32)) if len(body) >= 2 else 0
                ib_size = (body[2] & 0xFFFFF) if len(body) >= 3 else 0
                if self._dirty_compute_l1 or self._saw_wait_reg_mem:
                    self.hazards.append(
                        f"IT_INDIRECT_BUFFER at byte {off} after compute/WAIT_REG_MEM: potential GPU-written indirect buffer (requires host re-parse)"
                    )
                details = {"ib_addr": f"0x{ib_addr:012X}", "ib_dwords": ib_size}
            elif opcode in (0x27, 0x2D, 0x2E):  # DRAW_INDEX_*
                self._audit_graphics_quirks()
                draw = {"opcode": op_name, "dwords": len(body), "count_arg": body[0] if body else 0}
                self.draws.append(draw)
                details = draw
            elif opcode == 0x10 and body:
                magic = body[0]
                details = {"gnm_hint": f"0x{magic:08X}", "is_gnm_marker": (magic & 0xFFFF0000) == 0x68750000}
            else:
                details = {"dwords": len(body), "head": f"0x{body[0]:08X}"}

            packets.append(DecodedGcnPacket(off, opcode, op_name, count, compute, pred, details))
            idx += 1 + count

        return {
            "target": "ps4",
            "gpu": "Liverpool GCN 1.1 (gfx701 / GNM)",
            "dwords_decoded": n,
            "packet_count": len(packets),
            "draw_count": len(self.draws),
            "dispatch_count": len(self.dispatches),
            "draws": self.draws,
            "dispatches": self.dispatches,
            "hazards": self.hazards,
            "packets": [asdict(p) for p in packets],
        }


def build_ps4_verification_queue(
    decoded: dict[str, Any] | None = None,
    *,
    profile: str = "gcn_full",
) -> dict[str, Any]:
    """Build PS4 x86-64 helper (:8082) + GNM/GCN hardware quirk verification payloads.

    Strictly respects console boundaries: PS4 is x86-64 + GCN, NEVER routed to PS3/X360 PPC oracles.
    """
    x86_checks = [
        {"test_id": "ps4-x86-001-add64-carry", "op": "add_u64", "a": "0xFFFFFFFFFFFFFFFF", "b": "0x0000000000000001"},
        {"test_id": "ps4-x86-002-sub64-borrow", "op": "sub_u64", "a": "0x0000000000000000", "b": "0x0000000000000001"},
        {"test_id": "ps4-x86-003-vsharp-align", "op": "and_u64", "a": "0x0000000100400100", "b": "0x00000000000000FF"},
    ]
    quirk_checks = list(PS4_UNIQUE_QUIRKS.keys()) if profile == "gcn_full" else ["tcl1_kcache_non_coherent", "gpu_written_indirect_buffer"]
    return {
        "ok": True,
        "target": "ps4",
        "arch": "x86_64 + GCN 1.1 (gfx701)",
        "profile": profile,
        "hardware_boundary": "PS4 uses ps4_helper_8082 (:8082) or --on pc (pc_x86); NEVER substitute --on ps3 or --on x360.",
        "ps4_helper_8082_requests": x86_checks,
        "quirks_to_audit": {k: PS4_UNIQUE_QUIRKS[k] for k in quirk_checks},
        "hazards_from_stream": (decoded or {}).get("hazards") or [],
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
        "name": "ps4_gcn_pm4_audit",
        "description": "Decode PS4 Liverpool GCN PM4 packets and audit TCL1/K$, EQAA, HTILE, and GPU-written IB hazards.",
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
        "name": "ps4_gcn_descriptor_decode",
        "description": "Decode a PS4 GCN 128-bit V# (4 dwords) or 256-bit T# (8 dwords) resource descriptor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "words": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["words"],
        },
    },
    {
        "name": "ps4_gcn_quirks_queue",
        "description": "List PS4 GCN non-portable hardware quirks and emit ps4_helper_8082 verification checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "enum": ["gcn_full", "compute_only"], "default": "gcn_full"},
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
    if name == "ps4_gcn_pm4_audit":
        if "pm4" not in args:
            raise ValueError("missing required argument 'pm4'")
        dwords = _parse_dwords(args["pm4"], str(args.get("endian", "little")))
        return GcnPm4Auditor().decode(dwords)
    if name == "ps4_gcn_descriptor_decode":
        words = args.get("words")
        if not isinstance(words, list) or len(words) not in (4, 8):
            raise ValueError("words must be a list of 4 (V#) or 8 (T#) uint32 integers")
        ints = [int(w, 0) if isinstance(w, str) else int(w) for w in words]
        return decode_vsharp(ints) if len(ints) == 4 else decode_tsharp(ints)
    if name == "ps4_gcn_quirks_queue":
        return build_ps4_verification_queue(profile=str(args.get("profile", "gcn_full")))
    raise ValueError(f"unknown tool {name!r}")


def _solve_helper(raw: str) -> str:
    ks = _killswitch_reason(None)
    if ks:
        raise ValueError(ks)
    text = raw.strip()
    if text.startswith("{"):
        obj = json.loads(text)
        tool = str(obj.pop("tool", "ps4_gcn_pm4_audit"))
        return json.dumps(call(tool, obj), sort_keys=True)
    if text.lower().startswith("quirk"):
        return json.dumps(call("ps4_gcn_quirks_queue", {"profile": "gcn_full"}), sort_keys=True)
    return json.dumps(call("ps4_gcn_pm4_audit", {"pm4": text}), sort_keys=True)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_helper,
        "`GCNCMD: <hex_dwords | quirks | json>` audits PS4 GCN PM4 buffers, V#/T#, and hardware quirks",
        rounds=4,
    )


def _self_test() -> int:
    # Build two compute dispatches WITHOUT ACQUIRE_MEM -> must flag TCL1/K$ hazard
    pm4: list[int] = []
    pm4 += GcnPm4Auditor.encode_pkt3(0x76, [0x20C, 0x004100, 0x00])  # PGM_LO/HI
    pm4 += GcnPm4Auditor.encode_pkt3(0x76, [0x212, 0x002C00C3, 0x00000088])  # RSRC1/2
    pm4 += GcnPm4Auditor.encode_pkt3(0x15, [2, 1, 1, 0x41], compute=True)
    pm4 += GcnPm4Auditor.encode_pkt3(0x15, [2, 1, 1, 0x41], compute=True)  # missing ACQUIRE_MEM!
    dec = call("ps4_gcn_pm4_audit", {"pm4": pm4})
    assert dec["dispatch_count"] == 2
    assert any("TCL1/K$" in h for h in dec["hazards"])

    # Now with ACQUIRE_MEM(TCL1|K$) between dispatches -> zero hazards
    clean: list[int] = []
    clean += GcnPm4Auditor.encode_pkt3(0x15, [1, 1, 1, 0x41], compute=True)
    clean += GcnPm4Auditor.encode_pkt3(0x58, [COHER_TCL1_BIT | COHER_KCACHE_BIT, 0xFFFFFFFF, 0, 0, 0, 0xA])
    clean += GcnPm4Auditor.encode_pkt3(0x15, [1, 1, 1, 0x41], compute=True)
    dec_clean = call("ps4_gcn_pm4_audit", {"pm4": clean})
    assert dec_clean["hazards"] == []

    # V# descriptor check
    v = call("ps4_gcn_descriptor_decode", {"words": [0x00600000, 0x00100001, 256, 0x00027FAC]})
    assert v["kind"] == "V#" and v["stride_bytes"] == 16 and v["aligned_256b"]

    q = call("ps4_gcn_quirks_queue", {"profile": "gcn_full"})
    assert q["ok"] and "eqaa_fmask_decoupled_samples" in q["quirks_to_audit"]
    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--audit", default="", help="Hex PM4 dwords")
    ap.add_argument("--quirks", action="store_true", help="Dump PS4 GCN quirks & verification queue")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.audit:
        print(json.dumps(call("ps4_gcn_pm4_audit", {"pm4": args.audit}), indent=2))
        return 0
    if args.quirks:
        print(json.dumps(call("ps4_gcn_quirks_queue", {"profile": "gcn_full"}), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
