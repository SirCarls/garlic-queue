"""Unit tests for PS4 PKG builder path collisions, timeout bounds, and SFO check."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_pkg_builder  # noqa: E402


class TestPs4PkgBuilderV6(unittest.TestCase):
    def test_rejects_non_positive_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                ps4_pkg_builder.stage_custom_pkg(td, builder_timeout_seconds=0)
            with self.assertRaises(ValueError):
                ps4_pkg_builder.stage_custom_pkg(td, builder_timeout_seconds=-5.0)

    def test_rejects_file_colliding_with_out_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            file_as_dir = root / "pkg_out"
            file_as_dir.write_text("not a dir", encoding="utf-8")
            with self.assertRaises(NotADirectoryError):
                ps4_pkg_builder.stage_custom_pkg(root, out_dir=file_as_dir)

    def test_require_param_sfo_in_gp4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty_dir = Path(td) / "empty_stage"
            empty_dir.mkdir()
            with self.assertRaises(FileNotFoundError):
                ps4_pkg_builder.generate_gp4_xml(empty_dir, title_id="GRLCHLP01", require_param_sfo=True)


if __name__ == "__main__":
    unittest.main()
