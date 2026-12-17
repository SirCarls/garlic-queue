"""Contract, logic, killswitch, hygiene, and isolated portability tests for the 6 drop-in modules."""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
MOD_DIR = (ROOT / "garlic_queue" / "extended_modules") if (ROOT / "garlic_queue" / "extended_modules").is_dir() else (ROOT / "modules")

EXPECTED_FILES = (
    "bitfield_struct_mod.py",
    "fixed_point_qmath_mod.py",
    "ps3_elf_nid_mod.py",
    "ps2_vif_gif_mod.py",
    "x360_ppc_idiom_mod.py",
    "tsv_batch_planner_mod.py",
)

# Existing words & tools across garlic-queue builtin + extended modules (must NEVER clash)
RESERVED_WORDS = {
    "WIKI_LOOKUP", "ORACLE_EXEC", "CALC", "LOGIC",
    "SETUPBUILD", "ASSETINFO", "BADAVATARUSB", "APPBUILD", "CONDEPLOY",
    "CONEXPAND", "CPUMATH", "CRYPTO", "PORTMODEL", "DIFFGUARD",
    "ENGINETRIAGE", "FLEETSETUP", "FTPCLIENT", "CORPUS", "DECOMPPACK",
    "MEMDXVK", "NETORACLE", "PS4MODEL", "PS4PKG", "PS4WIKI",
    "SHADERAUDIT", "SYMSLICE", "XENOSPM4", "R500DEC", "ZIMCLARIFY",
    "RECOMPHUB", "AUTOQUEUE", "COD3PIPE",
}
RESERVED_TOOLS = {
    "calc", "logic", "value_decode", "xbox_exe", "ppc_decode", "compiler_idiom",
    "x87_eval", "mem32_to_64", "vmx128_eval", "match_check",
    "console_app_builder_guide", "inspect_console_asset", "badavatar_usb_validate_or_preview",
    "console_app_recipe", "console_deploy_plan", "console_profiles", "console_micro_seq",
    "cpu_f2i_compare", "crypto_magic_div", "port_custom_model_to_garlic", "diff_cpp_guard",
    "detect_game_engine", "fleet_presets", "console_ftp_guide", "corpus_query",
    "local_decomp_pack", "map_gfx_format", "native_network_oracle", "ps4_list_models",
    "ps4_switch_model", "ps4_voice_killswitch", "ps4_oracle_eval", "ps4_consoles_probe",
    "ps4_helper_pkg", "ps4_wiki_relay_health", "shader_audit", "symbol_slice",
    "xenos_pm4_plan", "r500_compile_demo", "zim_scan",
}

WORD_RE = re.compile(r"[A-Z][A-Z0-9_]{1,15}")
TOOL_RE = re.compile(r"[a-z][a-z0-9_]{1,47}")


def _load_isolated(path: Path):
    name = f"dropin_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestPortableDropInModules(unittest.TestCase):
    def test_garlic_queue_module_contract_and_zero_clashes(self) -> None:
        seen_words: set[str] = set()
        seen_tools: set[str] = set()
        for fname in EXPECTED_FILES:
            mod = _load_isolated(MOD_DIR / fname)
            self.assertIsNone(mod.check(None))
            self.assertTrue(1 <= len(mod.NAME.strip()) <= 40, fname)
            self.assertLessEqual(len(mod.ABOUT), 200, fname)

            h = mod.helper(None)
            self.assertIsNotNone(h, fname)
            self.assertRegex(h.word, WORD_RE)
            self.assertNotIn(h.word, RESERVED_WORDS, f"Word clash in {fname}")
            self.assertNotIn(h.word, seen_words, f"Duplicate word in {fname}")
            seen_words.add(h.word)

            self.assertLessEqual(len(h.describe()), 400, fname)
            self.assertLessEqual(len(h.prompt()), 800, fname)
            self.assertTrue(0 <= h.rounds <= 20, fname)

            for tool in mod.TOOLS:
                tname = tool["name"]
                self.assertRegex(tname, TOOL_RE)
                self.assertNotIn(tname, RESERVED_TOOLS, f"Tool clash in {fname}")
                self.assertNotIn(tname, seen_tools, f"Duplicate tool in {fname}")
                seen_tools.add(tname)
                self.assertEqual(tool["inputSchema"].get("type"), "object")
                self.assertLessEqual(len(json.dumps(tool)), 1500, tname)

    def test_functional_accuracy_all_six_modules(self) -> None:
        bf = _load_isolated(MOD_DIR / "bitfield_struct_mod.py")
        self.assertEqual(bf.call("bitfield_decode", {"value": "0x80000001", "start": 0, "end": 0, "numbering": "ppc"})["unsigned"], 1)
        self.assertEqual(bf.call("bitfield_decode", {"value": "0x027F", "register": "x87_cw"})["fields"]["PC"]["value"], 2)
        audit = bf.call("struct_layout_audit", {"fields": [["vtable", "ptr"], ["hp", "i32"], ["next", "ptr"]]})
        self.assertEqual(audit["guest32_size"], 12)
        self.assertEqual(audit["host64_size"], 24)

        qf = _load_isolated(MOD_DIR / "fixed_point_qmath_mod.py")
        self.assertEqual(qf.call("fixed_point_convert", {"mode": "to_raw", "format": "Q16.16", "value": "-2.5"})["raw_signed"], -163840)
        self.assertEqual(qf.call("fixed_point_math", {"format": "Q16.16", "op": "mul", "a": "0x00018000", "b": "0x00020000"})["raw_hex"], "0x00030000")

        ps3 = _load_isolated(MOD_DIR / "ps3_elf_nid_mod.py")
        self.assertEqual(ps3.call("ps3_compute_nid", {"symbol": "cellFsOpen"})["nid_hex"], "0x718BF5F8")
        self.assertEqual(ps3.call("ps3_syscall_info", {"query": "801"})["name"], "sys_fs_open")

        ps2 = _load_isolated(MOD_DIR / "ps2_vif_gif_mod.py")
        vif = ps2.call("ps2_decode_vif_cmd", {"word": "0x6C048000"})
        self.assertEqual(vif["op"], "UNPACK")
        self.assertEqual(vif["format"], "V4-32")
        gif = ps2.call("ps2_decode_gif_tag", {"lo64": "0x1000000000008004", "hi64": "0x000000000000000E"})
        self.assertEqual(gif["REGS"], ["A+D"])

        ppc = _load_isolated(MOD_DIR / "x360_ppc_idiom_mod.py")
        carry = ppc.call("ppc_carry_check", {"op": "addc.", "ra": "0xFFFFFFFF", "rb": "1"})
        self.assertTrue(carry["diverges_x360_vs_ps3"])
        self.assertEqual(carry["recommended_oracle"], "--on x360")
        self.assertIn("Not assessed", carry["hardware_status"])

        tsv = _load_isolated(MOD_DIR / "tsv_batch_planner_mod.py")
        sample = (
            "target\ttask\tpayload\tstatus\n"
            "x360\taddc\tORACLE_EXEC: addc ra=1 rb=2\tNot assessed\n"
            "x360\taddc\tORACLE_EXEC: addc ra=1 rb=2\tNot assessed\n"
            "ps3\tqa\trigors=std check SPU\tqueued\n"
            "ps3\tqa\trigors=std check SPU\tqueued\n"
        )
        res = tsv.call("tsv_dedup_and_split", {"tsv": sample})
        self.assertEqual(res["raw_math_passthrough_preserved"], 2)
        self.assertEqual(res["duplicates_dropped"], 1)

    def test_master_killswitch_fail_closed(self) -> None:
        old = os.environ.get("GARLIC_MASTER_OFF")
        os.environ["GARLIC_MASTER_OFF"] = "1"
        try:
            for fname in EXPECTED_FILES:
                mod = _load_isolated(MOD_DIR / fname)
                self.assertIsNotNone(mod.check(None), fname)
                self.assertIsNone(mod.helper(None), fname)
                with self.assertRaises(ValueError):
                    mod.call(mod.TOOLS[0]["name"], {})
        finally:
            if old is None:
                os.environ.pop("GARLIC_MASTER_OFF", None)
            else:
                os.environ["GARLIC_MASTER_OFF"] = old

    def test_isolated_standalone_cli_execution_zero_dependencies(self) -> None:
        clean_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
        for fname in EXPECTED_FILES:
            proc = subprocess.run(
                [sys.executable, "-I", str(MOD_DIR / fname), "--self-test"],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"{fname} failed: {proc.stderr}")
            self.assertIn("SELFTEST_OK", proc.stdout)

    def test_ast_hygiene_and_zero_personal_leaks(self) -> None:
        for fname in EXPECTED_FILES:
            text = (MOD_DIR / fname).read_text(encoding="utf-8")
            self.assertNotIn("garlic_suite", text, f"{fname} must not depend on garlic_suite")
            import re as _re
            self.assertIsNone(_re.search(r"/(?:home|media)/(?!you\b|user\b|<you>)[a-z0-9._-]+", text, _re.I))
            self.assertNotIn("cod3", text.lower())
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    self.assertIsNotNone(node.type, f"Bare except in {fname}")


if __name__ == "__main__":
    unittest.main()
