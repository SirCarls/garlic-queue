"""6-Platform Calling Convention & ABI Mapper (Xbox x86, X360 PPC32, PS3 PPU64, PS3 SPU, PS2 EE, Switch ARM64)."""
from __future__ import annotations

import argparse
import json

ABI_TABLE = {
    "xbox_x86": {
        "arch": "x86_32 (Pentium III, little-endian)",
        "conventions": "cdecl / stdcall / thiscall (this in ECX, stack [ESP+4]) / fastcall (ECX, EDX)",
        "returns": "EAX (EDX:EAX 64-bit), ST0 (x87 float/double — watch CW 0x027F/0x007F/0x0E7F)",
        "callee_saved": "EBX, ESI, EDI, EBP",
    },
    "x360_ppc32": {
        "arch": "Xenon PowerPC 32-bit big-endian + VMX128",
        "int_args": "r3-r10 (32-bit pointers/ints; 64-bit split or full 64-bit GPR)",
        "fp_args": "f1-f13 (scalar FPU keeps denormals!)",
        "vec_args": "v1-v8 (VMX128 flushes denormals!)",
        "quirks": "32-bit CR0 & XER[CA] carry; varargs homed to stack; NEVER substitute PS3 64-bit ABI",
    },
    "ps3_ppu64": {
        "arch": "Cell PPU PowerPC 64-bit big-endian (LV2)",
        "int_args": "r3-r10",
        "fp_args": "f1-f13",
        "vec_args": "v2-v13 (NOTE: starts at v2, NOT v1!)",
        "quirks": "288-byte stack red zone; TOC pointer in r2; 64-bit CR0 & XER[CA]",
    },
    "ps3_spu": {
        "arch": "Cell SPU (128-bit unified regs $0-$127, 256 KB Local Store)",
        "args": "$3-$74 (return in $3-$74)",
        "quirks": "Non-IEEE float32 (FTZ, RTZ, finite 0xFF, +/-Smax); 16B/128B MFC DMA alignment",
    },
    "ps2_ee_mips": {
        "arch": "MIPS R5900 Emotion Engine (little-endian, O32/EABI64 hybrid, 32-bit pointers)",
        "int_args": "$a0-$a3 ($4-$7), EABI uses up to $t0-$t3",
        "fp_args": "$f12-$f15 (single-precision ONLY; no hardware f64, no NaN/Inf, clamped MADD.S)",
        "quirks": "Separate MIPS R3000A IOP runs .IRX modules (MODULE_RESIDENT_END / MODULE_NO_RESIDENT_END)",
    },
    "switch_arm64": {
        "arch": "AArch64 AAPCS64 (little-endian, Switch / Switch 2)",
        "int_args": "x0-x7 (return x0)",
        "fp_vec_args": "v0-v7 / s0-s7 / d0-d7",
        "quirks": "FCVTZS saturates NaN->0 and +overflow->INT_MAX (unlike x86 0x80000000)",
    },
}


class AbiMapper:
    def lookup(self, target: str = "") -> dict[str, object]:
        if not target:
            return ABI_TABLE
        key = target.strip().lower()
        aliases = {"xbox": "xbox_x86", "x360": "x360_ppc32", "ps3": "ps3_ppu64", "spu": "ps3_spu", "ps2": "ps2_ee_mips", "switch": "switch_arm64", "arm64": "switch_arm64"}
        key = aliases.get(key, key)
        if key not in ABI_TABLE:
            raise ValueError(f"Unknown ABI target {target!r}. Supported: {sorted(ABI_TABLE)}")
        return {key: ABI_TABLE[key]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Multi-console ABI & calling convention lookup.")
    p.add_argument("--target", default="")
    print(json.dumps(AbiMapper().lookup(p.parse_args().target), indent=2))
