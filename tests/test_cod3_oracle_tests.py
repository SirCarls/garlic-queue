"""Tests for garlic_queue.cod3_oracle_tests (no-LLM CoD3 PS3 & Xbox 360 oracle packs)."""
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

from garlic_queue import cli, cod3_oracle_tests as c3  # noqa: E402
from garlic_queue.config import Settings  # noqa: E402


class Cod3OracleTests(unittest.TestCase):
    def test_offline_cod3_prechecks_and_ops_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            res = c3.Cod3OracleSuiteRunner(s, suite_root=_ROOT).run(mode="offline", pack="all")
            self.assertTrue(res["ok"], res["offline_checks"])
            self.assertTrue(all(c["ok"] for c in res["offline_checks"]))
            self.assertGreaterEqual(len(res["console_results"]), 30)
            rep = Path(res["report_path"])
            self.assertTrue(rep.is_file())
            text = rep.read_text(encoding="utf-8")
            self.assertIn("LLM Required:** `No (deterministic)`", text)
            self.assertIn("offline_cod3_ops_table_coverage", text)

    def test_live_x360_mem_cache_and_stvewx128_exact_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))

            def fake_x360(_settings, _cmd, args, on=None, timeout=30):
                self.assertEqual(on, "x360")
                op = args[args.index("--op") + 1]
                buf = bytearray(range(256))
                if op == "lwbrx":
                    return 0, json.dumps({"rd": "0x0000000077665544"})
                if op == "lhbrx":
                    return 0, json.dumps({"rd": "0x0000000000003322"})
                if op == "stwbrx":
                    buf[8:12] = bytes.fromhex("78563412")
                    return 0, json.dumps({"mem": buf.hex()})
                if op == "dcbz":
                    buf[0:128] = b"\x00" * 128
                    return 0, json.dumps({"mem": buf.hex()})
                if op == "dcbz128":
                    buf[0:128] = b"\x00" * 128
                    return 0, json.dumps({"mem": buf.hex()})
                if op == "lvlx128":
                    return 0, json.dumps({"vd": "0708090a0b0c0d0e0f00000000000000"})
                if op == "lvrx128":
                    return 0, json.dumps({"vd": "00000000000000000000010203040506"})
                if op == "stvewx128":
                    buf[4:8] = bytes.fromhex("55667788")
                    return 0, json.dumps({"mem": buf.hex()})
                return 0, json.dumps({})

            res = c3.Cod3OracleSuiteRunner(s, suite_root=_ROOT).run(
                mode="x360", pack="cod3_mem_endian_cache", client_runner=fake_x360
            )
            self.assertTrue(res["ok"], res["console_results"])
            self.assertTrue(all(r["status"] == "PASS" for r in res["console_results"]))

    def test_compare_32bit_x360_vs_64bit_ps3_and_mismatch_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))

            def fake_compare(_settings, _cmd, args, on=None, timeout=30):
                op = args[args.index("--op") + 1]
                if op == "add.":
                    return 0, json.dumps({
                        "rd": "0x0000000080000000",
                        "cr": "0x80000000" if on == "x360" else "0x40000000",
                    })
                if op == "and.":
                    return 0, json.dumps({
                        "rd": "0x0000000180000000",
                        "cr": "0x80000000" if on == "x360" else "0x40000000",
                    })
                if op == "rlwinm.":
                    return 0, json.dumps({
                        "rd": "0x0000000080000000",
                        "cr": "0x80000000" if on == "x360" else "0x40000000",
                    })
                if op == "addc.":
                    return 0, json.dumps({
                        "rd": "0x0000000100000000",
                        "xer": "0x20000000" if on == "x360" else "0x00000000",
                    })
                if op == "subfc.":
                    return 0, json.dumps({"rd": "0x0000000000000000", "xer": "0x20000000", "cr": "0x20000000"})
                if op in ("sraw.", "srad."):
                    return 0, json.dumps({"rd": "0xffffffffffffffff", "xer": "0x20000000"})
                return 0, json.dumps({})

            res = c3.Cod3OracleSuiteRunner(s, suite_root=_ROOT).run(
                mode="compare", pack="cod3_32bit_cr_carry", client_runner=fake_compare
            )
            self.assertTrue(res["ok"])
            by_id = {r["case_id"]: r for r in res["console_results"]}
            self.assertEqual(by_id["cod3_add_dot_32bit_cr0"]["status"], "EXPECTED_DIFF (32b/est)")
            self.assertEqual(by_id["cod3_addc_dot_32bit_carry"]["status"], "EXPECTED_DIFF (32b/est)")
            self.assertEqual(by_id["cod3_sraw_dot_full_shift_carry"]["status"], "MATCH")

            # Now verify MISMATCH detection on bad fsel reply
            def bad_fsel(_settings, _cmd, args, on=None, timeout=30):
                return 0, json.dumps({"fd": "0x0000000000000000"})

            bad_res = c3.Cod3OracleSuiteRunner(s, suite_root=_ROOT).run(
                mode="x360", pack="cod3_fpu_nan_fpscr", client_runner=bad_fsel
            )
            self.assertFalse(bad_res["ok"])
            self.assertTrue(any(r["status"] == "MISMATCH" for r in bad_res["console_results"]))

    def test_killswitch_and_cli_offline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s = Settings(data_dir=str(Path(td) / "data"))
            with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
                with self.assertRaises(Exception):
                    c3.Cod3OracleSuiteRunner(s, suite_root=_ROOT).run(mode="offline", pack="all")

        rc = cli.main(["cod3-oracle", "--mode", "offline", "--pack", "cod3_32bit_cr_carry"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
