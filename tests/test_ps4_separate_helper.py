"""Unit tests for `garlic_queue.ps4_separate_helper`."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_separate_helper  # noqa: E402


class TestPs4SeparateHelper(unittest.TestCase):
    def test_blocks_reserved_or_existing_llm_title_id(self) -> None:
        with self.assertRaises(ValueError):
            ps4_separate_helper.validate_separate_title_id("GARLIC009")
        with self.assertRaises(ValueError):
            ps4_separate_helper.validate_separate_title_id("CUSTOM001", existing_llm_title_ids=["custom001"])
        self.assertEqual(ps4_separate_helper.validate_separate_title_id("grlchlp01"), "GRLCHLP01")

    def test_stages_separate_helper_without_port_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            res = ps4_separate_helper.stage_separate_ps4_helper(
                root,
                title_id="GRLCHLP01",
                llm_port=8080,
                helper_port=8082,
            )
            self.assertTrue(res["ok"])
            manifest = json.loads(Path(res["manifest_path"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["title_id"], "GRLCHLP01")
            self.assertTrue(manifest["overwrite_protected"])
            self.assertEqual(manifest["fallback_status"], "Not assessed")
            self.assertTrue((Path(res["config"]["sce_sys_dir"]) / "param.sfo").is_file())


if __name__ == "__main__":
    unittest.main()
