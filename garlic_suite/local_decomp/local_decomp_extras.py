import struct
from typing import Any


def _parse_int(v: Any) -> int:
    return int(v, 0) if isinstance(v, str) else int(v)


def _mulhs32(a: int, b: int) -> int:
    if a >= 0x80000000:
        a -= 0x100000000
    if b >= 0x80000000:
        b -= 0x100000000
    return (a * b) >> 32


def _mulhu32(a: int, b: int) -> int:
    return ((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF)) >> 32


def _sign_extend(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val & (sign - 1)) - (val & sign)


def decode_magic_div(magic_hex: str, shift: int = 0, signed: bool = True, add_dividend: bool = False) -> dict:
    m_u = _parse_int(magic_hex) & 0xFFFFFFFF
    m_s = m_u - 0x100000000 if m_u >= 0x80000000 else m_u

    if signed and add_dividend and m_s < 0:
        eff_m = m_s + 0x100000000
    elif (not signed) and add_dividend:
        eff_m = m_u + 0x100000000
    else:
        eff_m = m_s if signed else m_u

    if eff_m == 0:
        return {"error": "magic value cannot be 0"}

    approx = (1 << (32 + shift)) / abs(eff_m)
    base_d = max(1, int(round(approx)))
    candidates = [d for d in range(max(1, base_d - 2), base_d + 3)]
    if signed and eff_m < 0:
        candidates = [-d for d in candidates]

    for d in candidates:
        samples = [0, 1, 2, abs(d) - 1, abs(d), abs(d) + 1, 1000, 0x7FFFFFFF]
        if signed:
            samples += [-1, -2, -abs(d) - 1, -abs(d), -abs(d) + 1, -1000, -0x7FFFFFFF]
        else:
            samples += [0x80000000, 0xFFFFFFFF]

        ok = True
        for n in samples:
            if signed:
                hi = _mulhs32(n, m_u)
                if add_dividend:
                    hi = _sign_extend((hi + n) & 0xFFFFFFFF, 32)
                q = hi >> shift
                q += 1 if q < 0 else 0
                expected = int(n / d)
            else:
                hi = _mulhu32(n, m_u)
                q = (((hi + n) >> 1) >> (shift - 1)) if (add_dividend and shift > 0) else (hi >> shift)
                expected = n // d
            if q != expected:
                ok = False
                break
        if ok:
            return {"divisor": d, "verified": True, "formula": f"n / {d}"}

    return {"approx_divisor": base_d, "verified": False, "note": "Check shift or add_dividend flag."}


def decode_float_format(fmt: str, value: str, endian: str = "value") -> dict:
    """
    Decode raw hex constants into float, fixed-point, vertex, or packed color formats.
    fmt: 'f32', 'f64', 'f16', 'dec3n', 'q16_16', 'snorm16', 'unorm16', 'd3dcolor', 'rgb565', 'argb1555', 'argb4444'.
    endian: 'value' (logical register/constant hex, no swap) or 'mem_le' (raw little-endian bytes).
    """
    v = _parse_int(value)
    bo = "<" if endian == "mem_le" else ">"

    def _u32(x: int) -> int:
        x &= 0xFFFFFFFF
        return int.from_bytes(x.to_bytes(4, "big"), "little") if endian == "mem_le" else x

    def _u16(x: int) -> int:
        x &= 0xFFFF
        return int.from_bytes(x.to_bytes(2, "big"), "little") if endian == "mem_le" else x

    if fmt == "f32":
        v &= 0xFFFFFFFF
        return {"f32": struct.unpack(bo + "f", v.to_bytes(4, "big"))[0], "hex": f"0x{v:08x}"}
    if fmt == "f64":
        v &= 0xFFFFFFFFFFFFFFFF
        return {"f64": struct.unpack(bo + "d", v.to_bytes(8, "big"))[0], "hex": f"0x{v:016x}"}
    if fmt == "f16":
        v &= 0xFFFF
        return {"f16": struct.unpack(bo + "e", v.to_bytes(2, "big"))[0], "hex": f"0x{v:04x}"}
    if fmt == "dec3n":
        u = _u32(v)
        x = max(-1.0, _sign_extend(u & 0x3FF, 10) / 511.0)
        y = max(-1.0, _sign_extend((u >> 10) & 0x3FF, 10) / 511.0)
        z = max(-1.0, _sign_extend((u >> 20) & 0x3FF, 10) / 511.0)
        w = _sign_extend((u >> 30) & 0x3, 2)
        return {"x": round(x, 6), "y": round(y, 6), "z": round(z, 6), "w": w}
    if fmt == "q16_16":
        s = _sign_extend(_u32(v), 32)
        return {"q16_16": s / 65536.0, "int_part": s >> 16, "frac_u16": s & 0xFFFF}
    if fmt == "snorm16":
        s = _sign_extend(_u16(v), 16)
        return {"snorm16": round(max(-1.0, s / 32767.0), 6), "raw_i16": s}
    if fmt == "unorm16":
        u = _u16(v)
        return {"unorm16": round(u / 65535.0, 6), "raw_u16": u}
    if fmt == "d3dcolor":
        u = _u32(v)
        a, r, g, b = (u >> 24) & 0xFF, (u >> 16) & 0xFF, (u >> 8) & 0xFF, u & 0xFF
        return {"a": a, "r": r, "g": g, "b": b, "norm": [round(c / 255.0, 4) for c in (a, r, g, b)]}
    if fmt == "rgb565":
        u = _u16(v)
        r, g, b = (u >> 11) & 0x1F, (u >> 5) & 0x3F, u & 0x1F
        return {"r5": r, "g6": g, "b5": b, "rgb888": [(r * 255) // 31, (g * 255) // 63, (b * 255) // 31]}
    if fmt == "argb1555":
        u = _u16(v)
        a, r, g, b = (u >> 15) & 1, (u >> 10) & 0x1F, (u >> 5) & 0x1F, u & 0x1F
        return {"a1": a, "r5": r, "g5": g, "b5": b, "argb8888": [a * 255, (r * 255) // 31, (g * 255) // 31, (b * 255) // 31]}
    if fmt == "argb4444":
        u = _u16(v)
        a, r, g, b = (u >> 12) & 0xF, (u >> 8) & 0xF, (u >> 4) & 0xF, u & 0xF
        return {"a4": a, "r4": r, "g4": g, "b4": b, "argb8888": [c * 17 for c in (a, r, g, b)]}
    raise ValueError(f"Unsupported fmt: {fmt}")


def map_abi_args(arch: str, convention: str, arg_types: list[str]) -> dict:
    mapped = []
    if arch == "xbox_x86":
        stack_off = 4  # [esp+4] after return address
        fast_regs = ["ecx", "edx"] if convention == "fastcall" else []
        for i, t in enumerate(arg_types):
            if convention == "thiscall" and i == 0 and t in ("int", "ptr"):
                loc = "ecx"
            elif convention == "fastcall" and t in ("int", "ptr") and fast_regs:
                loc = fast_regs.pop(0)
            else:
                loc = f"[esp+0x{stack_off:x}]"
                stack_off += 8 if t in ("f64", "i64", "u64") else 4
            mapped.append({"arg": i, "type": t, "location": loc})
        return {"arch": arch, "convention": convention, "args": mapped}

    if arch == "xbox360_ppc":
        gpr, fpr, vr = 3, 1, 2
        # Xbox 360 PPC: slots 0..7 (r3..r10 home area) occupy r1+0x10..0x4F;
        # slot 8 (9th arg) starts at r1+0x50 (64-bit) / r1+0x54 (32-bit big-endian).
        slot_off = 0x10
        for i, t in enumerate(arg_types):
            if t == "vec128":
                if vr <= 13:
                    loc = f"v{vr}"
                    vr += 1
                else:
                    slot_off = (slot_off + 15) & ~15
                    loc = f"[r1+0x{slot_off:x}]"
                    slot_off += 16
            elif t in ("f32", "f64"):
                if fpr <= 13:
                    loc = f"f{fpr}"
                    fpr += 1
                else:
                    loc = f"[r1+0x{slot_off + (4 if t == 'f32' else 0):x}]"
                gpr += 1
                slot_off += 8
            else:
                if gpr <= 10:
                    loc = f"r{gpr}"
                else:
                    is_64 = t in ("i64", "u64")
                    loc = f"[r1+0x{slot_off + (0 if is_64 else 4):x}]"
                gpr += 1
                slot_off += 8
            mapped.append({"arg": i, "type": t, "location": loc})
        return {"arch": arch, "convention": "ppc", "args": mapped}

    raise ValueError("arch must be 'xbox_x86' or 'xbox360_ppc'")


def decode_jumptable(base_addr: str, entries_hex: list[str], mode: str = "rel32") -> dict:
    base = _parse_int(base_addr)
    cases = {}
    for idx, raw in enumerate(entries_hex):
        val = _parse_int(raw)
        if mode == "abs32":
            target = val & 0xFFFFFFFF
        elif mode == "rel32":
            target = (base + _sign_extend(val & 0xFFFFFFFF, 32)) & 0xFFFFFFFF
        elif mode == "rel16":
            target = (base + _sign_extend(val & 0xFFFF, 16)) & 0xFFFFFFFF
        else:
            raise ValueError("mode must be 'abs32', 'rel32', or 'rel16'")
        cases[f"case_{idx}"] = f"0x{target:08x}"
    return {"base": f"0x{base:08x}", "mode": mode, "cases": cases}


def register_extra_tools(mcp, target: str = "all") -> list[str]:
    """Attach 4 pure-Python math/ABI/format helper tools to an existing FastMCP instance."""
    registered = []

    @mcp.tool()
    def magic_div_decode(magic_hex: str, shift: int = 0, signed: bool = True, add_dividend: bool = False) -> dict:
        """Decode compiler magic-number division (mulhw/mulhwu/imul + shift) into the exact 32-bit divisor."""
        return decode_magic_div(magic_hex, shift=shift, signed=signed, add_dividend=add_dividend)
    registered.append("magic_div_decode")

    @mcp.tool()
    def float_format_tool(fmt: str, value: str, endian: str = "value") -> dict:
        """Decode hex constants: fmt in [f32,f64,f16,dec3n,q16_16,snorm16,unorm16,d3dcolor,rgb565,argb1555,argb4444]. endian='value'|'mem_le'."""
        return decode_float_format(fmt, value, endian=endian)
    registered.append("float_format_tool")

    @mcp.tool()
    def abi_mapper(arch: str, convention: str, arg_types: list[str]) -> dict:
        """Map args to registers/stack for arch='xbox_x86' (cdecl/stdcall/thiscall/fastcall) or arch='xbox360_ppc'."""
        return map_abi_args(arch, convention, arg_types)
    registered.append("abi_mapper")

    @mcp.tool()
    def jumptable_decode(base_addr: str, entries_hex: list[str], mode: str = "rel32") -> dict:
        """Convert raw jump-table hex entries into case -> target address pairs (mode: abs32, rel32, rel16)."""
        return decode_jumptable(base_addr, entries_hex, mode=mode)
    registered.append("jumptable_decode")

    return registered
