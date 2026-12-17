"""Unit tests for garlic_queue.rexglue_manifest."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import rexglue_manifest  # noqa: E402


class TestRexGlueManifest(unittest.TestCase):
    def test_parse_manifest_and_names_table(self) -> None:
        toml_txt = """
        projectName = "sample_game"
        filePath = "default.xex"
        outDirectoryPath = "generated/sample"

        [names]
        0x82001000 = "InitWorld"
        bad-key = "123invalid"
        """
        s = rexglue_manifest.parse_rexglue_manifest_text(toml_txt, source_path="rexglue.toml")
        self.assertTrue(s.exists)
        self.assertEqual(s.project_name, "sample_game")
        self.assertEqual(s.xex_file, "default.xex")
        self.assertEqual(s.out_dir, "generated/sample")
        self.assertEqual(s.names_count, 1)
        self.assertEqual(s.invalid_name_entries, ('bad-key = 123invalid',))

    def test_missing_manifest_file_is_handled_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = rexglue_manifest.inspect_rexglue_manifest_file(Path(td) / "missing.toml")
            self.assertFalse(s.exists)
            self.assertTrue(any("not found" in n for n in s.notes))

    def test_codegen_checklist_flags(self) -> None:
        chk = rexglue_manifest.codegen_checklist(has_dlls=True, uses_setjmp=True)
        self.assertTrue(any("BinaryView" in c for c in chk["checks"]))
        self.assertTrue(any("alignas(16)" in c for c in chk["checks"]))


if __name__ == "__main__":
    unittest.main()
