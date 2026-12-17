"""Unit tests for PS2 GS/GIF (ps2_gs_cmd_mod) and PS5 RDNA2/AGC (ps5_agc_cmd_mod)."""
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
    "PS2PKT", "RSXCMD", "XENOSCMD", "GCNCMD", "NV2ACMD",
}
RESERVED_TOOLS = {
    "rsx_fifo_decode", "xenos_pm4_audit", "ps4_gcn_pm4_audit", "nv2a_pushbuf_audit",
}


def _load_isolated(path: Path):
    name = f"ps2_ps5_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestPs2AndPs5GpuModules(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ps2 = _load_isolated(MOD_DIR / "ps2_gs_cmd_mod.py")
        cls.ps5 = _load_isolated(MOD_DIR / "ps5_agc_cmd_mod.py")

    def test_module_contracts_and_zero_clashes(self) -> None:
        seen_words: set[str] = set()
        seen_tools: set[str] = set()
        for mod in (self.ps2, self.ps5):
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

    def test_ps2_detects_date_colclamp_overbright_csm2_and_missing_texflush(self) -> None:
        qwords = [
            self.ps2.encode_giftag(6, eop=True, flg=0, regs=[0xE]),
            (0, 0x4C),                                         # FRAME_1 (marks tex cache dirty)
            ((1 << 55) | (0x1B << 20), 0x06),                  # TEX0_1: CSM2 + PSMT8H + missing TEXFLUSH!
            ((0xFF << 32) | (2 << 4), 0x42),                   # ALPHA_1: FIX=0xFF overbright (>0x80)
            (0, 0x46),                                         # COLCLAMP=0 (wrap modulo 256)
            (1 << 14, 0x47),                                   # TEST_1: DATE enabled
            (2, 0x22),                                         # SCANMSK even/odd field mask
        ]
        dec = self.ps2.call("ps2_gif_gs_audit", {"gif": qwords})
        joined = " ".join(dec["hazards"])
        self.assertIn("CSM2", joined)
        self.assertIn("PSMT8H", joined)
        self.assertIn("TEXFLUSH", joined)
        self.assertIn("overbright", joined)
        self.assertIn("COLCLAMP=0", joined)
        self.assertIn("DATE", joined)
        self.assertIn("SCANMSK", joined)

    def test_ps5_detects_wave64_gpu_ib_misaligned_indirect_ngg_dcc_and_late_kill(self) -> None:
        pm4: list[int] = []
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x15, [1, 1, 1, 0x0041], compute=True)  # Wave64
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x16, [0x00100002, 0x00000000, 0x8041]) # misaligned + GPU-written
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x3C, [0x13, 0x1000, 0, 1, 0xFFFFFFFF, 0x19])
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x3F, [0x00200000, 0, 16])              # GPU-written IB
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x69, [0x325, 0x00300000])              # DCC base
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x69, [0x2B0, 1 << 6])                  # late-kill
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x69, [0x200, 1 << 2])                  # depth write
        pm4 += self.ps5.AgcPm4Auditor.encode_pkt3(0x4D, [1, 1, 1])                        # NGG/Mesh dispatch

        dec = self.ps5.call("ps5_agc_pm4_audit", {"pm4": pm4})
        joined = " ".join(dec["hazards"])
        self.assertIn("Wave64", joined)
        self.assertIn("misaligned args", joined)
        self.assertIn("GPU-written indirect args", joined)
        self.assertIn("GPU-written IB", joined)
        self.assertIn("CB_COLOR0_DCC_BASE", joined)
        self.assertIn("Late-kill + depth-write", joined)
        self.assertIn("NGG/Mesh", joined)

    def test_killswitch_fail_closed(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
            for mod, tool, args in (
                (self.ps2, "ps2_gs_quirks_queue", {"profile": "gs_full"}),
                (self.ps5, "ps5_agc_quirks_queue", {"profile": "agc_full"}),
            ):
                self.assertIsNotNone(mod.check(None))
                self.assertIsNone(mod.helper(None))
                with self.assertRaises(ValueError):
                    mod.call(tool, args)

    def test_standalone_selftests_pass(self) -> None:
        for fname in ("ps2_gs_cmd_mod.py", "ps5_agc_cmd_mod.py"):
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
