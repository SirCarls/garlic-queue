"""Texture swizzling/tiling address math and packed vertex/color format decoders (OOP + exact Morton).

Fixes rectangular 2D Morton interleaving for Original Xbox (NV2A) and PS3 (RSX)
so `width != height` textures interleave bits only up to `min(width, height)`
and place remaining high bits linearly along the longer axis (staying strictly
within `0 .. width * height - 1`).
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from typing import Any


def _morton2d_bits(x: int, y: int, width: int, height: int) -> int:
    """Compute exact 2D Morton-interleaved texel index supporting square AND rectangular POT textures."""
    if width <= 0 or height <= 0:
        raise ValueError("Texture width and height must be positive.")
    if x < 0 or y < 0:
        raise ValueError("Texel coordinates (x, y) must be non-negative.")
    mx = x % width
    my = y % height

    w_bits = max(0, (width - 1).bit_length())
    h_bits = max(0, (height - 1).bit_length())
    common = min(w_bits, h_bits)

    code = 0
    out_bit = 0
    for bit in range(common):
        if (mx >> bit) & 1:
            code |= 1 << out_bit
        out_bit += 1
        if (my >> bit) & 1:
            code |= 1 << out_bit
        out_bit += 1

    # Remaining high bits along whichever dimension is larger
    if w_bits > common:
        code |= (mx >> common) << out_bit
    elif h_bits > common:
        code |= (my >> common) << out_bit
    return code


def swizzle_address(
    console: str,
    x: int,
    y: int,
    width: int,
    height: int,
    bpp: int = 4,
    *,
    z: int = 0,
    depth: int = 1,
    tile_w: int = 32,
    tile_h: int = 32,
) -> dict[str, Any]:
    """Calculate swizzled/tiled byte offset for `nv2a` (Original Xbox), `xenos` (Xbox 360), or `rsx` (PS3)."""
    if bpp <= 0:
        raise ValueError("Bytes per pixel / block (`bpp`) must be positive.")
    if z < 0 or depth <= 0 or z >= depth:
        raise ValueError("Invalid z / depth slice index.")
    if tile_w <= 0 or tile_h <= 0:
        raise ValueError("Tile dimensions must be positive.")

    kind = (console or "").strip().lower()
    if kind in ("xbox", "og_xbox", "nv2a", "swizzle2d"):
        idx = _morton2d_bits(x, y, width, height)
        slice_bytes = width * height * bpp
        byte_offset = z * slice_bytes + idx * bpp
        return {
            "console": "nv2a",
            "mode": "morton_2d",
            "coords": {"x": x, "y": y, "z": z},
            "dimensions": {"width": width, "height": height, "depth": depth, "bpp": bpp},
            "texel_index": idx,
            "byte_offset": byte_offset,
            "notes": "NV2A swizzled textures interleave x/y bits up to min(width, height), then step linearly along the larger axis.",
        }

    if kind in ("rsx", "ps3", "ps3_swizzle"):
        idx = _morton2d_bits(x, y, width, height)
        slice_bytes = width * height * bpp
        byte_offset = z * slice_bytes + idx * bpp
        return {
            "console": "rsx",
            "mode": "morton_swizzle",
            "coords": {"x": x, "y": y, "z": z},
            "dimensions": {"width": width, "height": height, "depth": depth, "bpp": bpp},
            "texel_index": idx,
            "byte_offset": byte_offset,
            "notes": "PS3 RSX supports both linear pitch layouts and square/rectangular Morton swizzled textures.",
        }

    if kind in ("x360", "xbox360", "xenos", "tiled"):
        tx = x // tile_w
        ty = y // tile_h
        lx = x % tile_w
        ly = y % tile_h
        tiles_across = max(1, (width + tile_w - 1) // tile_w)
        tile_idx = ty * tiles_across + tx
        tile_bytes = tile_w * tile_h * bpp
        local_offset = (ly * tile_w + lx) * bpp
        slice_bytes = ((width + tile_w - 1) // tile_w) * ((height + tile_h - 1) // tile_h) * tile_bytes
        byte_offset = z * slice_bytes + tile_idx * tile_bytes + local_offset
        return {
            "console": "xenos",
            "mode": "tiled_32x32",
            "coords": {"x": x, "y": y, "z": z},
            "tile": {"tx": tx, "ty": ty, "lx": lx, "ly": ly, "tile_w": tile_w, "tile_h": tile_h},
            "dimensions": {"width": width, "height": height, "depth": depth, "bpp": bpp},
            "byte_offset": byte_offset,
            "notes": "Xbox 360 Xenos stores GPU textures in tiled blocks (32x32 texels/blocks) with big-endian element byte order.",
        }

    raise ValueError(f"Unsupported texture swizzle target {console!r}; expected nv2a, xenos, or rsx.")


def _sign_extend(val: int, bits: int) -> int:
    sign_bit = 1 << (bits - 1)
    mask = (1 << bits) - 1
    v = val & mask
    return (v ^ sign_bit) - sign_bit


def decode_dec3n(packed_u32: int, *, signed: bool = True) -> dict[str, Any]:
    """Decode a 32-bit `DEC3N` / `HENDEC3N` packed vector (10-10-10-2 layout)."""
    u = int(packed_u32) & 0xFFFFFFFF
    raw_x = u & 0x3FF
    raw_y = (u >> 10) & 0x3FF
    raw_z = (u >> 20) & 0x3FF
    raw_w = (u >> 30) & 0x3
    if signed:
        sx, sy, sz = _sign_extend(raw_x, 10), _sign_extend(raw_y, 10), _sign_extend(raw_z, 10)
        sw = _sign_extend(raw_w, 2)
        return {
            "format": "DEC3N_SIGNED",
            "hex": f"0x{u:08X}",
            "raw": {"x": sx, "y": sy, "z": sz, "w": sw},
            "normalized": {
                "x": max(-1.0, sx / 511.0),
                "y": max(-1.0, sy / 511.0),
                "z": max(-1.0, sz / 511.0),
                "w": float(sw),
            },
        }
    return {
        "format": "UDEC3N_UNSIGNED",
        "hex": f"0x{u:08X}",
        "raw": {"x": raw_x, "y": raw_y, "z": raw_z, "w": raw_w},
        "normalized": {
            "x": raw_x / 1023.0,
            "y": raw_y / 1023.0,
            "z": raw_z / 1023.0,
            "w": raw_w / 3.0,
        },
    }


def decode_float16_bits(u16: int) -> float:
    return struct.unpack("<e", struct.pack("<H", int(u16) & 0xFFFF))[0]


def decode_rgb565(u16: int, *, bgr: bool = False) -> dict[str, Any]:
    v = int(u16) & 0xFFFF
    c0 = (v >> 11) & 0x1F
    c1 = (v >> 5) & 0x3F
    c2 = v & 0x1F
    if bgr:
        b5, g6, r5 = c0, c1, c2
    else:
        r5, g6, b5 = c0, c1, c2
    r8 = (r5 * 255 + 15) // 31
    g8 = (g6 * 255 + 31) // 63
    b8 = (b5 * 255 + 15) // 31
    return {
        "format": "BGR565" if bgr else "RGB565",
        "hex": f"0x{v:04X}",
        "packed_hex": f"0x{v:04X}",
        "r8": r8,
        "g8": g8,
        "b8": b8,
        "channels_565": {"r": r5, "g": g6, "b": b5},
        "channels_8bit": {"r": r8, "g": g8, "b": b8},
        "normalized": {"r": round(r8 / 255.0, 6), "g": round(g8 / 255.0, 6), "b": round(b8 / 255.0, 6)},
    }


def decode_short2n(packed_u32: int) -> dict[str, Any]:
    """Decode a 32-bit `SHORT2N` packed pair of signed 16-bit normalized values."""
    u = int(packed_u32) & 0xFFFFFFFF
    sx = _sign_extend(u & 0xFFFF, 16)
    sy = _sign_extend((u >> 16) & 0xFFFF, 16)
    return {
        "format": "SHORT2N",
        "packed_hex": f"0x{u:08X}",
        "signed_ints": {"x": sx, "y": sy},
        "normalized": {
            "x": round(max(-1.0, sx / 32767.0), 6),
            "y": round(max(-1.0, sy / 32767.0), 6),
        },
    }


def decode_short4n(packed_u64: int) -> dict[str, Any]:
    """Decode a 64-bit `SHORT4N` packed quad of signed 16-bit normalized values."""
    q = int(packed_u64) & 0xFFFFFFFFFFFFFFFF
    vals = [_sign_extend((q >> (16 * i)) & 0xFFFF, 16) for i in range(4)]
    names = ("x", "y", "z", "w")
    return {
        "format": "SHORT4N",
        "packed_hex": f"0x{q:016X}",
        "signed_ints": {names[i]: vals[i] for i in range(4)},
        "normalized": {names[i]: round(max(-1.0, vals[i] / 32767.0), 6) for i in range(4)},
    }


def half_to_float32(h: int) -> float:
    """Convert an IEEE-754 binary16 (uint16) value to Python float."""
    hu = int(h) & 0xFFFF
    sign = (hu >> 15) & 0x1
    exp = (hu >> 10) & 0x1F
    frac = hu & 0x3FF

    if exp == 0:
        if frac == 0:
            return math.copysign(0.0, -1.0 if sign else 1.0)
        # Subnormal half: (-1)^sign * 2^-14 * (frac / 2^10)
        val = (frac / 1024.0) * (2.0 ** -14)
        return -val if sign else val
    if exp == 31:
        if frac == 0:
            return float("-inf") if sign else float("inf")
        return float("nan")
    val = (1.0 + frac / 1024.0) * (2.0 ** (exp - 15))
    return -val if sign else val


def decode_float16_2(packed_u32: int) -> dict[str, Any]:
    """Decode two packed IEEE-754 half-floats (`FLOAT16_2`) from a 32-bit word."""
    u = int(packed_u32) & 0xFFFFFFFF
    h0 = u & 0xFFFF
    h1 = (u >> 16) & 0xFFFF
    return {
        "format": "FLOAT16_2",
        "packed_hex": f"0x{u:08X}",
        "half_hex": [f"0x{h0:04X}", f"0x{h1:04X}"],
        "floats": [half_to_float32(h0), half_to_float32(h1)],
    }


def decode_float16_4(packed_u64: int) -> dict[str, Any]:
    """Decode four packed IEEE-754 half-floats (`FLOAT16_4`) from a 64-bit word."""
    q = int(packed_u64) & 0xFFFFFFFFFFFFFFFF
    hs = [(q >> (16 * i)) & 0xFFFF for i in range(4)]
    return {
        "format": "FLOAT16_4",
        "packed_hex": f"0x{q:016X}",
        "half_hex": [f"0x{h:04X}" for h in hs],
        "floats": [half_to_float32(h) for h in hs],
    }




def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Console texture swizzle & packed vertex/color decoder.")
    parser.add_argument("--console", default="rsx")
    parser.add_argument("--x", type=int, default=0)
    parser.add_argument("--y", type=int, default=0)
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--height", type=int, default=64)
    parser.add_argument("--bpp", type=int, default=4)
    args = parser.parse_args(argv)
    print(json.dumps(swizzle_address(args.console, args.x, args.y, args.width, args.height, args.bpp), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
