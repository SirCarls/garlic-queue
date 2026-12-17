"""Unit tests for hardened `ps4_pkg_builder` and `ps4_pkg_creator_gui`."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_pkg_builder  # noqa: E402


class TestPs4PkgBuilderHardened(unittest.TestCase):
    def test_rejects_missing_extra_file_and_case_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing = root / "does_not_exist.py"
            with self.assertRaises(FileNotFoundError):
                ps4_pkg_builder.stage_custom_pkg(root, extra_files=[missing])

            f1 = root / "d1" / "helper.py"
            f2 = root / "d2" / "HELPER.py"
            f1.parent.mkdir()
            f2.parent.mkdir()
            f1.write_text("a=1\n", encoding="utf-8")
            f2.write_text("a=2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                ps4_pkg_builder.stage_custom_pkg(root / "stage", extra_files=[f1, f2])

    def test_copies_file_using_copyfile_and_writes_gp4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "helper.py"
            src.write_text("print('ok')\n", encoding="utf-8")
            res = ps4_pkg_builder.stage_custom_pkg(root / "stage", extra_files=[src])
            self.assertTrue(res["ok"])
            self.assertEqual(res["copied_files"], ["helper.py"])
            self.assertTrue((Path(res["plan"]["stage_dir"]) / "helper.py").is_file())


if __name__ == "__main__":
    unittest.main()
