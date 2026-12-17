"""Tests for garlic_queue.cod3_overnight_oracle (hands-off overnight CoD3 soak)."""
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

from garlic_queue import cli, cod3_overnight_oracle as ov  # noqa: E402
from garlic_queue.config import Settings  # noqa: E402


class Cod3OvernightOracleTests(unittest.TestCase):
    def test_offline_overnight_soak_checkpoints_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            res = ov.Cod3OvernightRunner(s, suite_root=_ROOT).run(
                mode="offline", hours=0.0, loops=2, cases_per_cycle=50, retry_sleep=0.0
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["stats"]["cycles_done"], 2)
            self.assertEqual(res["stats"]["total_cases"], 100)
            self.assertEqual(res["stats"]["stopped_by"], "loops_complete")
            self.assertTrue(Path(res["summary_path"]).is_file())
            self.assertTrue(Path(res["progress_path"]).is_file())
            lines = Path(res["jsonl_path"]).read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 100)

    def test_live_compare_and_console_error_resilience(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            calls = {"n": 0}

            def flaky_runner(_settings, _cmd, args, on=None, timeout=30):
                calls["n"] += 1
                if calls["n"] == 1:
                    return 1, "temporary timeout"
                op = args[args.index("--op") + 1]
                operands = json.loads(args[args.index("--operands") + 1])
                if op == "fsel":
                    fa = int(operands["fa"], 16)
                    fc = int(operands["fc"], 16)
                    fb = int(operands["fb"], 16)
                    from garlic_queue.cod3_oracle_tests import _eval_fsel
                    return 0, json.dumps({"fd": f"0x{_eval_fsel(fa, fc, fb):016x}"})
                if op == "add.":
                    ra, rb = int(operands["ra"], 16), int(operands["rb"], 16)
                    cr32 = ov._expected_32bit_add_cr0(ra, rb)
                    return 0, json.dumps({"rd": "0x0", "cr": f"0x{cr32:08x}" if on == "x360" else "0x40000000"})
                if op == "addc.":
                    ra, rb = int(operands["ra"], 16), int(operands["rb"], 16)
                    ca32 = ov._expected_32bit_addc_ca(ra, rb)
                    return 0, json.dumps({"rd": "0x0", "xer": f"0x{ca32:08x}" if on == "x360" else "0x0"})
                return 0, json.dumps({"vd": "0" * 32, "fd": "0x0", "rd": "0x0", "cr": "0x0", "xer": "0x0"})

            res = ov.Cod3OvernightRunner(s, suite_root=_ROOT).run(
                mode="compare", hours=0.0, loops=1, cases_per_cycle=25, retry_sleep=0.0, client_runner=flaky_runner
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["stats"]["console_errors"], 1)
            self.assertEqual(res["stats"]["mismatches"], 0)
            self.assertEqual(res["stats"]["total_cases"], 25)

    def test_killswitch_and_cli_offline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
                with self.assertRaises(Exception):
                    ov.Cod3OvernightRunner(s, suite_root=_ROOT).run(mode="offline", loops=1)

        rc = cli.main(["cod3-overnight", "--mode", "offline", "--hours", "0", "--loops", "1", "--cases-per-cycle", "10"])
        self.assertEqual(rc, 0)

    def test_multiple_stop_and_resume_cycles_preserve_progress(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            runner = ov.Cod3OvernightRunner(s, suite_root=_ROOT)
            # Run 1 of 4 loops
            r1 = runner.run(mode="offline", hours=0.0, loops=1, cases_per_cycle=20, retry_sleep=0.0)
            rdir = Path(r1["run_dir"])
            self.assertEqual(r1["stats"]["cycles_done"], 1)
            self.assertEqual(r1["stats"]["total_cases"], 20)
            self.assertEqual(r1["stats"]["resume_count"], 0)

            # Simulate STOP then resume for 2 more loops (total 3 of 4)
            (rdir / "STOP").write_text("stop\n", encoding="utf-8")
            r2 = runner.run(mode="offline", hours=0.0, loops=3, cases_per_cycle=20, retry_sleep=0.0, resume_dir=rdir)
            self.assertEqual(r2["stats"]["cycles_done"], 3)
            self.assertEqual(r2["stats"]["total_cases"], 60)
            self.assertEqual(r2["stats"]["resume_count"], 1)

            # Resume a second time to finish 4 of 4 (100%)
            r3 = runner.run(mode="offline", hours=0.0, loops=4, cases_per_cycle=20, retry_sleep=0.0, resume_dir=rdir)
            self.assertEqual(r3["stats"]["cycles_done"], 4)
            self.assertEqual(r3["stats"]["total_cases"], 80)
            self.assertEqual(r3["stats"]["resume_count"], 2)
            self.assertEqual(r3["stats"]["progress_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()
