"""Unit tests for garlic_queue.rexglue_helper."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import rexglue_helper  # noqa: E402


class TestRexGlueHelper(unittest.TestCase):
    def test_platform_backend_defaults(self) -> None:
        self.assertIn("D3D12", rexglue_helper.recommended_backend_for_platform("windows"))
        self.assertIn("Vulkan", rexglue_helper.recommended_backend_for_platform("linux"))

    def test_inspect_workspace_and_toolchain_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "CMakeLists.txt").write_text("# test\n", encoding="utf-8")
            (p / "rexglue.cmake").write_text("# test\n", encoding="utf-8")
            rep = rexglue_helper.inspect_rexglue_workspace(
                p, os_name="linux", compiler_name="clang", compiler_major=18, is_64bit=True
            )
            self.assertEqual(rep.cpp_standard, "C++23")
            self.assertIn("CMakeLists.txt", rep.found_files)
            self.assertEqual(rep.missing_or_notes, ())

            old_clang = rexglue_helper.inspect_rexglue_workspace(
                p, os_name="linux", compiler_name="clang", compiler_major=17, is_64bit=True
            )
            self.assertTrue(any("Clang 18+" in n for n in old_clang.missing_or_notes))

    def test_audit_hook_snippet_flags_pitfalls(self) -> None:
        snip = """
        REX_HOOK_RAW(sub_82001000) {
            rex::CallFrame frame(ctx);
            float v = std::sin(1.0f);
            (void)v;
        }
        """
        res = rexglue_helper.audit_hook_snippet(snip)
        self.assertEqual(res["hooks_found"], ["sub_82001000"])
        self.assertEqual(res["hook_count"], 1)
        self.assertTrue(any("CallFrame" in w for w in res["warnings"]))
        self.assertTrue(any("std::" in w for w in res["warnings"]))


if __name__ == "__main__":
    unittest.main()
