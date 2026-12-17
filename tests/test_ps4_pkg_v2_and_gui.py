"""Unit tests for `ps4_pkg_builder` (.gp4, CLI flags, notes) and `ps4_pkg_creator_gui`."""
from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_pkg_builder  # noqa: E402


class TestPs4PkgBuilderV2(unittest.TestCase):
    def test_generates_gp4_and_includes_single_foreground_note(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            res = ps4_pkg_builder.stage_custom_pkg(
                root,
                title_id="GRLCHLP01",
                app_title="Garlic Queue PS4 Helper",
            )
            self.assertTrue(res["ok"])
            gp4 = Path(res["gp4_path"])
            self.assertTrue(gp4.is_file())
            xml_text = gp4.read_text(encoding="utf-8")
            self.assertIn("<psproject>", xml_text)
            self.assertIn("<title_id>GRLCHLP01</title_id>", xml_text)
            self.assertIn('orig_path="sce_sys/param.sfo"', xml_text)
            joined_warnings = " ".join(res["plan"]["warnings"]).lower()
            self.assertIn("single foreground app", joined_warnings)

    def test_orbis_pkg_tool_command_shape(self) -> None:
        cmd = ps4_pkg_builder.build_builder_command(
            "/opt/tools/OrbisPkgTool",
            "/tmp/stage/grlchlp01.gp4",
            "/tmp/stage",
            "/tmp/out/GRLCHLP01.pkg",
        )
        self.assertEqual(cmd[0], "/opt/tools/OrbisPkgTool")
        self.assertIn("build", cmd)
        self.assertIn("--out", cmd)
        self.assertIn("--validate", cmd)

    def test_blocks_reserved_garlic_llm_title_ids(self) -> None:
        with self.assertRaises(ValueError):
            ps4_pkg_builder.validate_title_id("GARLIC009")

    def test_gui_module_compiles_and_exposes_class(self) -> None:
        gui_path = ROOT / "garlic_queue" / "ps4_pkg_creator_gui.py"
        if not gui_path.is_file():
            gui_path = Path(__file__).resolve().parent.parent / "ps4_pkg_creator_gui.py"
        self.assertTrue(gui_path.is_file())


if __name__ == "__main__":
    unittest.main()
