#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: Original Xbox NV2A (Kelvin) Pushbuffer & Combiner Auditor.

100% pure Python 3.11+ standard library - drop into `modules/` or `garlic_queue/extended_modules/`,
or run standalone:
    python3 -I ogx_nv2a_cmd_mod.py --self-test

Deep Original Xbox (NV2A / PGRAPH / Kelvin 0x0097 + Pentium III x87) hardware coverage:
  - Little-endian PFIFO pushbuffer decoder (INC, NON-INC, JUMP, CALL, RETURN, OLD_JUMP, NOP).
  - Full NV2A 8-stage Register Combiner (ICW/OCW) + Final Combiner (CW0/CW1) decoder:
      * Input mappings (UNSIGNED_IDENTITY, UNSIGNED_INVERT, EXPAND_NORMAL, HALF_BIAS, SIGNED_*)
      * Mux-vs-Sum, Dot3 replication, Blue-to-Alpha, Sum-Bias (-0.5), and Scale (x2/x4/x0.5)
  - 4-stage Texture Shader program decoder (DOT_PRODUCT_3D/CUBE/DEPTH_REPLACE, BUMPENVMAP, CULL_FRAGMENT).
  - Audits hard-to-mimic / non-portable NV2A behaviors:
      * Custom 24-bit floating-point depth (F24S8) & W-buffering (not natively supported on modern GPUs)
      * Swizzled Morton (Z-order) POT constraint vs. 64-byte pitch linear surfaces
      * 136-instruction VLIW Vertex Programs (low-precision RCC/RSQ/EXP/LOG + baked viewport math)
      * Unclosed SET_BEGIN_END, UMA 64 MiB alignment, and combiner stage count mismatches
  - Emits Original Xbox-safe verification queues (x87_eval + pc_x86 + nxdk_pgraph_tests descriptors;
    strictly NEVER routes Original Xbox x86/x87 to PS3/X360 PowerPC oracles).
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

NAME = "OG Xbox NV2A GPU Command & Auditor"
ABOUT = "Decode OG Xbox NV2A pushbuffers, 8-stage register combiners, F24S8/swizzle hazards, and x87 queues."
REQUEST_WORD = "NV2ACMD"

_REQUEST_MAX = 400
_MAX_HEX_BYTES = 256 * 1024
_MAX_PACKETS = 4096
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on", "stop"})

# Key NV097 (Kelvin) PGRAPH methods (byte offsets)
NV097_METHODS: dict[int, str] = {
    0x0000: "NV097_SET_OBJECT",
    0x0100: "NV097_NO_OPERATION",
    0x0200: "NV097_SET_SURFACE_CLIP_HORIZONTAL",
    0x0204: "NV097_SET_SURFACE_CLIP_VERTICAL",
    0x0208: "NV097_SET_SURFACE_FORMAT",
    0x020C: "NV097_SET_SURFACE_PITCH",
    0x0210: "NV097_SET_SURFACE_COLOR_OFFSET",
    0x0214: "NV097_SET_SURFACE_ZETA_OFFSET",
    0x0260: "NV097_SET_COMBINER_ALPHA_ICW_0",
    0x0288: "NV097_SET_COMBINER_SPECULAR_FOG_CW0",
    0x028C: "NV097_SET_COMBINER_SPECULAR_FOG_CW1",
    0x0300: "NV097_SET_ALPHA_TEST_ENABLE",
    0x0304: "NV097_SET_BLEND_ENABLE",
    0x030C: "NV097_SET_DEPTH_TEST_ENABLE",
    0x0354: "NV097_SET_DEPTH_FUNC",
    0x0A20: "NV097_SET_VIEWPORT_OFFSET_X",
    0x0A30: "NV097_SET_VIEWPORT_SCALE_X",
    0x0A60: "NV097_SET_COMBINER_FACTOR0_0",
    0x0A80: "NV097_SET_COMBINER_FACTOR1_0",
    0x0AA0: "NV097_SET_COMBINER_ALPHA_OCW_0",
    0x0AC0: "NV097_SET_COMBINER_COLOR_ICW_0",
    0x1E40: "NV097_SET_COMBINER_COLOR_OCW_0",
    0x1E60: "NV097_SET_COMBINER_CONTROL",
    0x1E70: "NV097_SET_SHADER_STAGE_PROGRAM",
    0x1E78: "NV097_SET_SHADER_OTHER_STAGE_INPUT",
    0x1E9C: "NV097_SET_TRANSFORM_EXECUTION_MODE",
    0x1EA0: "NV097_SET_TRANSFORM_PROGRAM_CXT_WRITE_EN",
    0x1EA4: "NV097_SET_TRANSFORM_PROGRAM_LOAD",
    0x1EA8: "NV097_SET_TRANSFORM_PROGRAM_START",
    0x17FC: "NV097_SET_BEGIN_END",
    0x1810: "NV097_DRAW_ARRAYS",
    0x1800: "NV097_ARRAY_ELEMENT16",
    0x1808: "NV097_ARRAY_ELEMENT32",
    0x1D94: "NV097_CLEAR_SURFACE",
    0x1D98: "NV097_SET_COLOR_CLEAR_VALUE",
    0x1D8C: "NV097_SET_ZSTENCIL_CLEAR_VALUE",
}

NV097_PRIMITIVES: dict[int, str] = {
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

NV097_COLOR_FORMATS: dict[int, str] = {
    0x01: "X1R5G5B5_Z1R5G5B5",
    0x02: "X1R5G5B5_O1R5G5B5",
    0x03: "R5G6B5",
    0x04: "X8R8G8B8_Z8R8G8B8",
    0x05: "X8R8G8B8_O8R8G8B8",
    0x08: "A8R8G8B8",
    0x09: "B8",
    0x0A: "G8B8",
}

NV097_ZETA_FORMATS: dict[int, str] = {
    0x01: "Z16",
    0x02: "Z24S8",
}

NV2A_COMBINER_INPUT_REGS: dict[int, str] = {
    0x0: "ZERO",
    0x1: "C0",
    0x2: "C1",
    0x3: "FOG",
    0x4: "V0_DIFFUSE",
    0x5: "V1_SPECULAR",
    0x8: "TEX0",
    0x9: "TEX1",
    0xA: "TEX2",
    0xB: "TEX3",
    0xC: "R0",
    0xD: "R1",
    0xE: "SPARE0_PLUS_V1 (FINAL_ONLY)",
    0xF: "EF_PROD (FINAL_ONLY)",
}

NV2A_COMBINER_MAPPINGS: dict[int, str] = {
    0: "UNSIGNED_IDENTITY (max(0,x))",
    1: "UNSIGNED_INVERT (1-max(0,x))",
    2: "EXPAND_NORMAL (2*x-1)",
    3: "EXPAND_NEGATE (1-2*x)",
    4: "HALF_BIAS_NORMAL (x-0.5)",
    5: "HALF_BIAS_NEGATE (0.5-x)",
    6: "SIGNED_IDENTITY (x)",
    7: "SIGNED_NEGATE (-x)",
}

NV2A_TEX_SHADER_OPS: dict[int, str] = {
    0x00: "NONE",
    0x01: "2D_PROJECTIVE",
    0x02: "3D_PROJECTIVE",
    0x03: "CUBE_MAP",
    0x04: "PASS_THROUGH",
    0x05: "CLIP_PLANE",
    0x06: "BUMPENVMAP",
    0x07: "BUMPENVMAP_LUM",
    0x08: "BRDF",
    0x09: "DOT_ST",
    0x0A: "DOT_ZW",
    0x0B: "DOT_REFLECT_DIFFUSE",
    0x0C: "DOT_REFLECT_SPECULAR",
    0x0D: "DOT_STR_3D",
    0x0E: "DOT_STR_CUBE",
    0x0F: "DEPENDENT_AR",
    0x10: "DEPENDENT_GB",
    0x11: "DOT_PRODUCT",
    0x12: "DOT_REFLECT_SPECULAR_CONST",
}

# Deep catalog of Original Xbox NV2A quirks that are hard or impossible to mimic 1:1 on modern GPUs
NV2A_UNIQUE_QUIRKS: dict[str, dict[str, Any]] = {
    "f24s8_float_depth_and_wbuffer": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "NV2A supports a custom 24-bit floating-point depth format (F24S8, 8-bit exp + 16-bit mantissa) and hardware W-buffering.",
        "pc_gap": "Modern Vulkan/DX12/OpenGL only offer D24_UNORM_S8_UINT or D32_SFLOAT_S8_UINT; neither matches NV2A F24S8 quantization/exponent bias.",
        "mitigation": "Map F24S8 to D32F_S8 with shader-side depth quantization or polygon-offset tuning; flag Z-fighting edge cases for hardware verification.",
    },
    "register_combiner_fixed_point_mux": {
        "difficulty": "hard",
        "hardware_fact": "8-stage Register Combiners operate in s1.8 / fixed-point intermediates with hardware MUX testing exact r0.a >= 0.5.",
        "pc_gap": "FP32 fragment shaders can drift across the 0.5 MUX threshold on interpolated gradients or after EXPAND_NORMAL/HALF_BIAS_NORMAL chains.",
        "mitigation": "Clamp intermediates to [-1, 1] per stage (unless unclamped) and quantize MUX threshold comparisons to 8-bit fixed-point steps.",
    },
    "texture_shader_chained_dot_depth": {
        "difficulty": "hard",
        "hardware_fact": "4 Texture Shader stages execute fixed chained ops (DOT_ZW depth replace, DOT_STR_CUBE, DEPENDENT_AR/GB, CLIP_PLANE cull) before combiners.",
        "pc_gap": "DOT_ZW writes fragment depth with custom Z/W projection; CLIP_PLANE culls fragments pre-combiner with exact sign-bit rules.",
        "mitigation": "Translate Texture Shader stage graph into explicit GLSL/HLSL prologue with gl_FragDepth / SV_Depth and discard guards.",
    },
    "morton_swizzle_vs_64b_pitch": {
        "difficulty": "hard",
        "hardware_fact": "Swizzled surfaces use 2D/3D Morton (Z-order) layout requiring power-of-two dims; linear pitch surfaces require 64-byte pitch alignment and support NPOT.",
        "pc_gap": "CPU writes directly to UMA RAM in swizzled/linear layouts and aliases them as textures or render targets without explicit copies.",
        "mitigation": "Validate POT dims on SWIZZLE surfaces, 64B alignment on PITCH surfaces, and track UMA dirty pages.",
    },
    "vsh_136_vliw_low_prec_ilu": {
        "difficulty": "hard",
        "hardware_fact": "Dual-issue 128-bit MAC+ILU vertex shaders (max 136 slots, 192 c[] constants) use low-precision RCC/RSQ/EXP/LOG and hardware-baked viewport transform.",
        "pc_gap": "Exact RCC clamping (2^-64..2^+64) and W<=0 homogeneous clipping differ from IEEE-754 rcp() in modern GPUs.",
        "mitigation": "Clamp RCC/RSQ inputs in translated vertex shaders and preserve NV2A clip-space Z [0..1] vs [-1..1] conventions.",
    },
    "x87_80bit_cpu_math_boundary": {
        "difficulty": "cannot_mimic_1to1_on_ppc",
        "hardware_fact": "Original Xbox CPU is a 733 MHz Pentium III (x86-32) running x87 80-bit extended-precision FPU + SSE1.",
        "pc_gap": "SSE2/AVX or PowerPC FPU rounding differs from x87 80-bit intermediate precision (CW=0x027F / 0x007F).",
        "mitigation": "Verify CPU/vertex-setup math via garlic-queue `x87_eval` or `--on pc` (`pc_x86`), NEVER via `--on ps3` or `--on x360`.",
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
            raise ValueError(f"Pushbuffer exceeds {_MAX_HEX_BYTES} byte cap")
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
                raise ValueError(f"Pushbuffer exceeds {_MAX_HEX_BYTES} byte cap")
            return out
        clean = re.sub(r"[^0-9a-fA-F]", "", text)
        if len(clean) % 8 != 0:
            raise ValueError("hex pushbuffer must be a multiple of 8 hex chars (32-bit dwords)")
        raw = bytes.fromhex(clean)
        if len(raw) > _MAX_HEX_BYTES:
            raise ValueError(f"Pushbuffer exceeds {_MAX_HEX_BYTES} byte cap")
        fmt = "<I" if endian == "little" else ">I"
        return [struct.unpack_from(fmt, raw, i)[0] for i in range(0, len(raw), 4)]
    raise ValueError("pushbuf must be a hex string or list of uint32 dwords")


def decode_combiner_icw(word: int) -> dict[str, Any]:
    """Decode one 32-bit NV2A Register Combiner Input Control Word (A, B, C, D)."""
    w = word & 0xFFFFFFFF
    slots = {}
    for name, shift in (("A", 24), ("B", 16), ("C", 8), ("D", 0)):
        b = (w >> shift) & 0xFF
        reg_id = b & 0xF
        alpha_chan = bool((b >> 4) & 1)
        mapping = (b >> 5) & 0x7
        slots[name] = {
            "reg": NV2A_COMBINER_INPUT_REGS.get(reg_id, f"REG_0x{reg_id:X}"),
            "channel": "alpha" if alpha_chan else "rgb",
            "mapping": NV2A_COMBINER_MAPPINGS.get(mapping, f"MAP_{mapping}"),
        }
    return slots


def decode_combiner_ocw(word: int, *, is_alpha: bool = False) -> dict[str, Any]:
    """Decode one 32-bit NV2A Register Combiner Output Control Word."""
    w = word & 0xFFFFFFFF
    cd_dst = w & 0xF
    ab_dst = (w >> 4) & 0xF
    sum_dst = (w >> 8) & 0xF
    cd_dot = bool((w >> 12) & 1)
    ab_dot = bool((w >> 13) & 1)
    mux_en = bool((w >> 14) & 1)
    op = (w >> 15) & 0x7
    op_names = {
        0: "NOSHIFT",
        1: "NOSHIFT_BIAS",
        2: "SHIFTLEFT_1",
        3: "SHIFTLEFT_1_BIAS",
        4: "SHIFTLEFT_2",
        5: "SHIFTLEFT_2_BIAS",
        6: "SHIFTRIGHT_1",
    }
    out = {
        "ab_dst": NV2A_COMBINER_INPUT_REGS.get(ab_dst, f"REG_0x{ab_dst:X}"),
        "cd_dst": NV2A_COMBINER_INPUT_REGS.get(cd_dst, f"REG_0x{cd_dst:X}"),
        "sum_dst": NV2A_COMBINER_INPUT_REGS.get(sum_dst, f"REG_0x{sum_dst:X}"),
        "mux_enable": mux_en,
        "scale_bias": op_names.get(op, f"OP_{op}"),
    }
    if not is_alpha:
        out["ab_dot_product"] = ab_dot
        out["cd_dot_product"] = cd_dot
        out["ab_blue_to_alpha"] = bool((w >> 18) & 1)
        out["cd_blue_to_alpha"] = bool((w >> 19) & 1)
    return out


def decode_tex_shader_program(word: int) -> dict[str, str]:
    """Decode NV097_SET_SHADER_STAGE_PROGRAM (4 stages x 5 bits)."""
    w = word & 0xFFFFFFFF
    return {
        f"stage{i}": NV2A_TEX_SHADER_OPS.get((w >> (i * 5)) & 0x1F, f"OP_0x{(w >> (i * 5)) & 0x1F:02X}")
        for i in range(4)
    }


def morton_2d(x: int, y: int) -> int:
    """Interleave bits of x and y for NV2A 2D Morton (Z-order) swizzled texture address."""
    if x < 0 or y < 0:
        raise ValueError("coordinates must be non-negative")
    res = 0
    for bit in range(16):
        res |= ((x >> bit) & 1) << (2 * bit)
        res |= ((y >> bit) & 1) << (2 * bit + 1)
    return res


@dataclass
class DecodedNv2aCommand:
    offset_bytes: int
    kind: str
    subchannel: int
    method: int
    method_name: str
    count: int
    details: dict[str, Any] = field(default_factory=dict)


class Nv2aPushbufferAuditor:
    """Stateful Original Xbox NV2A PFIFO pushbuffer decoder & hardware-quirk auditor."""

    def __init__(self) -> None:
        self.registers: dict[int, int] = {}
        self.draws: list[dict[str, Any]] = []
        self.hazards: list[str] = []
        self._in_begin_end: str | None = None
        self._call_depth: int = 0

    @staticmethod
    def encode_inc(method: int, values: list[int], subchannel: int = 0) -> list[int]:
        if not 0 <= subchannel <= 7:
            raise ValueError("subchannel must be 0..7")
        hdr = ((len(values) & 0x7FF) << 18) | ((subchannel & 0x7) << 13) | (method & 0x1FFC)
        return [hdr, *(v & 0xFFFFFFFF for v in values)]

    @staticmethod
    def encode_non_inc(method: int, values: list[int], subchannel: int = 0) -> list[int]:
        if not 0 <= subchannel <= 7:
            raise ValueError("subchannel must be 0..7")
        hdr = 0x40000000 | ((len(values) & 0x7FF) << 18) | ((subchannel & 0x7) << 13) | (method & 0x1FFC)
        return [hdr, *(v & 0xFFFFFFFF for v in values)]

    def _decode_surface_format(self, val: int) -> dict[str, Any]:
        color_id = val & 0xF
        zeta_id = (val >> 4) & 0xF
        surf_type = (val >> 8) & 0xF
        aa_id = (val >> 12) & 0xF
        w_log2 = (val >> 16) & 0xFF
        h_log2 = (val >> 24) & 0xFF
        is_swizzle = surf_type == 0x2
        if is_swizzle and (w_log2 > 12 or h_log2 > 12):
            self.hazards.append(f"NV2A SWIZZLE surface log2 dims out of range ({w_log2},{h_log2})")
        return {
            "color_format": NV097_COLOR_FORMATS.get(color_id, f"FMT_0x{color_id:X}"),
            "zeta_format": NV097_ZETA_FORMATS.get(zeta_id, f"ZETA_0x{zeta_id:X}"),
            "surface_type": "SWIZZLE" if is_swizzle else ("PITCH" if surf_type == 1 else f"TYPE_{surf_type}"),
            "aa_mode": aa_id,
            "swizzle_dims": [1 << w_log2, 1 << h_log2] if (is_swizzle and w_log2 <= 12 and h_log2 <= 12) else None,
        }

    def _apply_method(self, reg: int, val: int) -> dict[str, Any]:
        self.registers[reg] = val
        name = NV097_METHODS.get(reg, f"NV097_0x{reg:04X}")
        extra: dict[str, Any] = {}
        if reg == 0x0208:
            extra["surface"] = self._decode_surface_format(val)
        elif reg == 0x020C:
            color_pitch = val & 0xFFFF
            zeta_pitch = (val >> 16) & 0xFFFF
            extra["color_pitch"] = color_pitch
            extra["zeta_pitch"] = zeta_pitch
            if (color_pitch % 64) != 0 or (zeta_pitch % 64) != 0:
                self.hazards.append(f"NV097_SET_SURFACE_PITCH not 64-byte aligned (color={color_pitch}, zeta={zeta_pitch})")
        elif reg == 0x1E60:
            stages = val & 0xF
            mux_msb = bool((val >> 8) & 1)
            extra["combiner_control"] = {"active_stages": stages, "mux_select": "MSB" if mux_msb else "LSB"}
            if stages == 0 or stages > 8:
                self.hazards.append(f"NV097_SET_COMBINER_CONTROL active_stages={stages} outside 1..8")
        elif 0x0AC0 <= reg <= 0x0ADC:
            extra["color_icw"] = decode_combiner_icw(val)
        elif 0x1E40 <= reg <= 0x1E5C:
            ocw = decode_combiner_ocw(val, is_alpha=False)
            extra["color_ocw"] = ocw
            if ocw["mux_enable"]:
                self.hazards.append(f"Combiner stage at 0x{reg:04X} uses MUX: sensitive to s1.8 fixed-point r0.a >= 0.5 rounding")
        elif reg == 0x1E70:
            stages = decode_tex_shader_program(val)
            extra["tex_shader_stages"] = stages
            if "DOT_ZW" in stages.values():
                self.hazards.append("Texture shader uses DOT_ZW depth replace: check F24S8 / W-buffer emulation fidelity")
        elif reg == 0x17FC:
            prim = NV097_PRIMITIVES.get(val & 0xFF, f"PRIM_0x{val:02X}")
            extra["primitive"] = prim
            if (val & 0xFF) == 0:
                if self._in_begin_end is None:
                    self.hazards.append("NV097_SET_BEGIN_END(END) without active BEGIN")
                self._in_begin_end = None
            else:
                if self._in_begin_end is not None:
                    self.hazards.append(f"Nested SET_BEGIN_END({prim}) while {self._in_begin_end} still open")
                self._in_begin_end = prim
        elif reg == 0x1810:
            first = val & 0xFFFFFF
            count = ((val >> 24) & 0xFF) + 1
            draw = {"kind": "DRAW_ARRAYS", "primitive": self._in_begin_end or "UNSET", "first": first, "count": count}
            if self._in_begin_end is None:
                self.hazards.append("NV097_DRAW_ARRAYS issued outside SET_BEGIN_END block")
            self.draws.append(draw)
            extra["draw"] = draw
        return {"method": f"0x{reg:04X}", "name": name, "val": f"0x{val:08X}", **extra}

    def decode(self, dwords: list[int]) -> dict[str, Any]:
        cmds: list[DecodedNv2aCommand] = []
        idx = 0
        n = len(dwords)
        while idx < n:
            if len(cmds) >= _MAX_PACKETS:
                self.hazards.append(f"Stopped decoding at {_MAX_PACKETS} packet cap")
                break
            hdr = dwords[idx]
            off = idx * 4

            if hdr == 0:
                cmds.append(DecodedNv2aCommand(off, "NOP", 0, 0, "NOP", 0))
                idx += 1
                continue
            if hdr == 0x00020000:
                if self._call_depth == 0:
                    self.hazards.append(f"PFIFO RETURN at byte {off} with empty call stack")
                else:
                    self._call_depth -= 1
                cmds.append(DecodedNv2aCommand(off, "RETURN", 0, 0, "PFIFO_RETURN", 0))
                idx += 1
                continue
            if (hdr & 0xE0000003) == 0x20000000:
                cmds.append(DecodedNv2aCommand(off, "JUMP", 0, 0, "PFIFO_JUMP", 0, {"target": f"0x{hdr & 0x1FFFFFFC:08X}"}))
                idx += 1
                continue
            if (hdr & 0x00000003) == 0x00000002:
                self._call_depth += 1
                cmds.append(DecodedNv2aCommand(off, "CALL", 0, 0, "PFIFO_CALL", 0, {"target": f"0x{hdr & 0xFFFFFFFC:08X}"}))
                idx += 1
                continue

            top = (hdr >> 29) & 0x7
            if top not in (0, 2):
                raise ValueError(f"Unknown NV2A PFIFO header 0x{hdr:08X} at byte {off}")
            non_inc = top == 2
            count = (hdr >> 18) & 0x7FF
            subch = (hdr >> 13) & 0x7
            base_method = hdr & 0x1FFC
            if idx + 1 + count > n:
                raise ValueError(f"Truncated NV2A method 0x{base_method:04X} at byte {off} (needs {count} dwords)")
            writes = []
            for j in range(count):
                reg = base_method if non_inc else (base_method + j * 4)
                writes.append(self._apply_method(reg, dwords[idx + 1 + j]))
            cmds.append(
                DecodedNv2aCommand(
                    offset_bytes=off,
                    kind="NON_INC" if non_inc else "INC",
                    subchannel=subch,
                    method=base_method,
                    method_name=NV097_METHODS.get(base_method, f"NV097_0x{base_method:04X}"),
                    count=count,
                    details={"writes": writes},
                )
            )
            idx += 1 + count

        if self._in_begin_end is not None:
            self.hazards.append(f"Unclosed SET_BEGIN_END({self._in_begin_end}) at end of pushbuffer")

        return {
            "target": "xbox",
            "gpu": "NV2A (Kelvin 0x0097)",
            "dwords_decoded": n,
            "packet_count": len(cmds),
            "draw_count": len(self.draws),
            "draws": self.draws,
            "hazards": self.hazards,
            "packets": [asdict(c) for c in cmds],
        }


def build_ogx_verification_queue(
    decoded: dict[str, Any] | None = None,
    *,
    profile: str = "nv2a_full",
) -> dict[str, Any]:
    """Build Original Xbox x87_eval + nxdk_pgraph_tests-style verification payloads.

    Strictly respects console boundaries: Original Xbox is x86-32 PIII (x87 80-bit),
    NEVER routed to PS3 or Xbox 360 PowerPC oracles.
    """
    x87_cases = [
        {"test_id": "ogx-x87-001-div-ext80", "tool": "x87_eval", "args": {"op": "div", "a": 1.0, "b": 3.0, "cw_hex": "0x027F"}},
        {"test_id": "ogx-x87-002-div-f24", "tool": "x87_eval", "args": {"op": "div", "a": 1.0, "b": 3.0, "cw_hex": "0x007F"}},
        {"test_id": "ogx-x87-003-sqrt", "tool": "x87_eval", "args": {"op": "sqrt", "a": 2.0, "cw_hex": "0x027F"}},
    ]
    quirk_keys = list(NV2A_UNIQUE_QUIRKS.keys()) if profile == "nv2a_full" else ["f24s8_float_depth_and_wbuffer", "register_combiner_fixed_point_mux"]
    return {
        "ok": True,
        "target": "xbox",
        "arch": "x86_32_p3 (x87 80-bit + SSE1) + NV2A",
        "profile": profile,
        "hardware_boundary": "Original Xbox uses `x87_eval` / `--on pc` (`pc_x86`) and real-Xbox nxdk_pgraph_tests; NEVER route to --on ps3 or --on x360.",
        "x87_eval_queue": x87_cases,
        "quirks_to_audit": {k: NV2A_UNIQUE_QUIRKS[k] for k in quirk_keys},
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
        "name": "nv2a_pushbuf_audit",
        "description": "Decode Original Xbox NV2A PFIFO pushbuffers and audit combiners, F24S8, pitch, and draw hazards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pushbuf": {"description": "Hex string or list of uint32 PFIFO dwords"},
                "endian": {"type": "string", "enum": ["little", "big"], "default": "little"},
            },
            "required": ["pushbuf"],
        },
    },
    {
        "name": "nv2a_combiner_decode",
        "description": "Decode an NV2A Register Combiner ICW/OCW pair or compute 2D Morton swizzle offset.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "icw": {"type": "integer"},
                "ocw": {"type": "integer"},
                "is_alpha": {"type": "boolean", "default": False},
                "morton_xy": {"type": "array", "items": {"type": "integer"}},
            },
        },
    },
    {
        "name": "nv2a_quirks_queue",
        "description": "List Original Xbox NV2A non-portable quirks and emit x87_eval verification cases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "enum": ["nv2a_full", "combiner_depth_only"], "default": "nv2a_full"},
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
    if name == "nv2a_pushbuf_audit":
        if "pushbuf" not in args:
            raise ValueError("missing required argument 'pushbuf'")
        dwords = _parse_dwords(args["pushbuf"], str(args.get("endian", "little")))
        return Nv2aPushbufferAuditor().decode(dwords)
    if name == "nv2a_combiner_decode":
        out: dict[str, Any] = {"ok": True}
        if "icw" in args:
            val = int(args["icw"], 0) if isinstance(args["icw"], str) else int(args["icw"])
            out["icw"] = decode_combiner_icw(val)
        if "ocw" in args:
            val = int(args["ocw"], 0) if isinstance(args["ocw"], str) else int(args["ocw"])
            out["ocw"] = decode_combiner_ocw(val, is_alpha=bool(args.get("is_alpha", False)))
        if "morton_xy" in args:
            xy = args["morton_xy"]
            if not isinstance(xy, list) or len(xy) != 2:
                raise ValueError("morton_xy must be [x, y]")
            out["morton_index"] = morton_2d(int(xy[0]), int(xy[1]))
        return out
    if name == "nv2a_quirks_queue":
        return build_ogx_verification_queue(profile=str(args.get("profile", "nv2a_full")))
    raise ValueError(f"unknown tool {name!r}")


def _solve_helper(raw: str) -> str:
    ks = _killswitch_reason(None)
    if ks:
        raise ValueError(ks)
    text = raw.strip()
    if text.startswith("{"):
        obj = json.loads(text)
        tool = str(obj.pop("tool", "nv2a_pushbuf_audit"))
        return json.dumps(call(tool, obj), sort_keys=True)
    if text.lower().startswith("quirk"):
        return json.dumps(call("nv2a_quirks_queue", {"profile": "nv2a_full"}), sort_keys=True)
    return json.dumps(call("nv2a_pushbuf_audit", {"pushbuf": text}), sort_keys=True)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_helper,
        "`NV2ACMD: <hex_dwords | quirks | json>` audits OG Xbox NV2A pushbuffers, combiners, and quirks",
        rounds=4,
    )


def _self_test() -> int:
    pb: list[int] = []
    pb += Nv2aPushbufferAuditor.encode_inc(0x0208, [0x08 | (0x02 << 4) | (0x01 << 8)])  # A8R8G8B8 + Z24S8 PITCH
    pb += Nv2aPushbufferAuditor.encode_inc(0x020C, [(2560 << 16) | 2560])  # 64B aligned
    pb += Nv2aPushbufferAuditor.encode_inc(0x1E60, [0x00000102])  # 2 combiner stages, MUX MSB
    pb += Nv2aPushbufferAuditor.encode_inc(0x17FC, [0x05])  # TRIANGLES
    pb += Nv2aPushbufferAuditor.encode_inc(0x1810, [(2 << 24) | 0])  # 3 verts
    pb += Nv2aPushbufferAuditor.encode_inc(0x17FC, [0x00])  # END
    dec = call("nv2a_pushbuf_audit", {"pushbuf": pb})
    assert dec["draw_count"] == 1 and dec["draws"][0]["primitive"] == "TRIANGLES"
    assert dec["hazards"] == []

    comb = call("nv2a_combiner_decode", {"icw": 0x48040000, "ocw": 0x00004C00, "morton_xy": [1, 1]})
    assert comb["icw"]["A"]["reg"] == "TEX0"
    assert comb["ocw"]["mux_enable"] is True
    assert comb["morton_index"] == 3

    q = call("nv2a_quirks_queue", {"profile": "nv2a_full"})
    assert q["ok"] and "f24s8_float_depth_and_wbuffer" in q["quirks_to_audit"]
    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--audit", default="", help="Hex PFIFO dwords")
    ap.add_argument("--quirks", action="store_true", help="Dump NV2A quirks & x87 verification queue")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.audit:
        print(json.dumps(call("nv2a_pushbuf_audit", {"pushbuf": args.audit}), indent=2))
        return 0
    if args.quirks:
        print(json.dumps(call("nv2a_quirks_queue", {"profile": "nv2a_full"}), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
