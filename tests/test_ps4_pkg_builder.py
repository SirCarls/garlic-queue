"""Unit tests for `garlic_queue.ps4_pkg_builder`."""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_pkg_builder  # noqa: E402


class TestPs4PkgBuilder(unittest.TestCase):
    def test_validate_title_id(self) -> None:
        self.assertEqual(ps4_pkg_builder.validate_title_id("grlc00001"), "GRLC00001")
        with self.assertRaises(ValueError):
            ps4_pkg_builder.validate_title_id("BAD_ID!")

    def test_rejects_colliding_ports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                ps4_pkg_builder.build_pkg_stage_plan(td, llm_port=8080, helper_port=8080, include_helper=True)

    def test_stage_custom_pkg_writes_manifest_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample_helper = root / "ps4_helper_8082.py"
            sample_helper.write_text("# stub helper\n", encoding="utf-8")

            res = ps4_pkg_builder.stage_custom_pkg(
                root,
                title_id="GRLC00001",
                app_title="Garlic PS4 Node",
                llm_port=8080,
                helper_port=8082,
                include_helper=True,
                extra_files=[sample_helper],
            )
            self.assertTrue(res["ok"])
            manifest = json.loads(Path(res["manifest_path"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["title_id"], "GRLC00001")
            self.assertEqual(manifest["arch"], "x86_64")
            self.assertEqual(manifest["helper_endpoint"]["port"], 8082)
            self.assertEqual(manifest["helper_endpoint"]["fallback_status"], "Not assessed")
            self.assertTrue((Path(res["plan"]["sce_sys_dir"]) / "param.sfo").is_file())
            self.assertTrue((Path(res["plan"]["stage_dir"]) / "ps4_helper_8082.py").is_file())

    def test_run_builder_hook_invokes_command(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "pkg_out"
            called: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs: object) -> types.SimpleNamespace:
                called.append(list(cmd))
                return types.SimpleNamespace(returncode=0, stdout="built", stderr="")

            res = ps4_pkg_builder.stage_custom_pkg(
                root,
                run_builder=True,
                verify_output_pkg=False,
                builder_bin="orbis-pub-cmd",
                out_dir=out,
                runner=fake_run,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(len(called), 1)
            self.assertEqual(called[0][0], "orbis-pub-cmd")


if __name__ == "__main__":
    unittest.main()
