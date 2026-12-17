"""Unit tests for garlic_queue.ps3_spu_oracle."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps3_spu_oracle  # noqa: E402


class TestPs3SpuOracle(unittest.TestCase):
    def test_spu_fma_and_flush_to_zero(self) -> None:
        # Cell SPU fma rt, ra, rb, rc computes (a * b) + c with subnormal FTZ -> +0.0.
        res = ps3_spu_oracle.eval_spu_lanes("fma", [2.0, 1e-42], [3.0, 2.0], [4.0, 5.0])
        self.assertEqual(len(res.lanes), 2)
        self.assertEqual(res.lanes[0]["result"], 10.0)  # 2.0 * 3.0 + 4.0
        self.assertEqual(res.lanes[1]["a_hex"], "0x00000000")  # Subnormal flushes to +0.0
        self.assertEqual(res.lanes[1]["result"], 5.0)   # 0.0 * 2.0 + 5.0 = 5.0
        res_sub_b = ps3_spu_oracle.eval_spu_lanes("fma", [2.0], [1e-42], [4.0])
        self.assertEqual(res_sub_b.lanes[0]["b_hex"], "0x00000000")
        self.assertEqual(res_sub_b.lanes[0]["result"], 4.0)
        # Exponent 0xFF has no IEEE NaN on SPU; it saturates/maps to +Smax (0x7FFFFFFF).
        res_smax = ps3_spu_oracle.eval_spu_lanes("fa", [float("nan")], [0.0])
        self.assertEqual(res_smax.lanes[0]["a_hex"], "0x7FFFFFFF")

    def test_snippet_plan_flags_x360_carry(self) -> None:
        plan = ps3_spu_oracle.build_snippet_plan(["addc r3, r4, r5", "adde r6, r7, r8"], target="x360")
        self.assertEqual(plan["instruction_count"], 2)
        self.assertTrue(plan["carry_or_cr0_sensitive"])
        self.assertTrue(any("--on x360" in n for n in plan["notes"]))

    def test_snippet_length_cap_enforced(self) -> None:
        with self.assertRaises(ValueError):
            ps3_spu_oracle.build_snippet_plan(["nop"] * 9, target="x360")


if __name__ == "__main__":
    unittest.main()
