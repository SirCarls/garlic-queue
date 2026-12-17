import json
import re
import subprocess
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
X87_BIN = HERE / "x87_oracle"
VMX128_BIN = HERE / "vmx128_oracle"

TYPE_LAYOUT = {
    # type: (size32, align32, size64, align64, c_type)
    "i8":  (1, 1, 1, 1, "int8_t"),   "u8":  (1, 1, 1, 1, "uint8_t"),
    "i16": (2, 2, 2, 2, "int16_t"),  "u16": (2, 2, 2, 2, "uint16_t"),
    "i32": (4, 4, 4, 4, "int32_t"),  "u32": (4, 4, 4, 4, "uint32_t"),
    "f32": (4, 4, 4, 4, "float"),
    "i64": (8, 8, 8, 8, "int64_t"),  "u64": (8, 8, 8, 8, "uint64_t"),
    "f64": (8, 8, 8, 8, "double"),
    "ptr": (4, 4, 8, 8, "void*"),
}


def _parse_int(v: Any) -> int:
    return int(v, 0) if isinstance(v, str) else int(v)


def _align_up(offset: int, align: int) -> int:
    return (offset + align - 1) & ~(align - 1)


def _parse_type(raw_type: str) -> tuple[str, int]:
    m = re.fullmatch(r"([a-z0-9_]+)(?:\[(\d+)\])?", raw_type.strip())
    if not m or m.group(1) not in TYPE_LAYOUT:
        raise ValueError(f"Unsupported type: {raw_type}")
    return m.group(1), int(m.group(2) or 1)


def calc_struct_diff(fields: list[list[str]], pack: int = 0) -> dict:
    off32 = off64 = 0
    max_a32 = max_a64 = 1
    out_fields = []

    for name, raw_type in fields:
        base, count = _parse_type(raw_type)
        s32, a32, s64, a64, _ = TYPE_LAYOUT[base]
        if pack > 0:
            a32, a64 = min(a32, pack), min(a64, pack)

        off32 = _align_up(off32, a32)
        off64 = _align_up(off64, a64)
        out_fields.append({
            "name": name,
            "type": raw_type,
            "off32": hex(off32),
            "off64": hex(off64),
            "delta": off64 - off32,
            "drifted": off32 != off64,
        })
        off32 += s32 * count
        off64 += s64 * count
        max_a32, max_a64 = max(max_a32, a32), max(max_a64, a64)

    size32 = _align_up(off32, max_a32)
    size64 = _align_up(off64, max_a64)
    return {
        "size32": size32, "align32": max_a32,
        "size64": size64, "align64": max_a64,
        "size_delta": size64 - size32,
        "fields": out_fields,
    }


def reconstruct_c_struct(
    observations: list[list[Any]],
    struct_name: str = "UnknownStruct",
    total_size: int = 0,
    arch: str = "32",
) -> dict:
    """
    Reconstruct a gap-padded C struct from sparse disassembly accesses:
    observations: [[offset_hex_or_int, type_str, field_name], ...]
    arch: '32' (ILP32, 4-byte ptr) or '64' (LP64, 8-byte ptr).
    """
    parsed = []
    for item in observations:
        off = _parse_int(item[0])
        raw_type = str(item[1])
        name = str(item[2])
        base, count = _parse_type(raw_type)
        s32, a32, s64, a64, c_type = TYPE_LAYOUT[base]
        fsize = (s32 if arch == "32" else s64) * count
        falign = a32 if arch == "32" else a64
        parsed.append((off, fsize, falign, c_type, count, name))

    parsed.sort(key=lambda x: x[0])
    lines = [f"typedef struct {struct_name} {{"]
    asserts = []
    overlaps = []
    unaligned = []
    cur = 0

    for off, fsize, falign, c_type, count, name in parsed:
        if off < cur:
            overlaps.append({"field": name, "offset": hex(off), "cursor": hex(cur)})
            continue
        if off % falign != 0:
            unaligned.append({"field": name, "offset": hex(off), "expected_align": falign})
        if off > cur:
            gap = off - cur
            lines.append(f"    uint8_t _pad_0x{cur:X}[0x{gap:X}]; // 0x{cur:X}..0x{off - 1:X}")
            cur = off
        decl = f"{c_type} {name}[{count}]" if count > 1 else f"{c_type} {name}"
        lines.append(f"    {decl}; // 0x{off:X} (size 0x{fsize:X})")
        asserts.append(f"static_assert(offsetof({struct_name}, {name}) == 0x{off:X}, \"{name} offset mismatch\");")
        cur = off + fsize

    if total_size > cur:
        tail = total_size - cur
        lines.append(f"    uint8_t _pad_tail_0x{cur:X}[0x{tail:X}]; // 0x{cur:X}..0x{total_size - 1:X}")
        cur = total_size

    lines.append(f"}} {struct_name};")
    if total_size > 0:
        asserts.append(f"static_assert(sizeof({struct_name}) == 0x{total_size:X}, \"{struct_name} size mismatch\");")

    return {
        "struct_name": struct_name,
        "arch": arch,
        "computed_size": cur,
        "computed_size_hex": hex(cur),
        "overlaps": overlaps,
        "unaligned_fields": unaligned,
        "c_code": "\n".join(lines + [""] + asserts),
    }


def translate_addr32_to_64(guest_addr: str = "0x0", offset: int = 0, host_base: str = "0x0", mask: str = "0xFFFFFFFF") -> dict:
    wrapped = (_parse_int(guest_addr) + int(offset)) & 0xFFFFFFFF
    masked = wrapped & _parse_int(mask)
    host64 = _parse_int(host_base) + masked
    return {
        "wrapped_guest32": f"0x{wrapped:08x}",
        "masked_guest32": f"0x{masked:08x}",
        "host64": f"0x{host64:x}",
    }


def extract_ppc_bitfield(val: str, start_bit: int, end_bit: int, numbering: str = "ppc", width: int = 32) -> dict:
    if width not in (8, 16, 32, 64):
        raise ValueError("width must be 8, 16, 32, or 64")
    if not (0 <= start_bit <= end_bit < width):
        raise ValueError(f"Invalid bit range [{start_bit}, {end_bit}] for width {width}")
    v = _parse_int(val) & ((1 << width) - 1)
    nbits = (end_bit - start_bit) + 1
    shift = ((width - 1) - end_bit) if numbering == "ppc" else start_bit
    mask = (1 << nbits) - 1
    extracted = (v >> shift) & mask
    bswap = int.from_bytes(v.to_bytes(width // 8, "big"), "little")
    return {
        "extracted_hex": hex(extracted),
        "extracted_dec": extracted,
        "bswap_hex": f"0x{bswap:0{width // 4}x}",
    }


def register_local_tools(mcp, target: str = "all") -> list[str]:
    """Attach core local x86_64 decomp tools filtered by target ('xbox', 'xbox360', 'all')."""
    registered = []

    if target in ("xbox", "all"):
        @mcp.tool()
        def x87_eval(op: str, a: str, b: str = "0.0", cw_hex: str = "0x027F") -> dict:
            """Native x87 FPU op on local x86_64 silicon. Default cw_hex=0x027F (Original Xbox 53-bit MSVC)."""
            proc = subprocess.run(
                [str(X87_BIN), op, str(a), str(b), cw_hex],
                capture_output=True, text=True, check=True,
            )
            return json.loads(proc.stdout.strip())
        registered.append("x87_eval")

    if target in ("xbox360", "all"):
        @mcp.tool()
        def vmx128_eval(op: str, a: str, b: str = "", imm: int = 0) -> dict:
            """Xbox 360 Xenon VMX128 helper (big-endian lane 0..3): vmsum3fp, vmsum4fp, vpermwi128, vrlimi128, vpkd3d_d3dcolor, vupkd3d_d3dcolor."""
            proc = subprocess.run(
                [str(VMX128_BIN), op, str(a), str(b), str(imm)],
                capture_output=True, text=True, check=True,
            )
            return json.loads(proc.stdout.strip())
        registered.append("vmx128_eval")

        @mcp.tool()
        def ppc_bitfield(val: str, start_bit: int, end_bit: int, numbering: str = "ppc", width: int = 32) -> dict:
            """Extract bitfield and endian-swap. numbering='ppc' uses IBM MSB-0 (bit 0=MSB); 'x86' uses LSB-0."""
            return extract_ppc_bitfield(val, start_bit, end_bit, numbering=numbering, width=width)
        registered.append("ppc_bitfield")

    @mcp.tool()
    def mem32_to_64(
        mode: str,
        guest_addr: str = "0x0",
        offset: int = 0,
        host_base: str = "0x0",
        mask: str = "0xFFFFFFFF",
        fields: list[list[Any]] | None = None,
        pack: int = 0,
        struct_name: str = "UnknownStruct",
        total_size: int = 0,
        arch: str = "32",
    ) -> dict:
        """
        mode='addr': 32-bit wrapped guest-to-host address translation.
        mode='struct': ILP32 vs LP64 C struct offset diff (fields=[[name, type], ...]).
        mode='reconstruct': Generate gap-padded C struct + static_asserts from sparse accesses (fields=[[offset, type, name], ...]).
        """
        if mode == "addr":
            return translate_addr32_to_64(guest_addr, offset, host_base, mask)
        if mode == "struct":
            return calc_struct_diff(fields or [], pack=pack)
        if mode == "reconstruct":
            return reconstruct_c_struct(fields or [], struct_name=struct_name, total_size=total_size, arch=arch)
        raise ValueError("mode must be 'addr', 'struct', or 'reconstruct'")
    registered.append("mem32_to_64")

    return registered
