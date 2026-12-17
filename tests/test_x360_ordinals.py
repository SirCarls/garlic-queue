"""Unit tests for garlic_queue.x360_ordinals."""
from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import x360_ordinals  # noqa: E402


class TestX360Ordinals(unittest.TestCase):
    def test_lookup_xboxkrnl_and_xam_ordinals(self) -> None:
        k = x360_ordinals.lookup_x360_ordinal("0x0059", module="xboxkrnl.exe")
        self.assertTrue(k["found"])
        self.assertEqual(k["symbol"], "KeDebugMonitorData")

        x = x360_ordinals.lookup_x360_ordinal("0x01F8", module="xam")
        self.assertTrue(x["found"])
        self.assertEqual(x["module"], "xam.xex")
        self.assertEqual(x["symbol"], "XamUserGetSigninInfo")

    def test_inspect_xex2_header(self) -> None:
        buf = bytearray(0x30)
        buf[0:4] = b"XEX2"
        struct.pack_into(">III", buf, 4, 0x00000001, 0x00000180, 2)
        struct.pack_into(">II", buf, 0x18, 0x00040006, 0x00000100)
        struct.pack_into(">II", buf, 0x20, 0x00010100, 0x00000001)

        s = x360_ordinals.inspect_xex_bytes(bytes(buf))
        self.assertEqual(s.magic, "XEX2")
        self.assertEqual(s.endian, "big")
        self.assertEqual(s.optional_header_count, 2)
        self.assertEqual(s.optional_header_keys_hex, ("0x00040006", "0x00010100"))

    def test_reject_invalid_xex_magic(self) -> None:
        with self.assertRaises(ValueError):
            x360_ordinals.inspect_xex_bytes(b"NOPE" + b"\x00" * 32)


if __name__ == "__main__":
    unittest.main()
