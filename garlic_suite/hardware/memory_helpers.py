"""Modular OOP Memory Conversion Helpers for multi-console decompilation & recompilation."""
from __future__ import annotations

import argparse
import json
import struct
from typing import Any


class MemoryConverter:
    """Handles endian swaps, 32->64 pointer rebasing, VMX128 lane reversal, packed vertices, and GPU swizzling."""

    def __init__(self, scratch_size: int = 256) -> None:
        self.scratch = bytearray(scratch_size)

    # --- Endian & Scratch Buffer (matches Xbox 360 / PS3 POST /exec-mem 256-byte contract) ---
    @staticmethod
    def bswap16(v: int) -> int:
        v &= 0xFFFF
        return ((v & 0xFF) << 8) | (v >> 8)

    @staticmethod
    def bswap32(v: int) -> int:
        v &= 0xFFFFFFFF
        return int.from_bytes(v.to_bytes(4, "big"), "little")

    @staticmethod
    def bswap64(v: int) -> int:
        v &= 0xFFFFFFFFFFFFFFFF
        return int.from_bytes(v.to_bytes(8, "big"), "little")

    def write_be32(self, offset: int, value: int) -> None:
        self._check_bounds(offset, 4)
        struct.pack_into(">I", self.scratch, offset, value & 0xFFFFFFFF)

    def read_be32(self, offset: int) -> int:
        self._check_bounds(offset, 4)
        return struct.unpack_from(">I", self.scratch, offset)[0]

    def read_le32(self, offset: int) -> int:
        self._check_bounds(offset, 4)
        return struct.unpack_from("<I", self.scratch, offset)[0]

    def _check_bounds(self, offset: int, size: int) -> None:
        if offset < 0 or offset + size > len(self.scratch):
            raise IndexError(f"Scratch buffer out of bounds: offset={offset}, size={size}, max={len(self.scratch)}")

    # --- 32-bit Guest -> 64-bit Host Rebase (XenonRecomp / ReXGlue / PS2Recomp) ---
    @staticmethod
    def guest32_to_host64(guest_addr: int, host_base: int, *, mask_bits: int = 32) -> dict[str, str]:
        """Rebases a 32-bit console pointer onto a 64-bit host virtual base (never sign-extending!)."""
        mask = (1 << mask_bits) - 1
        u_guest = guest_addr & mask
        # PS2 EE KSEG0/KSEG1 physical mirror mask helper (0x1FFFFFFF for 32 MB main RAM)
        return {
            "guest_u32": f"0x{u_guest:08X}",
            "host_u64": f"0x{(host_base + u_guest) & 0xFFFFFFFFFFFFFFFF:016X}",
            "ps2_phys_32mb": f"0x{u_guest & 0x01FFFFFF:08X}",
        }

    # --- XenonRecomp / ReXGlue 16-byte Reversed VMX128 Lane Conversion ---
    @staticmethod
    def vmx128_be_to_le_reversed(raw16_be: bytes) -> dict[str, Any]:
        """Models XenonRecomp's reversed 16-byte vector representation on little-endian hosts."""
        if len(raw16_be) != 16:
            raise ValueError("VMX128 vector must be exactly 16 bytes.")
        be_lanes = struct.unpack(">4f", raw16_be)
        reversed_bytes = raw16_be[::-1]
        le_lanes_wzyx = struct.unpack("<4f", reversed_bytes)
        return {
            "big_endian_xyzw": list(be_lanes),
            "host_le_wzyx_lanes": list(le_lanes_wzyx),
            "note": "XenonRecomp reverses all 16 bytes so host SIMD lane 0 == guest W, lane 3 == guest X.",
        }

    # --- Packed Vertex / Color Decoders (Xenos / RSX / NV2A) ---
    @staticmethod
    def decode_hendec3n(word: int) -> tuple[float, float, float]:
        """Xbox 360 D3DDECLTYPE_HEND3N (11-11-10 signed normalized packed normal)."""
        def _sext(val: int, bits: int) -> int:
            sign = 1 << (bits - 1)
            return (val & (sign - 1)) - (val & sign)

        x = _sext(word & 0x7FF, 11) / 1023.0
        y = _sext((word >> 11) & 0x7FF, 11) / 1023.0
        z = _sext((word >> 22) & 0x3FF, 10) / 511.0
        return (max(-1.0, x), max(-1.0, y), max(-1.0, z))

    @staticmethod
    def decode_dec3n(word: int) -> tuple[float, float, float, float]:
        """D3DDECLTYPE_DEC3N (10-10-10-2 signed normalized)."""
        def _sext(val: int, bits: int) -> int:
            sign = 1 << (bits - 1)
            return (val & (sign - 1)) - (val & sign)

        x = _sext(word & 0x3FF, 10) / 511.0
        y = _sext((word >> 10) & 0x3FF, 10) / 511.0
        z = _sext((word >> 20) & 0x3FF, 10) / 511.0
        w = _sext((word >> 30) & 0x3, 2) / 1.0
        return (max(-1.0, x), max(-1.0, y), max(-1.0, z), max(-1.0, min(1.0, w)))

    # --- Texture Swizzling / Tiling Address Math (Non-Square Safe Morton + Xenos 2D Tiling) ---
    @staticmethod
    def morton_2d_safe(x: int, y: int, width: int, height: int) -> int:
        """Non-square safe 2D Morton index (fixes overflow bug on rectangular NV2A/RSX textures)."""
        min_dim = min(width, height)
        interleave_bits = max(0, (min_dim - 1).bit_length())
        res = 0
        for i in range(interleave_bits):
            res |= ((x >> i) & 1) << (2 * i)
            res |= ((y >> i) & 1) << (2 * i + 1)
        if width > height:
            res |= (x >> interleave_bits) << (2 * interleave_bits)
        elif height > width:
            res |= (y >> interleave_bits) << (2 * interleave_bits)
        return res

    @staticmethod
    def xenos_tiled_offset_2d(x: int, y: int, pitch_texels: int, bytes_per_texel: int) -> int:
        """Xbox 360 Xenos 32x32 macro-tile + 8x8 micro-tile address calculation (reference formula)."""
        aligned_pitch = (pitch_texels + 31) & ~31
        log_bpp = (bytes_per_texel >> 2) + ((bytes_per_texel >> 1) >> (bytes_per_texel >> 2))
        macro = ((x >> 5) + (y >> 5) * (aligned_pitch >> 5)) << (log_bpp + 7)
        micro = (((x & 7) + ((y & 6) << 2)) << log_bpp)
        offset = macro + ((micro & ~15) << 1) + (micro & 15) + ((y & 8) << (3 + log_bpp)) + ((y & 1) << 4)
        return (((offset & ~511) << 3) + ((offset & 448) << 2) + (offset & 63)
                + ((y & 16) << 7) + (((((y & 8) >> 2) + (x >> 3)) & 3) << 6)) >> log_bpp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Memory endian/rebase/vertex/swizzle helper.")
    parser.add_argument("--hendec3n", default="", help="Hex word e.g. 0x1FF003FF")
    parser.add_argument("--rebase", default="", help="guest_hex,base_hex")
    args = parser.parse_args(argv)
    mc = MemoryConverter()
    if args.hendec3n:
        print(json.dumps({"hendec3n": mc.decode_hendec3n(int(args.hendec3n, 16))}, indent=2))
    elif args.rebase:
        g, b = [int(x.strip(), 16) for x in args.rebase.split(",")]
        print(json.dumps(mc.guest32_to_host64(g, b), indent=2))
    else:
        print(json.dumps({"morton_3_5_16x8": mc.morton_2d_safe(3, 5, 16, 8), "xenos_tiled_4_4": mc.xenos_tiled_offset_2d(4, 4, 128, 4)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
