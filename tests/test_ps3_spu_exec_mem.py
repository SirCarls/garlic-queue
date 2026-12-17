"""Unit tests for garlic_queue.ps3_spu_exec_mem."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps3_spu_exec_mem  # noqa: E402


class TestPs3SpuExecMem(unittest.TestCase):
    def test_scratch_buffer_be32_and_be64(self) -> None:
        buf = ps3_spu_exec_mem.make_scratch_buffer(256)
        self.assertEqual(len(buf), 256)
        ps3_spu_exec_mem.write_be32(buf, 0, 0x12345678)
        self.assertEqual(ps3_spu_exec_mem.read_be32(buf, 0), 0x12345678)

        ps3_spu_exec_mem.write_be64(buf, 8, 0x0102030405060708)
        self.assertEqual(ps3_spu_exec_mem.read_be64(buf, 8), 0x0102030405060708)

    def test_micro_sequence_carry_warning_and_cap(self) -> None:
        plan = ps3_spu_exec_mem.plan_micro_sequence(["addc", "adde"], target="ps3")
        self.assertTrue(plan["has_carry_or_cr0"])
        self.assertTrue(any("--on x360" in w for w in plan["warnings"]))

        with self.assertRaises(ValueError):
            ps3_spu_exec_mem.plan_micro_sequence(["nop"] * 9, target="ps3")


if __name__ == "__main__":
    unittest.main()
