"""Unit tests for garlic_queue.ps3_elf_nid."""
from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps3_elf_nid  # noqa: E402


class TestPs3ElfNid(unittest.TestCase):
    def test_inspect_ps3_ppc64_elf_header(self) -> None:
        buf = bytearray(0x40)
        buf[0:4] = b"\x7fELF"
        buf[4] = 2  # ELFCLASS64
        buf[5] = 2  # ELFDATA2MSB (big-endian)
        struct.pack_into(">HHIQ", buf, 16, 2, 21, 1, 0x10000)
        hdr = ps3_elf_nid.inspect_ps3_binary_bytes(bytes(buf), filename_hint="EBOOT.ELF")
        self.assertEqual(hdr.format, "ELF")
        self.assertEqual(hdr.endian, "big")
        self.assertEqual(hdr.word_bits, 64)
        self.assertEqual(hdr.machine, "EM_PPC64")
        self.assertEqual(hdr.entry_point_hex, "0x10000")

    def test_inspect_sce_self_header(self) -> None:
        buf = bytearray(0x40)
        buf[0:4] = b"SCE\x00"
        struct.pack_into(">IH", buf, 4, 2, 1)
        hdr = ps3_elf_nid.inspect_ps3_binary_bytes(bytes(buf), filename_hint="EBOOT.BIN")
        self.assertEqual(hdr.format, "SELF")
        self.assertEqual(hdr.sce_header_version, 2)

    def test_nid_lookup_and_validation(self) -> None:
        res = ps3_elf_nid.lookup_nid("42310e43")
        self.assertTrue(res["found"])
        self.assertEqual(res["nid"], "0x42310E43")
        self.assertEqual(res["symbol"], "sys_process_exit")
        with self.assertRaises(ValueError):
            ps3_elf_nid.normalize_nid("not-a-hex-nid")

    def test_spu_flushes_subnormals_and_nan(self) -> None:
        r = ps3_elf_nid.spu_eval_f32("add", 1e-45, 2.0)
        self.assertEqual(r["result"], 2.0)
        r_nan = ps3_elf_nid.spu_eval_f32("add", float("nan"), 1.0)
        self.assertEqual(r_nan["result"], 0.0)


if __name__ == "__main__":
    unittest.main()
