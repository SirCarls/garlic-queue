"""Tests for garlic_queue.gpu_mem_oracle_tests (offline GPU/Memory checks, live mocked PS3/X360/compare, reports)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from garlic_queue import gpu_mem_oracle_tests as gmt  # noqa: E402
from garlic_queue.config import Settings  # noqa: E402


class GpuMemOracleTests(unittest.TestCase):
    def test_offline_gpu_tiling_formats_and_ops_table_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            runner = gmt.GpuMemSuiteRunner(s, suite_root=_ROOT)
            res = runner.run(mode="offline", pack="all")
            self.assertTrue(res["ok"], res["offline_checks"])
            self.assertTrue(all(c["ok"] for c in res["offline_checks"]))
            self.assertGreaterEqual(len(res["console_results"]), 15)
            self.assertTrue(all("Not assessed" in r["status"] for r in res["console_results"]))
            rep = Path(res["report_path"])
            self.assertTrue(rep.is_file())
            text = rep.read_text(encoding="utf-8")
            self.assertIn("offline_xenos_32x32_tiling", text)
            self.assertIn("offline_rsx_morton_2d", text)

    def test_live_compare_ps3_vs_x360_reports_match_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            calls: list[tuple[str, list[str]]] = []

            def fake_client(_settings, cmd, args, on=None, timeout=30):
                calls.append((on, list(args)))
                op = args[args.index("--op") + 1]
                if op == "vrsqrtefp":
                    return 0, json.dumps({"vd": "0x3F800001" if on == "ps3" else "0x3F800002"})
                return 0, json.dumps({"vd": "0x3F800000"})

            runner = gmt.GpuMemSuiteRunner(s, suite_root=_ROOT)
            res = runner.run(mode="compare", pack="gpu_shader_math", client_runner=fake_client)
            self.assertTrue(res["ok"])
            by_id = {r["case_id"]: r for r in res["console_results"]}
            self.assertEqual(by_id["gpu_vmaxfp_nan_signed_zero"]["status"], "MATCH")
            self.assertIn("DIFF", by_id["gpu_vrsqrtefp_normalize"]["status"])
            self.assertTrue(any(on == "ps3" for on, _ in calls))
            self.assertTrue(any(on == "x360" for on, _ in calls))

    def test_killswitch_blocks_runner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
                with self.assertRaises(Exception):
                    gmt.GpuMemSuiteRunner(s, suite_root=_ROOT).run(mode="offline", pack="all")


if __name__ == "__main__":
    unittest.main()
