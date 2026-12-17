"""Unit tests for PS4 PKG creator edge cases (passcode validation, binary SFO check, symlinks)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_pkg_builder  # noqa: E402


class TestPs4PkgBuilderV4EdgeCases(unittest.TestCase):
    def test_rejects_invalid_passcode(self) -> None:
        with self.assertRaises(ValueError):
            ps4_pkg_builder.normalize_passcode("ZZZZ_NOT_HEX")
        self.assertEqual(
            ps4_pkg_builder.normalize_passcode("a1b2c3d4" * 4),
            "A1B2C3D4" * 4,
        )

    def test_require_binary_sfo_detects_psf_magic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # First staging creates a text placeholder, so require_binary_sfo=True should fail
            with self.assertRaises(ValueError):
                ps4_pkg_builder.stage_custom_pkg(root, title_id="GRLCHLP01", require_binary_sfo=True)

            # Replacing sce_sys/param.sfo with a real \x00PSF header passes require_binary_sfo=True
            sfo = root / "ps4_pkg_grlchlp01" / "sce_sys" / "param.sfo"
            sfo.write_bytes(b"\x00PSF\x01\x01\x00\x00")
            res = ps4_pkg_builder.stage_custom_pkg(root, title_id="GRLCHLP01", require_binary_sfo=True)
            self.assertTrue(res["ok"])
            self.assertTrue(res["binary_sfo_present"])

    def test_rejects_symlink_extra_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "real.py"
            target.write_text("x=1\n", encoding="utf-8")
            link = root / "link.py"
            os.symlink(target, link)
            with self.assertRaises(ValueError):
                ps4_pkg_builder.stage_custom_pkg(root, extra_files=[link])


if __name__ == "__main__":
    unittest.main()
