"""PS3 scratch-buffer exec-mem & multi-instruction micro-sequence helper (`ps3_spu_exec_mem`) for `garlic-queue`.

Pure standard-library module for `garlic-queue`:
1. Models a bounded scratch buffer (`256` bytes by default, matching `exec-mem`
   scratch-buffer conventions) for inspecting big-endian 64-bit / 32-bit loads,
   stores, and carry/CR0 micro-sequences on PS3 (`ppc64` / `spu`) vs. Xbox 360
   (`ppc32` via `--on x360`).
2. Builds compact multi-instruction micro-sequence plans (capped to 1–8 short
   instructions so 4K–8K local LLMs stay well within context budgets) and flags
   whether any instruction touches carry/CR0 or SPU non-IEEE float rules.
"""
from __future__ import annotations

import argparse
import json
import struct
from dataclasses import asdict, dataclass
from typing import Any

MAX_MICRO_OPS = 8
DEFAULT_SCRATCH_BYTES = 256

_CARRY_CR0_OPS = {
    "addc", "adde", "subfc", "subfe", "addic", "subfic",
    "addme", "addze", "subfme", "subfze",
    "rlwinm.", "rlwnm.", "rlwimi.",
}


@dataclass(frozen=True)
class MicroSeqPlan:
    """Compact plan for a short 1..8 instruction micro-sequence check."""

    target: str
    ops: tuple[str, ...]
    scratch_bytes: int
    has_carry_or_cr0: bool
    recommended_oracle_flag: str
    warnings: tuple[str, ...]


def make_scratch_buffer(size: int = DEFAULT_SCRATCH_BYTES) -> bytearray:
    """Allocate a zero-initialized scratch buffer (default 256 bytes)."""
    n = int(size)
    if n <= 0 or n > 65536:
        raise ValueError(f"Invalid scratch buffer size {size!r}; expected 1..65536.")
    return bytearray(n)


def write_be32(buf: bytearray, offset: int, value: int) -> None:
    """Write a big-endian 32-bit unsigned word into `buf` at `offset`."""
    if offset < 0 or offset + 4 > len(buf):
        raise IndexError(f"Offset {offset} out of range for buffer of size {len(buf)}.")
    struct.pack_into(">I", buf, offset, int(value) & 0xFFFFFFFF)


def read_be32(buf: bytearray, offset: int) -> int:
    """Read a big-endian 32-bit unsigned word from `buf` at `offset`."""
    if offset < 0 or offset + 4 > len(buf):
        raise IndexError(f"Offset {offset} out of range for buffer of size {len(buf)}.")
    return struct.unpack_from(">I", buf, offset)[0]


def write_be64(buf: bytearray, offset: int, value: int) -> None:
    """Write a big-endian 64-bit unsigned doubleword into `buf` at `offset`."""
    if offset < 0 or offset + 8 > len(buf):
        raise IndexError(f"Offset {offset} out of range for buffer of size {len(buf)}.")
    struct.pack_into(">Q", buf, offset, int(value) & 0xFFFFFFFFFFFFFFFF)


def read_be64(buf: bytearray, offset: int) -> int:
    """Read a big-endian 64-bit unsigned doubleword from `buf` at `offset`."""
    if offset < 0 or offset + 8 > len(buf):
        raise IndexError(f"Offset {offset} out of range for buffer of size {len(buf)}.")
    return struct.unpack_from(">Q", buf, offset)[0]


def plan_micro_sequence(
    ops: list[str],
    *,
    target: str = "ps3",
    scratch_bytes: int = DEFAULT_SCRATCH_BYTES,
) -> dict[str, Any]:
    """Build a bounded (1..8 op) micro-sequence verification plan."""
    cleaned = [o.strip() for o in (ops or []) if o and o.strip()]
    if not cleaned:
        raise ValueError("Micro-sequence requires at least 1 instruction.")
    if len(cleaned) > MAX_MICRO_OPS:
        raise ValueError(f"Micro-sequence capped at {MAX_MICRO_OPS} ops to keep small-model context tight; got {len(cleaned)}.")

    buf = make_scratch_buffer(scratch_bytes)
    t_norm = (target or "ps3").strip().lower()
    if t_norm in ("cell", "ppu", "ppc64"):
        t_norm = "ps3"
    elif t_norm in ("xbox360", "360", "xenon", "ppc32"):
        t_norm = "x360"

    has_cc = any(op.lower() in _CARRY_CR0_OPS or op.endswith(".") for op in cleaned)
    warnings: list[str] = []
    if t_norm == "ps3" and has_cc:
        warnings.append(
            "PS3 runs in 64-bit mode; if verifying Xbox 360 32-bit CR0 or carry behavior, pass --on x360 instead."
        )
    if any(op.lower().startswith(("spu_", "fa", "fs", "fm", "fma", "fms")) for op in cleaned) and t_norm == "ps3":
        warnings.append(
            "Cell SPU float ops flush subnormals/denormals and NaN/Inf to zero with round-toward-zero truncation."
        )

    rec_flag = "--on x360" if (t_norm == "x360" or (t_norm == "ps3" and has_cc)) else "--on ps3"
    plan = MicroSeqPlan(
        target=t_norm,
        ops=tuple(cleaned),
        scratch_bytes=len(buf),
        has_carry_or_cr0=has_cc,
        recommended_oracle_flag=rec_flag,
        warnings=tuple(warnings),
    )
    return asdict(plan)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PS3 scratch-buffer exec-mem & micro-sequence planner.")
    parser.add_argument("--target", default="ps3", help="Target console: ps3 or x360")
    parser.add_argument("--ops", required=True, help="Comma-separated list of 1..8 ops")
    parser.add_argument("--scratch-bytes", type=int, default=DEFAULT_SCRATCH_BYTES)
    args = parser.parse_args(argv)

    op_list = [x.strip() for x in args.ops.split(",") if x.strip()]
    print(json.dumps(plan_micro_sequence(op_list, target=args.target, scratch_bytes=args.scratch_bytes), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
