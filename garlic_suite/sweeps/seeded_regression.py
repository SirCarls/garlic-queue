"""Deterministic 8-Case Seeded Regression Sweep with Baseline Save & Drift Comparison."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from garlic_suite.crypto_math.algorithms import CryptoMathSuite
from garlic_suite.hardware.cpu_rounding import CpuRoundingEngine
from garlic_suite.hardware.memory_helpers import MemoryConverter


class SeededRegressionSuite:
    """Runs fast deterministic cross-architecture math/memory/crypto regression checks."""

    def run(self) -> dict[str, Any]:
        eng = CpuRoundingEngine()
        mc = MemoryConverter()
        cm = CryptoMathSuite()

        cases = {
            "case_01_spu_subnormal_ftz": eng.spu_ftz_rtz_mul_add(1e-42, 2.0, 0.0)["result_hex"],
            "case_02_f2i_nan_divergence": eng.compare_f2i_saturation(float("nan")),
            "case_03_f2i_overflow_divergence": eng.compare_f2i_saturation(3.0e9),
            "case_04_morton_nonsquare_16x8": mc.morton_2d_safe(15, 7, 16, 8),
            "case_05_xenos_tiled_12_9_256_4": mc.xenos_tiled_offset_2d(12, 9, 256, 4),
            "case_06_hendec3n_0x1FF003FF": [round(v, 6) for v in mc.decode_hendec3n(0x1FF003FF)],
            "case_07_guest32_rebase": mc.guest32_to_host64(0x82001000, 0x100000000)["host_u64"],
            "case_08_magic_div_10": cm.solve_magic_unsigned_div32(0xCCCCCCCD, 3)["estimated_divisor"],
        }
        return {"suite": "seeded_regression_v2", "case_count": len(cases), "cases": cases}

    def save_baseline(self, path: str | Path) -> dict[str, Any]:
        rep = self.run()
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, p)
        return rep

    def compare_baseline(self, path: str | Path) -> dict[str, Any]:
        p = Path(path)
        if not p.is_file():
            return {"ok": False, "error": f"baseline_missing:{p}"}
        expected = json.loads(p.read_text(encoding="utf-8"))
        actual = self.run()
        diffs = []
        for k, v in expected.get("cases", {}).items():
            if actual["cases"].get(k) != v:
                diffs.append({"case": k, "expected": v, "actual": actual["cases"].get(k)})
        return {"ok": len(diffs) == 0, "checked": len(actual["cases"]), "diffs": diffs}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic seeded regression sweep.")
    parser.add_argument("--save-baseline", default="")
    parser.add_argument("--compare-baseline", default="")
    args = parser.parse_args(argv)
    sr = SeededRegressionSuite()
    if args.save_baseline:
        print(json.dumps(sr.save_baseline(args.save_baseline), indent=2))
    elif args.compare_baseline:
        res = sr.compare_baseline(args.compare_baseline)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    else:
        print(json.dumps(sr.run(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
