"""Pre/Post-Edit No-Regress Diff Guard for Lifted C++ Rewrites (Catches Dropped volatile/MMIO/Offsets/Avoids)."""
from __future__ import annotations

import argparse
import json
import re
from typing import Any


_HEX_OFFSET_RE = re.compile(r"0x[0-9A-Fa-f]{2,8}")


class LiftedCppDiffGuard:
    """Prevents small local LLMs from silently stripping volatile, MMIO casts, or keep/avoid guardrails."""

    def check_rewrite(self, before_cpp: str, after_cpp: str, *, keep: list[str] | None = None, avoid: list[str] | None = None) -> dict[str, Any]:
        warnings: list[str] = []
        if "volatile" in before_cpp and "volatile" not in after_cpp:
            warnings.append("REGRESSION: dropped `volatile` qualifier (unsafe for MMIO/hardware registers).")
        before_hex = set(_HEX_OFFSET_RE.findall(before_cpp))
        after_hex = set(_HEX_OFFSET_RE.findall(after_cpp))
        dropped_hex = sorted(before_hex - after_hex)
        if dropped_hex:
            warnings.append(f"CHECK: hex constants/offsets removed in rewrite: {dropped_hex[:8]}")
        for k in (keep or []):
            if k.lower() not in after_cpp.lower():
                warnings.append(f"KEEP_MISSING: required token/rule not present: {k}")
        for a in (avoid or []):
            if a.lower() in after_cpp.lower():
                warnings.append(f"AVOID_VIOLATED: forbidden token/pattern appeared: {a}")
        return {"ok": len(warnings) == 0, "warnings": warnings}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Check lifted C++ rewrites for dropped volatile/MMIO/keep/avoid.")
    p.parse_args()
    g = LiftedCppDiffGuard()
    print(json.dumps(g.check_rewrite("volatile uint32_t* r = (volatile uint32_t*)0x82001000;", "uint32_t* r = (uint32_t*)0x82001000;"), indent=2))
