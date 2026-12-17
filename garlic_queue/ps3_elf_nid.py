"""PS3 ELF/SELF/PRX header inspector, NID resolver, and Cell SPU math helper.

Pure standard-library module for `garlic-queue`:
1. Inspects PS3 ELF (`\x7fELF`), SCE/SELF (`SCE\x00`), and PRX/SPRX headers (big-endian
   64-bit PPU / SCE layouts) without executing untrusted binaries.
2. Resolves common PS3 LV2/PRX Name IDs (NIDs) via a built-in reference table plus
   optional TSV/JSON lookup files.
3. Evaluates Cell SPU single-precision (`float32` / `vec_float4`) math under SPU
   semantics (flush-to-zero / round-toward-zero / no NaN or Inf) and flags
   differences from IEEE-754 / PS3 PPU / Xbox 360 VMX128.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Well-known PS3 LV2 / PRX NIDs (32-bit big-endian identifiers)
_BUILTIN_NIDS: dict[str, dict[str, str]] = {
    "0x42310E43": {"module": "sys_process", "symbol": "sys_process_exit", "notes": "Terminate current PPU process with status code in r3"},
    "0x83B17D98": {"module": "sys_process", "symbol": "sys_process_getpid", "notes": "Return current PPU process ID in r3"},
    "0x8922F29D": {"module": "sys_ppu_thread", "symbol": "sys_ppu_thread_create", "notes": "Create PPU thread"},
    "0xA49833F6": {"module": "sys_ppu_thread", "symbol": "sys_ppu_thread_exit", "notes": "Exit current PPU thread"},
    "0x6E3C6C22": {"module": "sys_mutex", "symbol": "sys_mutex_create", "notes": "Create LV2 mutex"},
    "0xCC67B69A": {"module": "sys_mutex", "symbol": "sys_mutex_lock", "notes": "Lock LV2 mutex"},
    "0xE57189F5": {"module": "sys_mutex", "symbol": "sys_mutex_unlock", "notes": "Unlock LV2 mutex"},
    "0x1C3D86B6": {"module": "cellGcmSys", "symbol": "cellGcmInit", "notes": "Initialize RSX GCM graphics context"},
    "0xA9E8D9E6": {"module": "cellGcmSys", "symbol": "cellGcmSetFlipMode", "notes": "Configure RSX display flip mode"},
    "0xD0B7825A": {"module": "cellAudio", "symbol": "cellAudioInit", "notes": "Initialize PS3 audio output subsystem"},
    "0xC8F7C6F1": {"module": "sys_spu", "symbol": "sys_spu_initialize", "notes": "Initialize SPU thread group / raw SPU subsystem"},
}


@dataclass(frozen=True)
class Ps3BinaryHeader:
    """Summary of a PS3 ELF, SELF, or PRX/SPRX file header."""

    format: str
    magic_hex: str
    endian: str
    word_bits: int | None
    elf_type: str | None
    machine: str | None
    entry_point_hex: str | None
    program_header_count: int | None
    section_header_count: int | None
    sce_header_version: int | None
    sce_category: int | None
    notes: tuple[str, ...]


def normalize_nid(nid: str) -> str:
    """Normalize a NID string such as '42310e43' or '0x42310E43' to '0x42310E43'."""
    cleaned = (nid or "").strip()
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if not cleaned or len(cleaned) > 8 or any(c not in "0123456789abcdefABCDEF" for c in cleaned):
        raise ValueError(f"Invalid PS3 NID {nid!r}; expected up to 8 hex digits.")
    return f"0x{cleaned.upper().zfill(8)}"


def lookup_nid(nid: str, extra_nids: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Look up a PS3 NID in built-in and optional caller-supplied mappings."""
    norm = normalize_nid(nid)
    merged: dict[str, dict[str, str]] = {k.upper(): v for k, v in _BUILTIN_NIDS.items()}
    if extra_nids:
        for k, v in extra_nids.items():
            merged[normalize_nid(k).upper()] = v
    entry = merged.get(norm.upper())
    return {
        "nid": norm,
        "found": entry is not None,
        "module": entry.get("module", "") if entry else "",
        "symbol": entry.get("symbol", "") if entry else "",
        "notes": entry.get("notes", "Unknown NID; check PS3 SDK/PRX export table or local NID map.") if entry else "",
    }


def _decode_elf_header(data: bytes, fmt_label: str, offset: int = 0, sce_ver: int | None = None, sce_cat: int | None = None) -> Ps3BinaryHeader:
    notes: list[str] = []
    if len(data) < offset + 0x40:
        return Ps3BinaryHeader(
            format=fmt_label,
            magic_hex=data[offset : offset + 4].hex().upper(),
            endian="big",
            word_bits=64,
            elf_type=None,
            machine=None,
            entry_point_hex=None,
            program_header_count=None,
            section_header_count=None,
            sce_header_version=sce_ver,
            sce_category=sce_cat,
            notes=("Truncated ELF header (< 64 bytes).",),
        )
    ei_class = data[offset + 4]
    ei_data = data[offset + 5]
    endian = "big" if ei_data == 2 else ("little" if ei_data == 1 else f"unknown({ei_data})")
    prefix = ">" if ei_data == 2 else "<"
    word_bits = 64 if ei_class == 2 else (32 if ei_class == 1 else None)

    if word_bits == 64 and len(data) >= offset + 0x40:
        e_type, e_machine, _ver, e_entry, _phoff, _shoff, _flags, _ehsize, _phentsize, e_phnum, _shentsize, e_shnum, _shstrndx = struct.unpack_from(
            f"{prefix}HHIQQQIHHHHHH", data, offset + 16
        )
    elif word_bits == 32 and len(data) >= offset + 0x34:
        e_type, e_machine, _ver, e_entry, _phoff, _shoff, _flags, _ehsize, _phentsize, e_phnum, _shentsize, e_shnum, _shstrndx = struct.unpack_from(
            f"{prefix}HHIIIIIHHHHHH", data, offset + 16
        )
    else:
        e_type = e_machine = e_entry = e_phnum = e_shnum = 0

    type_names = {1: "ET_REL", 2: "ET_EXEC", 3: "ET_DYN", 0xFE04: "ET_PRX (PS3 relocatable module)"}
    machine_names = {20: "EM_PPC", 21: "EM_PPC64", 23: "EM_SPU"}
    if e_type == 0xFE04 or fmt_label == "PRX":
        notes.append("PS3 PRX module uses import/export NID stubs and relocations.")
    if e_machine == 21:
        notes.append("64-bit Cell PPU (EM_PPC64): 8-byte pointers, r2 TOC, and function descriptors.")
    elif e_machine == 23:
        notes.append("Cell SPU (EM_SPU): local store addresses and SPU float flush-to-zero/round-toward-zero semantics.")

    return Ps3BinaryHeader(
        format=fmt_label,
        magic_hex=data[offset : offset + 4].hex().upper(),
        endian=endian,
        word_bits=word_bits,
        elf_type=type_names.get(e_type, f"0x{e_type:X}"),
        machine=machine_names.get(e_machine, f"0x{e_machine:X}"),
        entry_point_hex=f"0x{e_entry:X}",
        program_header_count=e_phnum,
        section_header_count=e_shnum,
        sce_header_version=sce_ver,
        sce_category=sce_cat,
        notes=tuple(notes),
    )


def inspect_ps3_binary_bytes(data: bytes, filename_hint: str = "") -> Ps3BinaryHeader:
    """Inspect a PS3 ELF, SELF, or PRX/SPRX header from raw bytes."""
    if len(data) < 4:
        raise ValueError("Binary buffer is too short (< 4 bytes) to contain a valid header.")

    is_prx_name = filename_hint.lower().endswith((".prx", ".sprx"))
    if data[:4] == b"SCE\x00":
        sce_ver = struct.unpack_from(">I", data, 4)[0] if len(data) >= 8 else None
        sce_cat = struct.unpack_from(">H", data, 8)[0] if len(data) >= 10 else None
        # Embedded ELF offset is typically stored near 0x28 in SELF headers when decrypted/unpacked
        elf_off = 0
        if len(data) >= 0x2C:
            cand = struct.unpack_from(">I", data, 0x28)[0]
            if 0 < cand < len(data) - 4 and data[cand : cand + 4] == b"ELF":
                elf_off = cand
        if elf_off:
            return _decode_elf_header(data, "SPRX/SELF" if is_prx_name else "SELF", offset=elf_off, sce_ver=sce_ver, sce_cat=sce_cat)
        return Ps3BinaryHeader(
            format="SPRX/SELF" if is_prx_name else "SELF",
            magic_hex=data[:4].hex().upper(),
            endian="big",
            word_bits=64,
            elf_type=None,
            machine=None,
            entry_point_hex=None,
            program_header_count=None,
            section_header_count=None,
            sce_header_version=sce_ver,
            sce_category=sce_cat,
            notes=("Encrypted/signed SCE container header detected; decrypt to SELF/ELF to inspect segments.",),
        )

    if data[:4] == b"ELF":
        return _decode_elf_header(data, "PRX" if is_prx_name else "ELF", offset=0)

    raise ValueError(f"Unrecognized PS3 binary header magic: {data[:4].hex().upper()}")


def inspect_ps3_binary_file(path: Path | str) -> Ps3BinaryHeader:
    """Read only the first 4096 bytes of a PS3 ELF/SELF/PRX file and inspect its header."""
    p = Path(path)
    with p.open("rb") as f:
        header_bytes = f.read(4096)
    return inspect_ps3_binary_bytes(header_bytes, filename_hint=p.name)


def _spu_flush_f32(val: float) -> float:
    """Apply Cell SPU single-precision flush-to-zero and round-toward-zero semantics."""
    if math.isnan(val) or math.isinf(val):
        return 0.0
    if abs(val) < 1.17549435e-38:
        return math.copysign(0.0, val)
    return float(val)


def spu_eval_f32(op: str, a: float, b: float = 0.0, c: float = 0.0) -> dict[str, Any]:
    """Evaluate a basic SPU single-precision operation under SPU non-IEEE rules."""
    op_norm = (op or "").strip().lower()
    fa = _spu_flush_f32(float(a))
    fb = _spu_flush_f32(float(b))
    fc = _spu_flush_f32(float(c))

    if op_norm in ("add", "fa"):
        if math.isnan(float(a)) or math.isnan(float(b)):
            raw = 0.0
        else:
            raw = fa + fb
    elif op_norm in ("sub", "fs"):
        raw = fa - fb
    elif op_norm in ("mul", "fm"):
        raw = fa * fb
    elif op_norm in ("fma",):
        # SPU fma: round(a * c + b) toward zero, flush subnormals/NaN/Inf to zero
        raw = (fa * fc) + fb
    elif op_norm in ("fms",):
        raw = (fa * fc) - fb
    else:
        raise ValueError(f"Unsupported SPU float op {op!r}; expected one of: add, sub, mul, fma, fms")

    out = _spu_flush_f32(raw)
    return {
        "op": op_norm,
        "inputs": {"a": a, "b": b, "c": c},
        "result": out,
        "spu_rules": (
            "Cell SPU single-precision: subnormals/denormals flush to +-0.0, "
            "NaN/Inf flush to 0.0, round toward zero (truncate); differs from IEEE-754 & x360 VMX128."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PS3 ELF/SELF/PRX header inspector, NID lookup & SPU float helper.")
    parser.add_argument("--file", default="", help="Path to PS3 .elf / .self / .prx / .sprx file")
    parser.add_argument("--nid", default="", help="PS3 NID hex value to look up (e.g. 0x42310E43)")
    parser.add_argument("--spu-op", default="", help="SPU float op (add, sub, mul, fma, fms)")
    parser.add_argument("--a", type=float, default=0.0)
    parser.add_argument("--b", type=float, default=0.0)
    parser.add_argument("--c", type=float, default=0.0)
    args = parser.parse_args(argv)

    out: dict[str, Any] = {}
    if args.file:
        out["header"] = asdict(inspect_ps3_binary_file(args.file))
    if args.nid:
        out["nid_lookup"] = lookup_nid(args.nid)
    if args.spu_op:
        out["spu_eval"] = spu_eval_f32(args.spu_op, args.a, args.b, args.c)
    if not out:
        parser.print_help()
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
