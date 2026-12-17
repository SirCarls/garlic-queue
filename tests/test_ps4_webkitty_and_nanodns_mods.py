"""Unit tests for ps4_webkitty_host_mod.py and ps4_nanodns_guard_mod.py."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE, _HERE.parent / "garlic_queue" / "extended_modules", _HERE.parent / "garlic_queue" / "builtin_modules", _HERE.parent / "modules"):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))

import ps4_nanodns_guard_mod as nanodns_mod  # noqa: E402
import ps4_webkitty_host_mod as webkitty_mod  # noqa: E402


def _make_elf64_x86_64(extra: bytes = b"") -> bytes:
    hdr = bytearray(64)
    hdr[0:4] = b"\x7fELF"
    hdr[4] = 2  # ELFCLASS64
    hdr[5] = 1  # ELFDATA2LSB
    struct.pack_into("<H", hdr, 18, 62)  # EM_X86_64
    return bytes(hdr) + extra


class ModuleContractTests(unittest.TestCase):
    def test_contract_limits_and_no_clashes(self) -> None:
        reserved_words = {
            "WIKI_LOOKUP",
            "ORACLE_EXEC",
            "CALC",
            "LOGIC",
            "CORPUS",
            "SYMSLICE",
            "SHADERAUDIT",
            "DIFFGUARD",
            "CONEXPAND",
            "ASSETINFO",
            "FLEETSETUP",
            "APPBUILD",
            "BITSTRUCT",
            "QFIXED",
            "PS3NID",
            "PS2PKT",
            "PPCIDIOM",
            "TSVPLAN",
            "ZIMROUTE",
            "RECOMPPIPE",
            "PORTMODEL",
            "PS4MODEL",
        }
        seen_tools: set[str] = set()
        for mod in (webkitty_mod, nanodns_mod):
            self.assertLessEqual(len(mod.NAME), 40)
            self.assertLessEqual(len(mod.ABOUT), 200)
            self.assertNotIn("\n", mod.ABOUT)
            h = mod.helper(None)
            self.assertIsNotNone(h)
            self.assertNotIn(h.word, reserved_words)
            self.assertLessEqual(len(h.describe()), 400)
            self.assertLessEqual(len(h.prompt()), 800)
            for tool in mod.TOOLS:
                self.assertNotIn(tool["name"], seen_tools)
                seen_tools.add(tool["name"])
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertLessEqual(len(json.dumps(tool)), 1500)


class WebKittySafetyTests(unittest.TestCase):
    def test_firmware_ranges_and_non_ps4_rejection(self) -> None:
        r900 = webkitty_mod.call("ps4_webkitty_plan", {"firmware": "9.00", "existing_exploits": ["vue", "bd-jb"]})
        self.assertTrue(r900["supported"])
        self.assertTrue(r900["garlic_llm_v122_supported"])
        self.assertEqual(r900["hardware_status"], "Not assessed")

        r1402 = webkitty_mod.call("ps4_webkitty_plan", {"firmware": "14.02", "existing_exploits": ["vue"]})
        self.assertTrue(r1402["supported"])
        self.assertIn("2.4b18.14", r1402["recommended_goldhen"])
        self.assertTrue(any("13.00" in n for n in r1402["coexistence_notes"]))

        r1450 = webkitty_mod.call("ps4_webkitty_plan", {"firmware": "14.50"})
        self.assertFalse(r1450["supported"])

        with self.assertRaises(ValueError):
            webkitty_mod.call("ps4_webkitty_plan", {"firmware": "10.01", "console": "ps5"})

    def test_safety_audit_blocks_port_collisions_and_flags_sp_int(self) -> None:
        clash = webkitty_mod.call("ps4_webkitty_safety_audit", {"firmware": "14.02", "local_port": 8080})
        self.assertFalse(clash["ok"])

        sp_int = webkitty_mod.call(
            "ps4_webkitty_safety_audit",
            {"firmware": "11.00", "local_port": 8088, "np_env": "sp-int", "current_dns": "127.0.0.1"},
        )
        self.assertTrue(sp_int["ok"])
        self.assertTrue(any(f["severity"] == "WARN" and "sp-int" in f["issue"] for f in sp_int["findings"]))

    def test_killswitch_fail_closed(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
            self.assertIsNotNone(webkitty_mod.check(None))
            self.assertIsNone(webkitty_mod.helper(None))
            with self.assertRaises(ValueError):
                webkitty_mod.call("ps4_webkitty_plan", {"firmware": "14.02"})

    def test_local_server_serves_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "index.html").write_text("<html>WebKitty Test</html>", encoding="utf-8")
            srv = webkitty_mod.WebKittyLocalServer(root, host="127.0.0.1", port=18088)
            host, port = srv.start()
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f"http://{host}:{port}/index.html", timeout=3) as resp:
                    body = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn("WebKitty Test", body)
            finally:
                srv.close()
                t.join(timeout=2)


class NanoDnsGuardTests(unittest.TestCase):
    def test_stage_plan_and_ini_audit(self) -> None:
        ps4_plan = nanodns_mod.call("nanodns_stage_plan", {"target": "ps4", "firmware": "14.02"})
        self.assertTrue(ps4_plan["supported"])
        self.assertEqual(ps4_plan["filename"], "nanodns-ps4.elf")

        ps5_plan = nanodns_mod.call("nanodns_stage_plan", {"target": "ps5", "firmware": "13.60"})
        self.assertTrue(ps5_plan["supported"])
        self.assertEqual(ps5_plan["filename"], "nanodns.elf")

        ps5_high = nanodns_mod.call("nanodns_stage_plan", {"target": "ps5", "firmware": "14.00"})
        self.assertFalse(ps5_high["supported"])

        lan_ini = nanodns_mod.call("nanodns_config_audit", {"template": "lan_only"})
        self.assertTrue(lan_ini["ok"])
        self.assertIn("bind=127.0.0.1", lan_ini["ini_text"])

        bad_ini = nanodns_mod.call("nanodns_config_audit", {"ini_text": "bind=0.0.0.0\n"})
        self.assertFalse(bad_ini["ok"])

    def test_binary_verification_and_usb_safety_blocks(self) -> None:
        guard = nanodns_mod.NanoDnsGuard()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            usb = root / "usb_exfat"
            usb.mkdir()

            efi_usb = root / "usb_efi"
            efi_usb.mkdir()
            (efi_usb / "EFI").mkdir()
            with self.assertRaises(ValueError):
                guard.validate_usb_root(efi_usb)

            x360_usb = root / "usb_x360"
            x360_usb.mkdir()
            (x360_usb / "updflash.bin").write_bytes(b"00")
            with self.assertRaises(ValueError):
                guard.validate_usb_root(x360_usb)

            ps3_usb = root / "usb_ps3"
            ps3_usb.mkdir()
            (ps3_usb / "PS3UPDAT.PUP").write_bytes(b"00")
            with self.assertRaises(ValueError):
                guard.validate_usb_root(ps3_usb)

            sample = root / "nanodns-ps4.elf"
            payload_bytes = _make_elf64_x86_64(b"test-nanodns-payload")
            sample.write_bytes(payload_bytes)
            unpinned = guard.verify_binary(sample, target="ps4")
            self.assertFalse(unpinned["ok"])
            self.assertTrue(unpinned["elf_valid"])

            fake_hash = hashlib.sha256(payload_bytes).hexdigest()
            patched = {
                "ps4": dict(nanodns_mod.PINNED_V04["ps4"], sha256=fake_hash),
                "ps5": dict(nanodns_mod.PINNED_V04["ps5"]),
            }
            with mock.patch.dict(nanodns_mod.PINNED_V04, patched, clear=True):
                # Cross-staging PS4 ELF as PS5 must fail
                wrong = guard.verify_binary(sample, target="ps5")
                self.assertFalse(wrong["ok"])
                self.assertTrue(wrong["wrong_console_binary"])

                dry = guard.stage_to_usb_payloads(sample, usb, target="ps4", dry_run=True)
                self.assertTrue(dry["ok"] and dry["dry_run"])
                self.assertFalse((usb / "payloads" / "nanodns-ps4.elf").exists())

                staged = guard.stage_to_usb_payloads(sample, usb, target="ps4", dry_run=False)
                self.assertTrue(staged["ok"] and not staged["dry_run"])
                self.assertEqual(staged["sha256"], fake_hash)
                self.assertTrue((usb / "payloads" / "nanodns-ps4.elf").is_file())

                (usb / "existing_pkg_untouched.pkg").write_bytes(b"keep")
                staged2 = guard.stage_to_usb_payloads(sample, usb, target="ps4", dry_run=False)
                self.assertTrue(staged2["backed_up_existing"])
                self.assertTrue((usb / "payloads" / "nanodns-ps4.elf.bak").is_file())
                self.assertTrue((usb / "existing_pkg_untouched.pkg").is_file())

    def test_killswitch_fail_closed(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_SUITE_OFF": "1"}):
            self.assertIsNotNone(nanodns_mod.check(None))
            self.assertIsNone(nanodns_mod.helper(None))
            with self.assertRaises(ValueError):
                nanodns_mod.call("nanodns_stage_plan", {"target": "ps4"})


if __name__ == "__main__":
    unittest.main()
