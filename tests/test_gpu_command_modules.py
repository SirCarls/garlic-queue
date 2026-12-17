"""Unit tests for PS3 RSX (ps3_rsx_cmd_mod) and Xbox 360 Xenos (x360_xenos_cmd_mod) GPU modules."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
MOD_DIR = (
    ROOT / "garlic_queue" / "extended_modules"
    if (ROOT / "garlic_queue" / "extended_modules").is_dir()
    else ROOT / "modules"
)

WORD_RE = re.compile(r"[A-Z][A-Z0-9_]{1,15}")
TOOL_RE = re.compile(r"[a-z][a-z0-9_]{1,47}")

RESERVED_WORDS = {
    "WIKI_LOOKUP", "ORACLE_EXEC", "CALC", "LOGIC",
    "XENOSPM4", "R500DEC", "BITSTRUCT", "QFIXED", "PS3NID", "PS2PKT", "PPCIDIOM", "TSVPLAN",
}
RESERVED_TOOLS = {
    "xenos_pm4_plan", "r500_compile_demo", "calc", "logic", "oracle_exec", "oracle_status",
}


def _load_isolated(path: Path):
    name = f"gpu_mod_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestGpuCommandModules(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rsx = _load_isolated(MOD_DIR / "ps3_rsx_cmd_mod.py")
        cls.xenos = _load_isolated(MOD_DIR / "x360_xenos_cmd_mod.py")

    def test_module_contracts_and_zero_clashes(self) -> None:
        seen_words: set[str] = set()
        seen_tools: set[str] = set()
        for mod in (self.rsx, self.xenos):
            self.assertIsNone(mod.check(None))
            self.assertTrue(1 <= len(mod.NAME.strip()) <= 40)
            self.assertLessEqual(len(mod.ABOUT), 200)
            self.assertNotIn("\n", mod.ABOUT)

            h = mod.helper(None)
            self.assertIsNotNone(h)
            self.assertRegex(h.word, WORD_RE)
            self.assertNotIn(h.word, RESERVED_WORDS)
            self.assertNotIn(h.word, seen_words)
            seen_words.add(h.word)
            self.assertLessEqual(len(h.describe()), 400)
            self.assertLessEqual(len(h.prompt()), 800)
            self.assertTrue(0 <= h.rounds <= 20)

            for tool in mod.TOOLS:
                tname = tool["name"]
                self.assertRegex(tname, TOOL_RE)
                self.assertNotIn(tname, RESERVED_TOOLS)
                self.assertNotIn(tname, seen_tools)
                seen_tools.add(tname)
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertLessEqual(len(json.dumps(tool)), 1500)

    def test_rsx_fifo_hazard_detection_and_oracle_queue(self) -> None:
        bad_fifo: list[int] = []
        bad_fifo += self.rsx.RsxFifoDecoder.encode_inc(0x1814, [(2 << 24) | 0])
        bad_fifo += self.rsx.RsxFifoDecoder.encode_inc(0x1D70, [1])
        bad_fifo += self.rsx.RsxFifoDecoder.encode_inc(0x1808, [0x05])

        dec = self.rsx.call("rsx_fifo_decode", {"fifo": bad_fifo})
        joined = " ".join(dec["hazards"])
        self.assertIn("outside SET_BEGIN_END", joined)
        self.assertIn("SET_SEMAPHORE_OFFSET", joined)
        self.assertIn("Unclosed SET_BEGIN_END", joined)

        q = self.rsx.call("rsx_oracle_queue", {"profile": "rsx_full"})
        self.assertEqual(q["queue_task_spec"]["consoles"], ["ps3"])
        for line in q["oracle_batch_jsonl"].strip().splitlines():
            row = json.loads(line)
            self.assertIn("op", row)
            self.assertIn("operands", row)
            self.assertFalse(row["op"].endswith("128"), "PS3 queue must never emit X360-only VMX128 ops")

    def test_xenos_edram_collision_bounds_and_oracle_queue(self) -> None:
        bad_pm4: list[int] = []
        bad_pm4 += self.xenos.XenosPm4Auditor.encode_type0(0x2001, [0x00000000, 0x00010000])
        bad_pm4 += self.xenos.XenosPm4Auditor.encode_type3(0x3F, [0x10000002, 16])
        bad_pm4 += self.xenos.XenosPm4Auditor.encode_type3(0x22, [0, 0x04, 0])

        dec = self.xenos.call("xenos_pm4_audit", {"pm4": bad_pm4})
        joined = " ".join(dec["hazards"])
        self.assertIn("eDRAM collision", joined)
        self.assertIn("unaligned IB", joined)
        self.assertIn("num_indices == 0", joined)

        q = self.xenos.call("xenos_oracle_queue", {"profile": "xenos_full", "compare_ps3": True})
        self.assertEqual(q["queue_task_spec"]["consoles"], ["ps3", "x360"])
        self.assertLessEqual(q["exec_mem_count"], 150)
        for t in q["queue_task_spec"]["tests"]:
            if t["op"].endswith("128") or t["op"] in ("lwbrx", "lhbrx", "stwbrx", "dcbz", "dcbz128", "addc"):
                self.assertEqual(t["on"], "x360")

    def test_killswitch_fail_closed(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
            for mod, tool, args in (
                (self.rsx, "rsx_oracle_queue", {"profile": "rsx_full"}),
                (self.xenos, "xenos_oracle_queue", {"profile": "xenos_full"}),
            ):
                self.assertIsNotNone(mod.check(None))
                self.assertIsNone(mod.helper(None))
                with self.assertRaises(ValueError):
                    mod.call(tool, args)

    def test_standalone_selftests_pass(self) -> None:
        for fname in ("ps3_rsx_cmd_mod.py", "x360_xenos_cmd_mod.py"):
            proc = subprocess.run(
                [sys.executable, "-I", str(MOD_DIR / fname), "--self-test"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("SELFTEST_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
