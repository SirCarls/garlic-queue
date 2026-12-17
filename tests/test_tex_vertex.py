"""Unit tests for garlic_queue.tex_vertex."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import tex_vertex  # noqa: E402


class TestTexVertex(unittest.TestCase):
    def test_morton_and_xenos_tiled_offsets(self) -> None:
        m = tex_vertex.swizzle_address("nv2a", 1, 1, 8, 8, bpp=4)
        # x=1 -> bit0=1, y=1 -> bit1=1 => index 3 => byte offset 12
        self.assertEqual(m["texel_index"], 3)
        self.assertEqual(m["byte_offset"], 12)

        t = tex_vertex.swizzle_address("xenos", 33, 2, 128, 128, bpp=4)
        self.assertEqual(t["tile"]["tx"], 1)
        self.assertEqual(t["tile"]["ty"], 0)
        self.assertEqual(t["tile"]["lx"], 1)
        self.assertEqual(t["tile"]["ly"], 2)

    def test_dec3n_short2n_and_float16(self) -> None:
        d = tex_vertex.decode_dec3n(0)
        self.assertEqual(d["normalized"], {"x": 0.0, "y": 0.0, "z": 0.0, "w": 0.0})

        s2 = tex_vertex.decode_short2n(0x00007FFF)
        self.assertAlmostEqual(s2["normalized"]["x"], 1.0, places=5)
        self.assertEqual(s2["normalized"]["y"], 0.0)

        # 0x3C00 is 1.0 in IEEE-754 binary16
        f16 = tex_vertex.decode_float16_2(0x3C003C00)
        self.assertEqual(f16["floats"], [1.0, 1.0])

        c565 = tex_vertex.decode_rgb565(0xF800)
        self.assertEqual(c565["channels_8bit"]["r"], 255)
        self.assertEqual(c565["channels_8bit"]["g"], 0)
        self.assertEqual(c565["channels_8bit"]["b"], 0)


if __name__ == "__main__":
    unittest.main()
