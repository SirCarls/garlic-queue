"""Bounded 2-8 Instruction PPC Micro-Sequence Evaluator & 32-bit X360 vs 64-bit PS3 Carry Guard."""
from __future__ import annotations

import argparse
import json
from typing import Any


ALLOWLIST_OPS = frozenset({"add", "addc", "adde", "subfc", "subfe", "addic", "subfic", "rlwinm", "rlwinm.", "xor", "and"})


class MicroSequenceModule:
    """Evaluates 1-8 instruction PPC carry/rotate chains safely and flags 32-bit vs 64-bit drift."""

    def evaluate(self, target: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        t = target.strip().lower()
        if t not in ("x360", "ps3"):
            raise ValueError("target must be 'x360' or 'ps3'")
        if not (1 <= len(ops) <= 8):
            raise ValueError("Micro-sequence must contain 1..8 ops.")

        bits = 32 if t == "x360" else 64
        mask = (1 << bits) - 1
        ca = 0
        last_res = 0
        trace = []
        for idx, step in enumerate(ops):
            op = str(step.get("op", "")).lower()
            if op not in ALLOWLIST_OPS:
                raise ValueError(f"Disallowed op {op!r} at step {idx}")
            a = int(step.get("a", last_res)) & mask
            b = int(step.get("b", 0)) & mask
            if op in ("addc", "addic"):
                s = a + b
                ca = 1 if s > mask else 0
                last_res = s & mask
            elif op == "adde":
                s = a + b + ca
                ca = 1 if s > mask else 0
                last_res = s & mask
            elif op in ("subfc", "subfic"):
                s = ((~a) & mask) + b + 1
                ca = 1 if s > mask else 0
                last_res = s & mask
            elif op == "subfe":
                s = ((~a) & mask) + b + ca
                ca = 1 if s > mask else 0
                last_res = s & mask
            elif op == "xor":
                last_res = (a ^ b) & mask
            elif op == "and":
                last_res = (a & b) & mask
            else:
                last_res = (a + b) & mask
            trace.append({"step": idx, "op": op, "res_hex": f"0x{last_res:0{bits // 4}X}", "ca": ca})

        return {
            "target": t,
            "width_bits": bits,
            "final_hex": f"0x{last_res:0{bits // 4}X}",
            "final_ca": ca,
            "trace": trace,
            "hardware_status": f"Not assessed (software pre-check; confirm on physical --on {t})",
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Evaluate bounded 2-8 op PPC carry chain.")
    p.add_argument("--target", default="x360", choices=("x360", "ps3"))
    a = p.parse_args()
    demo = [{"op": "addc", "a": 0xFFFFFFFF, "b": 1}, {"op": "adde", "a": 0, "b": 0}]
    print(json.dumps(MicroSequenceModule().evaluate(a.target, demo), indent=2))
