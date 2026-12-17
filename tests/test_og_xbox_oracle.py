"""Unit tests for garlic_queue.og_xbox_oracle."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import og_xbox_oracle  # noqa: E402


class TestOgXboxOracle(unittest.TestCase):
    def test_eval_add_and_f32_bits(self) -> None:
        out = og_xbox_oracle.eval_og_xbox_math("add", 1.5, 2.5, cw_hex="0x027F")
        self.assertEqual(out["target"], "xbox")
        self.assertEqual(out["arch"], "x86_32_p3")
        self.assertEqual(out["endian"], "little")
        self.assertEqual(out["result_f64"], 4.0)
        self.assertEqual(out["result_hex"], "0x40800000")

    def test_div_by_zero_raises(self) -> None:
        with self.assertRaises(ZeroDivisionError):
            og_xbox_oracle.eval_og_xbox_math("div", 1.0, 0.0)

    def test_invalid_op_raises(self) -> None:
        with self.assertRaises(ValueError):
            og_xbox_oracle.eval_og_xbox_math("bogus_op", 1.0)


if __name__ == "__main__":
    unittest.main()
