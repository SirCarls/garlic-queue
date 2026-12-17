#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PS2 GS / GIF / VU1 GPU Command & Quirk Auditor.

100% pure Python 3.11+ standard library - drop into `modules/` or `garlic_queue/extended_modules/`,
or run standalone:
    python3 -I ps2_gs_cmd_mod.py --self-test

Deep PlayStation 2 (Emotion Engine / VU1 / GIF / Graphics Synthesizer) coverage:
  - Decodes 128-bit GIFtags (NLOOP, EOP, PRE, PRIM, FLG=PACKED/REGLIST/IMAGE, NREG, REGS[0..15])
    and GS register writes (PRIM, RGBAQ, ST, UV, XYZF2/XYZ2, TEX0, CLAMP, ALPHA, TEST, FRAME,
    ZBUF, PABE, FBA, DIMX, DTHE, COLCLAMP, TEXA, SCANMSK, BITBLTBUF, TRXPOS, TRXREG, TRXDIR, TEXFLUSH).
  - Audits 4 MiB GS eDRAM page/block swizzling (PSMCT32/24/16/16S, PSMT8/4/8H/4HL/4HH, PSMZ*)
    and detects FBP/ZBP/TBP/CBP overlap & sub-channel aliasing (e.g. PSMCT24 + PSMT8H).
  - Flags hard-to-mimic / non-portable PS2 GS & VU1 behaviors:
      * 0x80=1.0 alpha scale (0x81..0xFF overbright) + signed (A-B)*C>>7+D blend + COLCLAMP wrap
      * DATE (Destination Alpha Test) per-pixel in draw order + FBA alpha-MSB forcing
      * Untyped 4 MiB eDRAM format aliasing (PSMT8H reading alpha channel as 8-bit palette index)
      * CSM2 uncached CLUT fetches & missing TEXFLUSH barriers
      * Non-IEEE EE/VU0/VU1 float rules (no NaN/Inf, FTZ, RTZ) & GIF PATH1/2/3 IMT preemption
  - Emits PS2-safe verification plans (strictly NEVER routes PS2 MIPS/VU/GS to PS3/X360 PPC oracles).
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

NAME = "PS2 GS/GIF/VU1 GPU Command & Auditor"
ABOUT = "Decode PS2 GIF/GS packets, 4 MiB eDRAM/DATE/CLUT/VU1-float hazards, and build PS2 audit queues."
REQUEST_WORD = "GSCMD"

_REQUEST_MAX = 400
_MAX_HEX_BYTES = 256 * 1024
_MAX_TAGS = 2048
_GS_EDRAM_BYTES = 4 * 1024 * 1024  # 4 MiB
_GS_PAGE_BYTES = 8192               # 8 KiB per page (512 pages total)
_GS_BLOCK_BYTES = 256               # 32 blocks per page
_TRUTHY_ENV = frozenset({"1", "true", "yes", "on", "stop"})

# GIFtag 4-bit packed register descriptors (A+D = 0xE)
GIF_PACKED_REGS: dict[int, str] = {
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

# GS internal register addresses (used in A+D mode)
GS_REGS: dict[int, str] = {
    0x00: "PRIM",
    0x01: "RGBAQ",
    0x02: "ST",
    0x03: "UV",
    0x04: "XYZF2",
    0x05: "XYZ2",
    0x06: "TEX0_1",
    0x07: "TEX0_2",
    0x08: "CLAMP_1",
    0x09: "CLAMP_2",
    0x0A: "FOG",
    0x0C: "XYZF3",
    0x0D: "XYZ3",
    0x14: "TEX1_1",
    0x15: "TEX1_2",
    0x16: "TEX2_1",
    0x17: "TEX2_2",
    0x18: "XYOFFSET_1",
    0x19: "XYOFFSET_2",
    0x1A: "PRMODECONT",
    0x1B: "PRMODE",
    0x1C: "TEXCLUT",
    0x22: "SCANMSK",
    0x34: "MIPTBP1_1",
    0x35: "MIPTBP1_2",
    0x3B: "TEXA",
    0x3D: "FOGCOL",
    0x3F: "TEXFLUSH",
    0x40: "SCISSOR_1",
    0x41: "SCISSOR_2",
    0x42: "ALPHA_1",
    0x43: "ALPHA_2",
    0x44: "DIMX",
    0x45: "DTHE",
    0x46: "COLCLAMP",
    0x47: "TEST_1",
    0x48: "TEST_2",
    0x49: "PABE",
    0x4A: "FBA_1",
    0x4B: "FBA_2",
    0x4C: "FRAME_1",
    0x4D: "FRAME_2",
    0x4E: "ZBUF_1",
    0x4F: "ZBUF_2",
    0x50: "BITBLTBUF",
    0x51: "TRXPOS",
    0x52: "TRXREG",
    0x53: "TRXDIR",
    0x54: "HWREG",
}

GS_PRIMITIVES: dict[int, str] = {
    0: "POINT",
    1: "LINE",
    2: "LINESTRIP",
    3: "TRIANGLE",
    4: "TRIANGLESTRIP",
    5: "TRIANGLEFAN",
    6: "SPRITE",
}

# Pixel Storage Modes (PSM)
GS_PSM: dict[int, tuple[str, int]] = {
    0x00: ("PSMCT32", 32),
    0x01: ("PSMCT24", 24),
    0x02: ("PSMCT16", 16),
    0x0A: ("PSMCT16S", 16),
    0x13: ("PSMT8", 8),
    0x14: ("PSMT4", 4),
    0x1B: ("PSMT8H", 8),    # Upper 8 bits of 32-bit slot (aliases PSMCT24 alpha!)
    0x24: ("PSMT4HL", 4),   # Bits 24..27 of 32-bit slot
    0x2C: ("PSMT4HH", 4),   # Bits 28..31 of 32-bit slot
    0x30: ("PSMZ32", 32),
    0x31: ("PSMZ24", 24),
    0x32: ("PSMZ16", 16),
    0x3A: ("PSMZ16S", 16),
}

PS2_UNIQUE_QUIRKS: dict[str, dict[str, Any]] = {
    "gs_date_destination_alpha_test": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "TEST_1/2.DATE tests the destination framebuffer alpha MSB (bit 7 in PSMCT32, bit 15 in PSMCT16) per-pixel in draw order; FBA forces alpha MSB on write.",
        "pc_gap": "Standard Vulkan/DX12 cannot read and branch on the live destination render target per-fragment without raster-order views (fragmentShaderPixelInterlock) or full barrier/copy ping-pong.",
        "mitigation": "Use VK_EXT_fragment_shader_interlock / ROV where available, or split overlapping primitives with texture-barrier/copy fallbacks.",
    },
    "gs_4mib_edram_format_aliasing": {
        "difficulty": "cannot_mimic_1to1",
        "hardware_fact": "The 4 MiB GS eDRAM is untyped 8 KiB pages. Games render PSMCT32/PSMCT24 and reinterpret the exact same pages as PSMT8H (alpha channel as 8-bit paletted texture), PSMT4HL/HH, or Z-buffer.",
        "pc_gap": "Modern GPUs forbid raw cross-format/sub-channel aliasing of color, depth, and indexed textures in tiled VRAM.",
        "mitigation": "Track page-level ownership in a 512-page GS memory map; synthesize compute-shader bit-reinterpretation blits on format transitions.",
    },
    "gs_alpha_0x80_overbright_and_colclamp_wrap": {
        "difficulty": "hard",
        "hardware_fact": "GS alpha 0x80 (128) = 1.0, so 0x81..0xFF reaches ~1.992x overbright. Blending computes (A - B) * C >> 7 + D in signed fixed-point, and COLCLAMP=0 wraps 8-bit channels modulo 256 instead of clamping!",
        "pc_gap": "Standard Vulkan/DX12 fixed-function blend clamps inputs to [0,1] and never wraps modulo 256.",
        "mitigation": "Detect COLCLAMP=0, ABE overbright (>0x80), and recursive (Cd-Cs)*As+Cd blends; route to programmable shader blending / dual-source blend.",
    },
    "gs_csm2_uncached_clut_and_texflush": {
        "difficulty": "hard",
        "hardware_fact": "TEX0.CSM=1 (CSM2) fetches CLUT palette entries directly from GS RAM per texel without loading the CLUT cache; missing TEXFLUSH after render-to-texture reads stale GS texture cache.",
        "pc_gap": "Host GPU samplers expect pre-decoded RGBA textures, not live dynamic CLUT indirection.",
        "mitigation": "Keep raw indexed textures + 256x1 CLUT LUT textures in fragment shaders; flag CSM2 and missing TEXFLUSH in command audits.",
    },
    "gs_scanmsk_and_dimx_dither": {
        "difficulty": "hard",
        "hardware_fact": "SCANMSK masks even/odd scanlines for interlaced field rendering; DTHE + DIMX applies a programmable signed 4x4 dithering matrix before 16-bit PSMCT16 truncation.",
        "pc_gap": "Modern GPUs do not expose programmable 4x4 signed integer dither matrices or field-parity scanline masks.",
        "mitigation": "Emulate SCANMSK via gl_FragCoord.y parity discard and DIMX via a 4x4 integer uniform matrix before 5-bit/6-bit quantization.",
    },
    "vu1_ee_non_ieee_float_and_gif_imt": {
        "difficulty": "cannot_mimic_1to1_on_pc_or_ppc",
        "hardware_fact": "EE COP1 and VU0/VU1 have NO IEEE NaN/Inf (exponent 0xFF is max normal +-3.4028235e38), flush denormals to zero, and round-toward-zero only. GIF arbitrates PATH1/PATH2/PATH3 with IMT mid-packet preemption.",
        "pc_gap": "Host x86-64/ARM64 IEEE-754 FPU propagates NaN/Inf and rounds-to-nearest-even, diverging on VU1 matrix/clipping edge cases.",
        "mitigation": "Clamp VU1/EE float intermediates to +-0x7F7FFFFF/0x7FFFFFFF (no NaN) and verify against real PS2 EE/VU1 hardware (never PS3/X360 PPC).",
    },
    "gs_sprite_uv_12_4_fixed_point": {
        "difficulty": "hard",
        "hardware_fact": "PRIM.FST=1 uses 12.4 fixed-point texel UV coordinates; SPRITE primitives take 2 vertices (top-left, bottom-right) with flat shading and exact bottom-right exclusive fill rules.",
        "pc_gap": "Expanding SPRITE to 2 triangles with normalized UVs can drift by 0.5 texel on linear filtering unless exact GS UV bias is applied.",
        "mitigation": "Preserve 12.4 fixed-point UV decoding and apply -0.5 texel center offset when FST=1 with bilinear filtering.",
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


def _parse_qwords(raw_input: Any) -> list[tuple[int, int]]:
    """Parse hex string or list of uint32/uint64 into 128-bit little-endian qwords (lo64, hi64)."""
    if isinstance(raw_input, list):
        if len(raw_input) == 0:
            return []
        # Accept list of [lo64, hi64] pairs or flat list of uint32 (4 per qword)
        if isinstance(raw_input[0], (list, tuple)):
            out = []
            for idx, pair in enumerate(raw_input):
                if len(pair) != 2:
                    raise ValueError(f"qword[{idx}] must be [lo64, hi64]")
                lo = int(pair[0], 0) if isinstance(pair[0], str) else int(pair[0])
                hi = int(pair[1], 0) if isinstance(pair[1], str) else int(pair[1])
                out.append((lo & 0xFFFFFFFFFFFFFFFF, hi & 0xFFFFFFFFFFFFFFFF))
            return out
        if len(raw_input) % 4 != 0:
            raise ValueError("flat uint32 GIF stream length must be a multiple of 4 (128-bit qwords)")
        if len(raw_input) * 4 > _MAX_HEX_BYTES:
            raise ValueError(f"GIF stream exceeds {_MAX_HEX_BYTES} byte cap")
        out = []
        for i in range(0, len(raw_input), 4):
            w = [int(x, 0) if isinstance(x, str) else int(x) for x in raw_input[i : i + 4]]
            lo = (w[0] & 0xFFFFFFFF) | ((w[1] & 0xFFFFFFFF) << 32)
            hi = (w[2] & 0xFFFFFFFF) | ((w[3] & 0xFFFFFFFF) << 32)
            out.append((lo, hi))
        return out
    if isinstance(raw_input, str):
        clean = re.sub(r"[^0-9a-fA-F]", "", raw_input)
        if not clean:
            return []
        if len(clean) % 32 != 0:
            raise ValueError("hex GIF stream must be a multiple of 32 hex chars (128-bit qwords)")
        raw = bytes.fromhex(clean)
        if len(raw) > _MAX_HEX_BYTES:
            raise ValueError(f"GIF stream exceeds {_MAX_HEX_BYTES} byte cap")
        return [struct.unpack_from("<QQ", raw, i) for i in range(0, len(raw), 16)]
    raise ValueError("gif must be a hex string, list of [lo64, hi64], or flat list of uint32 dwords")


def encode_giftag(
    nloop: int,
    *,
    eop: bool = True,
    pre: bool = False,
    prim: int = 0,
    flg: int = 0,
    regs: list[int] | None = None,
) -> tuple[int, int]:
    """Encode a 128-bit PS2 GIFtag as (lo64, hi64)."""
    reg_list = regs if regs is not None else [0xE]  # default A+D
    nreg = len(reg_list) & 0xF
    lo = (
        (nloop & 0x7FFF)
        | ((1 if eop else 0) << 15)
        | ((1 if pre else 0) << 46)
        | ((prim & 0x7FF) << 47)
        | ((flg & 0x3) << 58)
        | (nreg << 60)
    )
    hi = 0
    for i, r in enumerate(reg_list[:16]):
        hi |= (r & 0xF) << (i * 4)
    return lo, hi


def audit_gs_edram_layout(
    *,
    fbp: int = 0,
    fbw: int = 10,
    fb_psm: int = 0x00,
    zbp: int | None = None,
    z_psm: int = 0x30,
    tbp: int | None = None,
    t_psm: int = 0x00,
    cbp: int | None = None,
    height_px: int = 448,
) -> dict[str, Any]:
    """Audit 4 MiB GS eDRAM page ranges for FBP/ZBP/TBP/CBP collisions and format aliasing."""
    hazards: list[str] = []
    # FBP/ZBP are in units of 2048 words (8 KiB = 1 page); TBP/CBP are in units of 64 words (256 B = 1 block)
    fb_name, fb_bpp = GS_PSM.get(fb_psm, (f"PSM_0x{fb_psm:02X}", 32))
    width_px = max(64, int(fbw) * 64)
    fb_pages = max(1, (width_px * max(32, int(height_px)) * max(4, fb_bpp) // 8 + _GS_PAGE_BYTES - 1) // _GS_PAGE_BYTES)
    fb_end = fbp + fb_pages

    if fb_end > 512:
        hazards.append(f"FRAME buffer pages [{fbp}..{fb_end}) exceed 512-page (4 MiB) GS eDRAM limit")

    regions: dict[str, Any] = {
        "frame": {"page_start": fbp, "page_end": fb_end, "psm": fb_name, "width_px": width_px, "height_px": height_px}
    }

    if zbp is not None:
        z_name, z_bpp = GS_PSM.get(z_psm, (f"PSM_0x{z_psm:02X}", 32))
        z_pages = max(1, (width_px * max(32, int(height_px)) * max(16, z_bpp) // 8 + _GS_PAGE_BYTES - 1) // _GS_PAGE_BYTES)
        z_end = zbp + z_pages
        regions["zbuf"] = {"page_start": zbp, "page_end": z_end, "psm": z_name}
        if z_end > 512:
            hazards.append(f"ZBUF pages [{zbp}..{z_end}) exceed 512-page (4 MiB) GS eDRAM limit")
        if max(fbp, zbp) < min(fb_end, z_end):
            hazards.append(f"GS eDRAM overlap: FRAME [{fbp}..{fb_end}) overlaps ZBUF [{zbp}..{z_end})")

    if tbp is not None:
        t_page = tbp // 32
        t_name, _ = GS_PSM.get(t_psm, (f"PSM_0x{t_psm:02X}", 32))
        regions["tex0"] = {"block_start": tbp, "page_start": t_page, "psm": t_name}
        if t_page >= 512:
            hazards.append(f"TEX0 TBP={tbp} (page {t_page}) exceeds 4 MiB GS eDRAM")
        if fbp <= t_page < fb_end:
            if t_psm in (0x1B, 0x24, 0x2C):
                hazards.append(
                    f"GS sub-channel format aliasing: TEX0 ({t_name}) reads upper bits of active FRAME ({fb_name}) at page {t_page}"
                )
            else:
                hazards.append(f"Render-to-texture feedback: TEX0 page {t_page} lies inside active FRAME [{fbp}..{fb_end})")

    if cbp is not None:
        c_page = cbp // 32
        regions["clut"] = {"block_start": cbp, "page_start": c_page}
        if c_page >= 512:
            hazards.append(f"CLUT CBP={cbp} (page {c_page}) exceeds 4 MiB GS eDRAM")

    return {"ok": True, "target": "ps2", "edram_pages_total": 512, "regions": regions, "hazards": hazards}


@dataclass
class DecodedGifPacket:
    offset_bytes: int
    mode: str
    nloop: int
    eop: bool
    nreg: int
    prim_override: str | None
    writes: list[dict[str, Any]] = field(default_factory=list)


class Ps2GifGsAuditor:
    """Stateful PS2 GIF/GS packet decoder & hardware-quirk auditor."""

    def __init__(self) -> None:
        self.gs_regs: dict[int, int] = {}
        self.hazards: list[str] = []
        self.draws: list[dict[str, Any]] = []
        self._tex_dirty = False

    def _audit_gs_reg(self, addr: int, val: int) -> dict[str, Any]:
        self.gs_regs[addr] = val
        name = GS_REGS.get(addr, f"GS_0x{addr:02X}")
        extra: dict[str, Any] = {}

        if addr == 0x00:  # PRIM
            prim = GS_PRIMITIVES.get(val & 0x7, f"PRIM_{val & 0x7}")
            fst = bool((val >> 4) & 1)
            abe = bool((val >> 6) & 1)
            extra.update({"primitive": prim, "fst_uv_12_4": fst, "alpha_blend": abe})
            self.draws.append({"primitive": prim, "fst": fst, "abe": abe})
        elif addr in (0x06, 0x07):  # TEX0_1 / TEX0_2
            tbp = val & 0x3FFF
            psm = (val >> 20) & 0x3F
            csm = (val >> 55) & 1
            psm_name, _ = GS_PSM.get(psm, (f"PSM_0x{psm:02X}", 32))
            extra.update({"tbp_block": tbp, "psm": psm_name, "clut_mode": "CSM2" if csm else "CSM1"})
            if csm == 1:
                self.hazards.append(f"{name} uses CSM2 uncached CLUT mode (live GS RAM palette fetches)")
            if psm in (0x1B, 0x24, 0x2C):
                self.hazards.append(f"{name} uses sub-channel format {psm_name} (aliases upper bits of 32-bit GS page)")
            if self._tex_dirty:
                self.hazards.append(f"{name} bound after FRAME/TRXDIR write without TEXFLUSH")
        elif addr == 0x3F:  # TEXFLUSH
            self._tex_dirty = False
        elif addr in (0x4C, 0x4D):  # FRAME_1 / FRAME_2
            fbp = val & 0x1FF
            fbw = (val >> 16) & 0x3F
            psm = (val >> 24) & 0x3F
            psm_name, _ = GS_PSM.get(psm, (f"PSM_0x{psm:02X}", 32))
            extra.update({"fbp_page": fbp, "fbw_64px": fbw, "psm": psm_name})
            self._tex_dirty = True
        elif addr == 0x53:  # TRXDIR
            if (val & 0x3) in (0, 2):  # Host->Local or Local->Local
                self._tex_dirty = True
        elif addr in (0x42, 0x43):  # ALPHA_1 / ALPHA_2
            a, b, c, d = val & 3, (val >> 2) & 3, (val >> 4) & 3, (val >> 6) & 3
            fix = (val >> 32) & 0xFF
            extra.update({"A": a, "B": b, "C": c, "D": d, "FIX": f"0x{fix:02X}"})
            if c == 2 and fix > 0x80:
                self.hazards.append(f"{name} FIX=0x{fix:02X} (>0x80 overbright alpha >1.0x)")
        elif addr == 0x46:  # COLCLAMP
            if (val & 1) == 0:
                self.hazards.append("COLCLAMP=0 (WRAP mode): 8-bit channels wrap modulo 256 instead of clamping")
        elif addr in (0x47, 0x48):  # TEST_1 / TEST_2
            date = bool((val >> 14) & 1)
            datm = (val >> 15) & 1
            ate = bool(val & 1)
            extra.update({"ATE": ate, "DATE": date, "DATM": datm})
            if date:
                self.hazards.append(f"{name} enables DATE (Destination Alpha Test, DATM={datm}): requires ROV/interlock or barrier split on PC")
        elif addr == 0x22 and (val & 0x3) != 0:  # SCANMSK
            self.hazards.append(f"SCANMSK={val & 3}: interlaced even/odd scanline masking active")
        elif addr == 0x45 and (val & 1):  # DTHE
            extra["dither_enabled"] = True
        return {"reg": f"0x{addr:02X}", "name": name, "val": f"0x{val:016X}", **extra}

    def decode(self, qwords: list[tuple[int, int]]) -> dict[str, Any]:
        packets: list[DecodedGifPacket] = []
        idx = 0
        n = len(qwords)
        while idx < n:
            if len(packets) >= _MAX_TAGS:
                self.hazards.append(f"Stopped decoding at {_MAX_TAGS} GIFtag cap")
                break
            lo, hi = qwords[idx]
            off = idx * 16
            nloop = lo & 0x7FFF
            eop = bool((lo >> 15) & 1)
            pre = bool((lo >> 46) & 1)
            prim_bits = (lo >> 47) & 0x7FF
            flg = (lo >> 58) & 0x3
            nreg = (lo >> 60) & 0xF
            if nreg == 0:
                nreg = 16
            mode_names = {0: "PACKED", 1: "REGLIST", 2: "IMAGE", 3: "DISABLE_IMAGE"}
            mode = mode_names[flg]
            regs = [(hi >> (i * 4)) & 0xF for i in range(nreg)]
            idx += 1

            prim_name = None
            if pre and flg == 0:
                prim_name = GS_PRIMITIVES.get(prim_bits & 0x7, f"PRIM_{prim_bits & 0x7}")
                self._audit_gs_reg(0x00, prim_bits)

            writes: list[dict[str, Any]] = []
            if flg == 0:  # PACKED: 1 qword per register per loop
                needed = nloop * nreg
                if idx + needed > n:
                    raise ValueError(f"Truncated PACKED GIF packet at byte {off} (needs {needed} qwords, have {n - idx})")
                for _ in range(nloop):
                    for r in regs:
                        dlo, dhi = qwords[idx]
                        idx += 1
                        if r == 0xE:  # A+D
                            addr = dhi & 0xFF
                            writes.append(self._audit_gs_reg(addr, dlo))
                        elif r != 0xF:
                            writes.append(self._audit_gs_reg(r, dlo))
            elif flg == 1:  # REGLIST: 2x 64-bit values per qword
                total_vals = nloop * nreg
                needed = (total_vals + 1) // 2
                if idx + needed > n:
                    raise ValueError(f"Truncated REGLIST GIF packet at byte {off} (needs {needed} qwords)")
                val_idx = 0
                for q in range(needed):
                    dlo, dhi = qwords[idx]
                    idx += 1
                    for half in (dlo, dhi):
                        if val_idx >= total_vals:
                            break
                        r = regs[val_idx % nreg]
                        if r != 0xF:
                            writes.append(self._audit_gs_reg(r, half))
                        val_idx += 1
            else:  # IMAGE
                if idx + nloop > n:
                    raise ValueError(f"Truncated IMAGE GIF packet at byte {off} (needs {nloop} qwords)")
                idx += nloop
                writes.append({"image_qwords": nloop, "image_bytes": nloop * 16})

            packets.append(DecodedGifPacket(off, mode, nloop, eop, nreg, prim_name, writes))

        return {
            "target": "ps2",
            "gpu": "Graphics Synthesizer (GS + GIF + VU1)",
            "qwords_decoded": n,
            "packet_count": len(packets),
            "draw_count": len(self.draws),
            "hazards": self.hazards,
            "packets": [asdict(p) for p in packets],
        }


def build_ps2_verification_queue(profile: str = "gs_full") -> dict[str, Any]:
    """Build PS2 EE/VU1/GS verification checklist & quirks matrix (never routes to PS3/X360 PPC)."""
    keys = list(PS2_UNIQUE_QUIRKS.keys()) if profile == "gs_full" else [
        "gs_date_destination_alpha_test",
        "gs_4mib_edram_format_aliasing",
        "vu1_ee_non_ieee_float_and_gif_imt",
    ]
    return {
        "ok": True,
        "target": "ps2",
        "arch": "MIPS R5900 (EE) + VU0/VU1 (non-IEEE f32) + GS (4 MiB eDRAM)",
        "profile": profile,
        "hardware_boundary": "PS2 uses real PS2 ELF hardware tests (mass0:/GARLIC_PS2/) or ps2link; NEVER substitute --on ps3 or --on x360.",
        "quirks_to_audit": {k: PS2_UNIQUE_QUIRKS[k] for k in keys},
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
        "name": "ps2_gif_gs_audit",
        "description": "Decode PS2 128-bit GIFtags & GS register writes and audit DATE, COLCLAMP, CSM2, and TEXFLUSH hazards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "gif": {"description": "Hex string, list of [lo64, hi64], or flat uint32 list"},
            },
            "required": ["gif"],
        },
    },
    {
        "name": "ps2_gs_memory_audit",
        "description": "Audit 4 MiB PS2 GS eDRAM page/block overlaps and PSMT8H/PSMT4HL sub-channel aliasing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fbp": {"type": "integer", "default": 0},
                "fbw": {"type": "integer", "default": 10},
                "fb_psm": {"type": "integer", "default": 0},
                "zbp": {"type": "integer"},
                "z_psm": {"type": "integer", "default": 48},
                "tbp": {"type": "integer"},
                "t_psm": {"type": "integer", "default": 0},
                "cbp": {"type": "integer"},
                "height_px": {"type": "integer", "default": 448},
            },
        },
    },
    {
        "name": "ps2_gs_quirks_queue",
        "description": "List PS2 GS/VU1/EE non-portable hardware quirks and verification boundary rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "enum": ["gs_full", "hardest_only"], "default": "gs_full"},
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
    if name == "ps2_gif_gs_audit":
        if "gif" not in args:
            raise ValueError("missing required argument 'gif'")
        return Ps2GifGsAuditor().decode(_parse_qwords(args["gif"]))
    if name == "ps2_gs_memory_audit":
        return audit_gs_edram_layout(
            fbp=int(args.get("fbp", 0)),
            fbw=int(args.get("fbw", 10)),
            fb_psm=int(args.get("fb_psm", 0)),
            zbp=int(args["zbp"]) if args.get("zbp") is not None else None,
            z_psm=int(args.get("z_psm", 0x30)),
            tbp=int(args["tbp"]) if args.get("tbp") is not None else None,
            t_psm=int(args.get("t_psm", 0)),
            cbp=int(args["cbp"]) if args.get("cbp") is not None else None,
            height_px=int(args.get("height_px", 448)),
        )
    if name == "ps2_gs_quirks_queue":
        return build_ps2_verification_queue(profile=str(args.get("profile", "gs_full")))
    raise ValueError(f"unknown tool {name!r}")


def _solve_helper(raw: str) -> str:
    ks = _killswitch_reason(None)
    if ks:
        raise ValueError(ks)
    text = raw.strip()
    if text.startswith("{"):
        obj = json.loads(text)
        tool = str(obj.pop("tool", "ps2_gif_gs_audit"))
        return json.dumps(call(tool, obj), sort_keys=True)
    if text.lower().startswith("quirk"):
        return json.dumps(call("ps2_gs_quirks_queue", {"profile": "gs_full"}), sort_keys=True)
    return json.dumps(call("ps2_gif_gs_audit", {"gif": text}), sort_keys=True)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(
        REQUEST_WORD,
        _solve_helper,
        "`GSCMD: <hex_qwords | quirks | json>` audits PS2 GIF/GS packets, 4 MiB eDRAM, and VU1/GS quirks",
        rounds=4,
    )


def _self_test() -> int:
    # Build PACKED A+D GIF packet: FRAME_1 + TEXFLUSH + TEX0_1 (CSM1 clean) + PRIM(TRIANGLE)
    qwords = [
        encode_giftag(4, eop=True, flg=0, regs=[0xE]),
        ((0 << 24) | (10 << 16) | 0, 0x4C),  # FRAME_1
        (0, 0x3F),                            # TEXFLUSH
        (0x0000000000001000, 0x06),           # TEX0_1
        (0x0000000000000003, 0x00),           # PRIM TRIANGLE
    ]
    dec = call("ps2_gif_gs_audit", {"gif": qwords})
    assert dec["packet_count"] == 1 and dec["draw_count"] == 1 and dec["hazards"] == []

    # eDRAM PSMT8H aliasing check
    mem = call("ps2_gs_memory_audit", {"fbp": 0, "fbw": 10, "fb_psm": 0x01, "tbp": 32, "t_psm": 0x1B})
    assert any("sub-channel format aliasing" in h for h in mem["hazards"])

    q = call("ps2_gs_quirks_queue", {"profile": "gs_full"})
    assert q["ok"] and "gs_date_destination_alpha_test" in q["quirks_to_audit"]
    print("SELFTEST_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=ABOUT)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--audit", default="", help="Hex 128-bit GIF qwords")
    ap.add_argument("--quirks", action="store_true", help="Dump PS2 GS/VU1 quirks")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.audit:
        print(json.dumps(call("ps2_gif_gs_audit", {"gif": args.audit}), indent=2))
        return 0
    if args.quirks:
        print(json.dumps(call("ps2_gs_quirks_queue", {"profile": "gs_full"}), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
