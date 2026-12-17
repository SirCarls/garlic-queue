"""Comprehensive unit, Module #15 contract, 10-console C99 sim, and Control Panel Master OFF tests (v42)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

WORD_RE = re.compile(r"[A-Z][A-Z0-9_]{1,15}")
TOOL_NAME_RE = re.compile(r"[a-z][a-z0-9_]{1,47}")
RESERVED_WORDS = {
    "WIKI_LOOKUP", "ORACLE_EXEC", "CALC", "LOGIC",
    "CORPUS", "SYMSLICE", "SHADERAUDIT", "DIFFGUARD", "CONEXPAND", "ASSETINFO",
    "XENOSPM4", "ZIMCLARIFY", "CRYPTO", "RECOMPHUB", "MEMDXVK", "R500DEC",
    "FLEETSETUP", "AUTOQUEUE",
}
RESERVED_TOOLS = {
    "ask_model", "add_question", "add_review", "add_log_triage", "list_jobs", "get_result",
    "mem32_to_64", "vmx128_eval", "x87_eval", "ppc_decode", "compiler_idiom", "value_decode",
    "xbox_exe", "match_check", "oracle_exec", "oracle_status", "oracle_ops", "oracle_compare",
    "calc", "logic", "corpus_query", "corpus_diff", "symbol_slice", "symbol_export_rexglue",
    "shader_audit", "diff_vectors", "diff_cpp_guard", "console_micro_seq",
    "console_spu_precheck", "console_tex_layout", "inspect_console_asset",
    "xenos_pm4_decode", "zim_inspect_path", "garlic_llm_clarify_prompt",
    "crypto_hash", "crypto_cipher_scan", "softmod_ftp_guide", "detect_game_engine",
    "memory_guest32_map", "dx12_vulkan_convert", "xenos_r500_decode",
    "fleet_device_preset", "generate_recomp_json", "public_decomp_tools", "auto_queue_plan",
}


def _load_isolated(path: Path) -> object:
    unique = "garlic_v42_" + re.sub(r"\W", "_", path.stem)
    spec = importlib.util.spec_from_file_location(unique, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[unique] = mod
    spec.loader.exec_module(mod)
    return mod


class TestGarlicSuiteV42(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = Path(__file__).resolve().parent.parent
        cls.app_mod = _load_isolated(cls.repo / "garlic_queue" / "extended_modules" / "console_app_builder.py")

    def test_module15_contract_zero_clashes_across_all_15_modules_and_master_off(self) -> None:
        mod = self.app_mod
        self.assertTrue(1 <= len(mod.NAME.strip()) <= 40)
        self.assertLessEqual(len(mod.ABOUT), 200)
        self.assertIsNone(mod.check(None))
        h = mod.helper(None)
        self.assertTrue(WORD_RE.fullmatch(h.word))
        self.assertNotIn(h.word, RESERVED_WORDS)
        self.assertLessEqual(len(h.describe()), 400)
        self.assertLessEqual(len(h.prompt()), 800)
        for t in mod.TOOLS:
            self.assertTrue(TOOL_NAME_RE.fullmatch(t["name"]))
            self.assertNotIn(t["name"], RESERVED_TOOLS)
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertLessEqual(len(json.dumps(t)), 1500)

        # Verify all 10 console recipes + safe deploy validator
        all_r = mod.call("console_app_recipe", {"console": "all"})
        self.assertEqual(all_r["count"], 10)
        self.assertIn("wiiu", all_r["recipes"])
        self.assertIn("switch", all_r["recipes"])
        self.assertIn("dreamcast", all_r["recipes"])
        self.assertIn("n64", all_r["recipes"])

        ok = mod.call("console_deploy_plan", {
            "console": "ps4", "method": "ftp", "lan_ip": "192.168.1.50", "target_path": "/data/payloads/nanodns-ps4.elf"
        })
        self.assertEqual(ok["execution_mode"], "DRY_RUN_ONLY")
        self.assertEqual(ok["max_ftp_streams"], 1)

        for bad_args in (
            {"console": "x360", "method": "usb", "target_path": "/default.xex"},
            {"console": "x360", "method": "usb", "target_path": "/updflash.bin"},
            {"console": "ps3", "method": "ftp", "lan_ip": "8.8.8.8", "target_path": "/dev_hdd0/tmp/a"},
            {"console": "ps4", "method": "ftp", "lan_ip": "192.168.1.50", "target_path": "/../etc/passwd"},
        ):
            with self.assertRaises(ValueError):
                mod.call("console_deploy_plan", bad_args)

        old = os.environ.get("GARLIC_SUITE_OFF")
        os.environ["GARLIC_SUITE_OFF"] = "1"
        try:
            self.assertIsNotNone(mod.check(None))
            with self.assertRaises(ValueError):
                mod.call("console_app_recipe", {"console": "all"})
        finally:
            if old is None:
                os.environ.pop("GARLIC_SUITE_OFF", None)
            else:
                os.environ["GARLIC_SUITE_OFF"] = old

    def test_10_console_c99_sim_and_gui_panel_master_off_toggle(self) -> None:
        c_src = self.repo / "console-oracle" / "extras" / "multi_console_oracles_sim.c"
        hdr_dir = self.repo / "console-oracle" / "extras"
        with tempfile.TemporaryDirectory() as td:
            c_bin = Path(td) / "multi_console_sim"
            rc = subprocess.run(
                ["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-Wpedantic", f"-I{hdr_dir}", "-o", str(c_bin), str(c_src)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(rc.returncode, 0, msg=rc.stderr)
            r = subprocess.run([str(c_bin)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("MULTI_CONSOLE_10_TARGETS_C99_OK", r.stdout)

            gui_py = self.repo / "garlic_suite" / "oracles" / "v42_panel.py"
            p_st = subprocess.run([sys.executable, "-I", str(gui_py), "--root", str(self.repo), "--headless-status"], capture_output=True, text=True)
            self.assertEqual(p_st.returncode, 0, msg=p_st.stderr)
            snap = json.loads(p_st.stdout)
            self.assertEqual(snap["suite_version"], "v42")
            self.assertEqual(snap["builtin_module_count"], 2)
            self.assertFalse(snap["master_off"])

            p_off = subprocess.run([sys.executable, "-I", str(gui_py), "--root", td, "--master-off"], capture_output=True, text=True)
            self.assertEqual(p_off.returncode, 0)
            self.assertTrue((Path(td) / ".garlic_portable" / "state" / "SUITE_OFF.flag").exists())

            p_st2 = subprocess.run([sys.executable, "-I", str(gui_py), "--root", td, "--headless-status"], capture_output=True, text=True)
            self.assertTrue(json.loads(p_st2.stdout)["master_off"])

            p_on = subprocess.run([sys.executable, "-I", str(gui_py), "--root", td, "--master-on"], capture_output=True, text=True)
            self.assertEqual(p_on.returncode, 0)
            self.assertFalse((Path(td) / ".garlic_portable" / "state" / "SUITE_OFF.flag").exists())

        # Standalone -I execution of Module #15
        p_m = subprocess.run([sys.executable, "-I", str(self.repo / "garlic_queue" / "extended_modules" / "console_app_builder.py")], capture_output=True, text=True)
        self.assertEqual(p_m.returncode, 0, msg=p_m.stderr)
        self.assertTrue(p_m.stdout.strip().startswith("{"))


if __name__ == "__main__":
    unittest.main()
