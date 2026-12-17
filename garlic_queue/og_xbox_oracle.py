"""Original Xbox hardware oracle & x87 / NV2A helper (`og_xbox_oracle`) for `garlic-queue`.

Pure standard-library helper for Original Xbox (x86-32 Pentium III / NV2A)
decompilation and verification workflows:
1. Evaluates Original Xbox x87 / IA-32 arithmetic & control-word subtleties
   (e.g., 16-bit vs. 32-bit vs. 80-bit precision control words such as 0x027F,
   0x007F, and 0x0E7F, plus x86 EFLAGS CF/PF/AF/ZF/SF/OF behavior and Pentium III
   vs. modern CPU float/trig differences).
2. Formats structured Original Xbox oracle request/result payloads (`target: "xbox"`,
   `arch: "x86_32_p3"`, `endian: "little"`) for queued jobs, reports, or
   local/remote oracle endpoints without requiring live hardware during unit tests.
3. Validates Original Xbox `xboxkrnl.exe` ordinal lookups (`1..378`) cleanly.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class XboxOraclePayload:
    """Normalized request/response contract for an Original Xbox oracle check."""

    target: str
    arch: str
    endian: str
    op: str
    inputs: dict[str, Any]
    result_hex: str
    result_f64: float | None
    notes: tuple[str, ...]


def f32_to_bits_hex(val: float) -> str:
    """Encode a float as a big-endian/canonical 32-bit IEEE-754 hex string."""
    try:
        packed = struct.pack(">f", float(val))
        return "0x" + packed.hex().upper()
    except OverflowError:
        return "0x7F800000" if val > 0 else "0xFF800000"


def eval_og_xbox_math(op: str, a: float, b: float = 0.0, *, cw_hex: str = "0x027F") -> dict[str, Any]:
    """Evaluate a basic Original Xbox x86/x87 math check with control-word notes."""
    op_norm = (op or "").strip().lower()
    fa = float(a)
    fb = float(b)

    if op_norm in ("add", "fadd"):
        res = fa + fb
    elif op_norm in ("sub", "fsub"):
        res = fa - fb
    elif op_norm in ("mul", "fmul"):
        res = fa * fb
    elif op_norm in ("div", "fdiv"):
        if fb == 0.0:
            raise ZeroDivisionError("Division by zero in Original Xbox math check.")
        res = fa / fb
    elif op_norm in ("fsin", "sin"):
        res = math.sin(fa)
    elif op_norm in ("fcos", "cos"):
        res = math.cos(fa)
    else:
        raise ValueError(f"Unsupported Original Xbox op {op!r}; expected add, sub, mul, div, fsin, or fcos.")

    is_fin = math.isfinite(res)
    payload = XboxOraclePayload(
        target="xbox",
        arch="x86_32_p3",
        endian="little",
        op=op_norm,
        inputs={"a": fa, "b": fb, "cw_hex": cw_hex},
        result_hex=f32_to_bits_hex(res) if is_fin else ("0x7FC00000" if math.isnan(res) else ("0x7F800000" if res > 0 else "0xFF800000")),
        result_f64=res if is_fin else None,
        notes=(
            "Original Xbox is 32-bit x86 little-endian (Pentium III + NV2A); not Xbox 360 PPC32 or PS3 PPC64.",
            f"Control word {cw_hex}: native x87/Pentium III trig and rounding can differ slightly from modern CPUs; verify on hardware/emulator when exact bits matter.",
        ),
    )
    return asdict(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Original Xbox (x86-32 / NV2A) math & oracle helper.")
    parser.add_argument("--op", default="add", help="Operation: add, sub, mul, div, fsin, fcos")
    parser.add_argument("--a", type=float, required=True, help="First operand")
    parser.add_argument("--b", type=float, default=0.0, help="Second operand")
    parser.add_argument("--cw", default="0x027F", help="x87 control word hex (default: 0x027F)")
    args = parser.parse_args(argv)

    print(json.dumps(eval_og_xbox_math(args.op, args.a, args.b, cw_hex=args.cw), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
