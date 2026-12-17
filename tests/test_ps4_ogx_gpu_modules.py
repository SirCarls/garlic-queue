"""Unit tests for PS4 GCN (ps4_gcn_cmd_mod) and Original Xbox NV2A (ogx_nv2a_cmd_mod)."""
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
    "XENOSPM4", "R500DEC", "RSXCMD", "XENOSCMD", "NV2APB",
}
RESERVED_TOOLS = {
    "xenos_pm4_plan", "r500_compile_demo", "rsx_fifo_decode", "xenos_pm4_audit", "nv2a_pushbuf_decode",
}


def _load_isolated(path: Path):
    name = f"ps4_ogx_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestPs4AndOgxGpuModules(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.gcn = _load_isolated(MOD_DIR / "ps4_gcn_cmd_mod.py")
        cls.nv2a = _load_isolated(MOD_DIR / "ogx_nv2a_cmd_mod.py")

    def test_module_contracts_and_zero_clashes(self) -> None:
        seen_words: set[str] = set()
        seen_tools: set[str] = set()
        for mod in (self.gcn, self.nv2a):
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

            for tool in mod.TOOLS:
                tname = tool["name"]
                self.assertRegex(tname, TOOL_RE)
                self.assertNotIn(tname, RESERVED_TOOLS)
                self.assertNotIn(tname, seen_tools)
                seen_tools.add(tname)
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertLessEqual(len(json.dumps(tool)), 1500)

    def test_ps4_gcn_detects_tcl1_eqaa_htile_late_kill_and_gpu_ib_hazards(self) -> None:
        pm4: list[int] = []
        # Two dispatches without ACQUIRE_MEM + INDIRECT_BUFFER after compute
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x15, [1, 1, 1, 0x41], compute=True)
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x15, [1, 1, 1, 0x41], compute=True)
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x3F, [0x00400000, 0, 16])
        # EQAA decoupled coverage (4x=2) > anchor (2x=1), HTILE base set, late-kill + Z write
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x69, [0x201, (2 << 8) | (1 << 4) | 1])
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x69, [0x005, 0x00100000])
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x69, [0x2B0, 1 << 6])
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x69, [0x200, 1 << 2])
        pm4 += self.gcn.GcnPm4Auditor.encode_pkt3(0x2D, [3, 0])

        dec = self.gcn.call("ps4_gcn_pm4_audit", {"pm4": pm4})
        joined = " ".join(dec["hazards"])
        self.assertIn("TCL1/K$", joined)
        self.assertIn("GPU-written indirect buffer", joined)
        self.assertIn("DB_EQAA", joined)
        self.assertIn("DB_HTILE_DATA_BASE", joined)
        self.assertIn("late-kill depth write", joined)

    def test_nv2a_detects_pitch_combiner_mux_dotzw_and_unclosed_begin(self) -> None:
        pb: list[int] = []
        pb += self.nv2a.Nv2aPushbufferAuditor.encode_inc(0x020C, [(100 << 16) | 100])  # unaligned pitch
        pb += self.nv2a.Nv2aPushbufferAuditor.encode_inc(0x1E40, [0x00004C00])          # MUX enabled
        pb += self.nv2a.Nv2aPushbufferAuditor.encode_inc(0x1E70, [0x0A << 5])           # stage1 = DOT_ZW
        pb += self.nv2a.Nv2aPushbufferAuditor.encode_inc(0x17FC, [0x05])                # BEGIN without END

        dec = self.nv2a.call("nv2a_pushbuf_audit", {"pushbuf": pb})
        joined = " ".join(dec["hazards"])
        self.assertIn("64-byte aligned", joined)
        self.assertIn("MUX", joined)
        self.assertIn("DOT_ZW", joined)
        self.assertIn("Unclosed SET_BEGIN_END", joined)

    def test_killswitch_fail_closed(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
            for mod, tool, args in (
                (self.gcn, "ps4_gcn_quirks_queue", {"profile": "gcn_full"}),
                (self.nv2a, "nv2a_quirks_queue", {"profile": "nv2a_full"}),
            ):
                self.assertIsNotNone(mod.check(None))
                self.assertIsNone(mod.helper(None))
                with self.assertRaises(ValueError):
                    mod.call(tool, args)

    def test_standalone_selftests_pass(self) -> None:
        for fname in ("ps4_gcn_cmd_mod.py", "ogx_nv2a_cmd_mod.py"):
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
