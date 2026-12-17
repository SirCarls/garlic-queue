"""Exact Cell SPU single-precision OOP model & PS3/360 snippet planner for `garlic-queue`.

Corrects Cell SPU non-IEEE float32 rules:
- Subnormal inputs & outputs flush to +0.0 (FTZ).
- No NaN or Infinity: exponent `0xFF` is a FINITE extended range up to `±Smax`
  (`0x7FFFFFFF` / `0xFFFFFFFF`, magnitude `(2 - 2^-23) * 2^128`).
- Overflows saturate to `±Smax` (never flush to zero).
- Exact round-toward-zero (RTZ) truncation via `fractions.Fraction` (never IEEE RNE).
- Software pre-checks always stamp `hardware_status = "Not assessed"` until confirmed on `--on ps3`.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from fractions import Fraction
import json
import math
import struct
from typing import Any, Sequence

SPU_SMAX_POS_BITS = 0x7FFFFFFF
SPU_SMAX_NEG_BITS = 0xFFFFFFFF


class CellSpuFloat32Engine:
    """Bit-exact OOP model of Cell BE SPU single-precision float arithmetic (FTZ, 0xFF finite, ±Smax, RTZ)."""

    @staticmethod
    def bits_to_fraction(bits: int) -> Fraction:
        u = int(bits) & 0xFFFFFFFF
        sign = -1 if (u >> 31) else 1
        exp = (u >> 23) & 0xFF
        mant = u & 0x7FFFFF
        if exp == 0:
            return Fraction(0)  # FTZ: subnormals and signed zero flush to +0
        return Fraction(sign * ((1 << 23) + mant), 1) * (Fraction(2) ** (exp - 127 - 23))

    @staticmethod
    def float_to_spu_bits(val: float | int | Fraction) -> int:
        if isinstance(val, Fraction):
            return CellSpuFloat32Engine.fraction_to_bits_rtz(val)
        f = float(val)
        if math.isnan(f):
            return SPU_SMAX_POS_BITS
        if math.isinf(f):
            return SPU_SMAX_NEG_BITS if f < 0 else SPU_SMAX_POS_BITS
        if f == 0.0:
            return 0
        return CellSpuFloat32Engine.fraction_to_bits_rtz(Fraction(f))

    @staticmethod
    def fraction_to_bits_rtz(val: Fraction) -> int:
        if val == 0:
            return 0
        sign_bit = 1 if val < 0 else 0
        mag = -val if val < 0 else val
        # Smallest normal: 2^-126 -> below flushes to +0.0
        min_norm = Fraction(1, 1 << 126)
        if mag < min_norm:
            return 0
        # Largest SPU finite value: (2 - 2^-23) * 2^128
        max_spu = Fraction((1 << 24) - 1, 1 << 23) * (1 << 128)
        if mag >= max_spu:
            return SPU_SMAX_NEG_BITS if sign_bit else SPU_SMAX_POS_BITS
        # Find unbiased exponent e such that 2^e <= mag < 2^(e+1)
        num, den = mag.numerator, mag.denominator
        e = num.bit_length() - den.bit_length()
        # Adjust e cleanly using exact integer shifts
        if e >= 0:
            while num < (den << e):
                e -= 1
            while num >= (den << (e + 1)):
                e += 1
        else:
            while (num << (-e)) < den:
                e -= 1
            while (num << (-e)) >= (den << 1):
                e += 1
        biased = e + 127
        if biased <= 0:
            return 0
        if biased > 255:
            return SPU_SMAX_NEG_BITS if sign_bit else SPU_SMAX_POS_BITS
        # Compute significand truncated toward zero: floor(mag * 2^(23 - e))
        shift = 23 - e
        if shift >= 0:
            sig = (num << shift) // den
        else:
            sig = num // (den << (-shift))
        if sig >= (1 << 24):
            sig >>= 1
            biased += 1
            if biased > 255:
                return SPU_SMAX_NEG_BITS if sign_bit else SPU_SMAX_POS_BITS
        mant = sig & 0x7FFFFF
        return (sign_bit << 31) | (biased << 23) | mant

    @classmethod
    def eval_op_bits(cls, op: str, a_bits: int, b_bits: int = 0, c_bits: int = 0) -> int:
        fa = cls.bits_to_fraction(a_bits)
        fb = cls.bits_to_fraction(b_bits)
        fc = cls.bits_to_fraction(c_bits)
        op_n = (op or "").strip().lower()
        if op_n in ("add", "fa"):
            res = fa + fb
        elif op_n in ("sub", "fs"):
            res = fa - fb
        elif op_n in ("mul", "fm"):
            res = fa * fb
        elif op_n == "fma":
            res = (fa * fb) + fc
        elif op_n == "fms":
            res = (fa * fb) - fc
        elif op_n == "fnms":
            res = fc - (fa * fb)
        else:
            raise ValueError(f"Unsupported SPU op {op!r}; use add/fa, sub/fs, mul/fm, fma, fms, or fnms.")
        return cls.fraction_to_bits_rtz(res)


def f32_to_bits(val: float) -> str:
    """Pack a Python float into a big-endian Cell SPU 32-bit hex string (`0xXXXXXXXX`)."""
    bits = CellSpuFloat32Engine.float_to_spu_bits(val)
    return f"0x{bits:08X}"


@dataclass(frozen=True)
class SpuEvalResult:
    op: str
    lanes: list[dict[str, Any]]
    spu_notes: tuple[str, ...]
    hardware_status: str = "Not assessed"


def eval_spu_lanes(
    op: str,
    a_vals: Sequence[float],
    b_vals: Sequence[float] | None = None,
    c_vals: Sequence[float] | None = None,
) -> SpuEvalResult:
    """Evaluate 1 to 4 SPU float32 lanes (`fa`, `fs`, `fm`, `fma`, `fms`, `fnms`) with exact RTZ & ±Smax."""
    op_norm = (op or "").strip().lower()
    if op_norm not in ("add", "fa", "sub", "fs", "mul", "fm", "fma", "fms", "fnms"):
        raise ValueError(f"Unsupported SPU op {op!r}; use add/fa, sub/fs, mul/fm, fma, fms, or fnms.")

    n_lanes = max(len(a_vals), len(b_vals or ()), len(c_vals or ()), 1)
    if n_lanes > 4:
        raise ValueError("SPU vector lane helper supports up to 4 float32 lanes.")

    bs = list(b_vals or ())
    cs = list(c_vals or ())
    lanes: list[dict[str, Any]] = []

    for i in range(n_lanes):
        ab = CellSpuFloat32Engine.float_to_spu_bits(a_vals[i]) if i < len(a_vals) else 0
        bb = CellSpuFloat32Engine.float_to_spu_bits(bs[i]) if i < len(bs) else 0
        cb = CellSpuFloat32Engine.float_to_spu_bits(cs[i]) if i < len(cs) else 0
        out_bits = CellSpuFloat32Engine.eval_op_bits(op_norm, ab, bb, cb)
        out_frac = CellSpuFloat32Engine.bits_to_fraction(out_bits)
        try:
            out_float = float(out_frac)
        except OverflowError:
            out_float = float("inf") if out_frac > 0 else float("-inf")
        lanes.append(
            {
                "lane": i,
                "a_hex": f"0x{ab:08X}",
                "b_hex": f"0x{bb:08X}",
                "c_hex": f"0x{cb:08X}",
                "result": out_float,
                "result_hex": f"0x{out_bits:08X}",
            }
        )

    return SpuEvalResult(
        op=op_norm,
        lanes=lanes,
        spu_notes=(
            "Cell SPU float32 flushes subnormals to +0.0, treats exp 0xFF as finite (±Smax = 0x7FFFFFFF/0xFFFFFFFF), and truncates toward zero (RTZ).",
            "Software pre-check only (hardware_status='Not assessed'); confirm on physical PS3 (--on ps3).",
        ),
        hardware_status="Not assessed",
    )


def build_snippet_plan(instructions: Sequence[str], *, target: str = "x360") -> dict[str, Any]:
    """Prepare metadata for checking a short 1..8 instruction snippet across console targets."""
    cleaned = [line.strip() for line in instructions if line and line.strip()]
    if not cleaned:
        raise ValueError("Snippet requires at least one non-empty instruction line.")
    if len(cleaned) > 8:
        raise ValueError("Snippet check is capped at 8 instructions per round-trip to keep context small.")

    t_norm = (target or "x360").strip().lower()
    joined = " ".join(cleaned).lower()
    carry_or_cr0 = any(
        tok in joined
        for tok in (
            "addc", "adde", "subfc", "subfe", "addic", "subfic",
            "addme", "addze", "subfme", "subfze", "rlwinm.", "rlwnm.", "rlwimi.", "srawi.", "cntlzw.",
        )
    )
    notes: list[str] = []
    if t_norm in ("x360", "xbox360", "360") and carry_or_cr0:
        notes.append("Target is Xbox 360: use --on x360 when verifying 32-bit CR0 and XER[CA] carry behavior.")
    elif t_norm in ("ps3", "cell", "ppu") and carry_or_cr0:
        notes.append("PS3 PPU runs in 64-bit mode; 64-bit CR0/carry results differ from 32-bit Xbox 360.")

    return {
        "target": t_norm,
        "instruction_count": len(cleaned),
        "instructions": cleaned,
        "carry_or_cr0_sensitive": carry_or_cr0,
        "hardware_status": "Not assessed",
        "notes": notes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cell SPU float32 & snippet verification helper.")
    parser.add_argument("--op", default="add")
    parser.add_argument("--a", nargs="+", type=float, default=[1.0])
    parser.add_argument("--b", nargs="*", type=float, default=[])
    parser.add_argument("--c", nargs="*", type=float, default=[])
    args = parser.parse_args(argv)
    print(json.dumps(asdict(eval_spu_lanes(args.op, args.a, args.b, args.c)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
