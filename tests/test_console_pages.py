"""Tests for dedicated per-console pages inside the Consoles tab (PS4, PS3, Xbox 360, PS2, Original Xbox, PC)."""
from __future__ import annotations

import ast
from pathlib import Path
import re
import sys
import tempfile
from typing import Any
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import config, console_deploy, console_pages, consoles_tab, lan_auth_transport, ps4_pkg_builder  # noqa: E402


class TestPerConsolePages(unittest.TestCase):
    EXPECTED_IDS = ("ps4", "ps3", "x360", "ps2", "og_xbox", "pc")

    def test_all_six_console_pages_registered_and_aligned(self) -> None:
        ids = tuple(spec.cid for spec in console_pages.CONSOLE_PAGE_SPECS)
        self.assertEqual(ids, self.EXPECTED_IDS)
        self.assertEqual(tuple(cid for cid, _, _ in consoles_tab.CONSOLE_TARGETS), self.EXPECTED_IDS)
        self.assertEqual(set(console_pages.PAGE_BUILDERS.keys()), set(self.EXPECTED_IDS))
        for spec in console_pages.CONSOLE_PAGE_SPECS:
            self.assertTrue(spec.title)
            self.assertTrue(spec.subtitle)
            self.assertTrue(spec.header)
            self.assertTrue(spec.arch)
            self.assertTrue(spec.transport)
            self.assertTrue(spec.layout_doc.strip())

    def test_console_id_normalization_and_validation(self) -> None:
        self.assertEqual(console_pages.normalize_console_id("PS4"), "ps4")
        self.assertEqual(console_pages.normalize_console_id("xbox"), "og_xbox")
        self.assertEqual(console_pages.normalize_console_id("og-xbox"), "og_xbox")
        self.assertEqual(console_pages.get_page_spec("xbox").title, "Original Xbox")
        with self.assertRaises(ValueError):
            console_pages.normalize_console_id("dreamcast")

    def test_studio_state_page_switching_and_og_xbox_math(self) -> None:
        studio = consoles_tab.ConsoleStudioState()
        self.assertEqual(studio.active_console, "ps4")
        self.assertEqual(len(studio.list_pages()), 6)

        for cid in self.EXPECTED_IDS:
            spec = studio.select_console(cid)
            self.assertEqual(studio.active_console, cid)
            self.assertEqual(studio.get_page_spec().cid, cid)
            self.assertEqual(spec.cid, cid)

        spec_alias = studio.select_console("xbox")
        self.assertEqual(spec_alias.cid, "og_xbox")
        self.assertEqual(studio.active_console, "og_xbox")

        res = studio.run_og_xbox_math_check("add", 1.5, 2.25, cw_hex="0x027F")
        self.assertEqual(res["target"], "xbox")
        self.assertEqual(res["arch"], "x86_32_p3")
        self.assertEqual(res["result_hex"], "0x40700000")
        self.assertTrue(any("Original Xbox x87" in line for line in studio.terminal_lines))

    def test_layout_docs_reexported_and_isolated(self) -> None:
        self.assertIn("GRLCCST01", consoles_tab.PS4_LAYOUT)
        self.assertIn("/dev_hdd0/packages/ps3-math-node.pkg", consoles_tab.PS3_LAYOUT)
        self.assertIn("xenon.elf", consoles_tab.X360_LAYOUT)
        self.assertIn("mass0:/GARLIC_PS2/", consoles_tab.PS2_LAYOUT)
        self.assertIn("/E/Apps/GarlicOracle/default.xbe", consoles_tab.OG_XBOX_LAYOUT)
        self.assertIn("GLK1", consoles_tab.PC_LAYOUT)

    def test_ast_hygiene_and_no_leaks_in_console_pages(self) -> None:
        for rel in ("garlic_queue/console_pages.py", "garlic_queue/consoles_tab.py"):
            p = ROOT / rel
            txt = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"/mnt/[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,}", txt), f"UUID mount leak in {rel}")
            self.assertIsNone(re.search(r"(?:/home/|/media/)(?!you\b|user\b|<you>)[A-Za-z0-9._-]+", txt), f"User path leak in {rel}")
            tree = ast.parse(txt)
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    self.assertIsNotNone(node.type, f"Bare except in {rel}")

    def test_console_deploy_credentials_profiles_and_safety_guards(self) -> None:
        self.assertEqual(console_deploy.default_ftp_credentials("x360"), ("xboxftp", "xboxftp"))
        self.assertEqual(console_deploy.default_ftp_credentials("x360", ftp_profile="aurora"), ("xboxftp", "xboxftp"))
        self.assertEqual(console_deploy.default_ftp_credentials("x360", ftp_profile="xexmenu"), ("xbox", "xbox"))
        self.assertEqual(console_deploy.default_ftp_credentials("x360", ftp_profile="fsd"), ("f3ftp", "f3ftp"))
        self.assertEqual(console_deploy.default_ftp_credentials("xbox"), ("xbox", "xbox"))
        self.assertEqual(console_deploy.default_ftp_credentials("ps4"), ("anonymous", ""))
        self.assertEqual(console_deploy.default_ftp_credentials("ps3"), ("anonymous", ""))
        self.assertEqual(console_deploy.default_ftp_credentials("ps2"), ("anonymous", ""))

        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/C/Apps", "default.xbe", console_type="xbox")
        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/rom0/apps", "QUEUE_CHECK.ELF", console_type="ps2")
        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/Hdd1/Apps", "a" * 43 + ".xex", console_type="x360")
        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/dev_hdd0/packages", "bad name.pkg", console_type="ps3")

        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "test.pkg"
            pkg.write_bytes(b"\x7fCNT" + b"\x00" * 64)
            xbe = Path(td) / "default.xbe"
            xbe.write_bytes(b"XBEH" + b"\x00" * 64)
            xex = Path(td) / "oracle.xex"
            xex.write_bytes(b"XEX2" + b"\x00" * 64)

            with self.assertRaises(ValueError):
                console_deploy.build_deploy_plan("ps3", "192.168.1.50", pkg, port=2121)
            with self.assertRaises(ValueError):
                console_deploy.build_deploy_plan("x360", "192.168.1.50", xex, port=2121)
            with self.assertRaises(ValueError):
                console_deploy.build_deploy_plan("ps4", "192.168.1.50", pkg, port=21)
            with self.assertRaises(ValueError):
                console_deploy.build_deploy_plan("ps4", "192.168.1.50", pkg, port=8083)

            recorded: list[tuple[str, Any]] = []

            class _FakeFtp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return None

                def connect(self, host, port, timeout=60.0):
                    recorded.append(("connect", (host, port)))

                def login(self, user, password):
                    recorded.append(("login", (user, password)))

                def set_pasv(self, flag):
                    recorded.append(("pasv", flag))

                def cwd(self, d):
                    pass

                def storbinary(self, cmd, fp, blocksize=65536, callback=None):
                    data = fp.read()
                    if callback:
                        callback(data)

                def voidcmd(self, cmd):
                    recorded.append(("voidcmd", cmd))

                def size(self, path):
                    return 68

                def delete(self, name):
                    pass

                def rename(self, src, dst):
                    pass

            res_xbox = console_deploy.deploy_artifact(
                config.Settings(), "xbox", "192.168.1.60", xbe, ftp_factory=_FakeFtp
            )
            self.assertTrue(res_xbox["ok"])
            self.assertIn(("login", ("xbox", "xbox")), recorded)
            self.assertIn(("voidcmd", "TYPE I"), recorded)

            recorded.clear()
            res_x360 = console_deploy.deploy_artifact(
                config.Settings(), "x360", "192.168.1.60", xex, ftp_profile="xexmenu", ftp_factory=_FakeFtp
            )
            self.assertTrue(res_x360["ok"])
            self.assertIn(("login", ("xbox", "xbox")), recorded)

    def test_ps4_custom_llm_budget_and_embed_slug_passthrough(self) -> None:
        studio = consoles_tab.ConsoleStudioState()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            over = studio.run_ps4_auto_build_and_ftp(
                stage_root=root / "stage",
                title_id="GRLCCST01",
                build_mode="dual",
                embed_models=["garlic-decomp-lifter-9b"],
                ps4_free_gib=1.0,
                deliver_ftp=False,
            )
            self.assertFalse(over["ok"])
            self.assertEqual(over["status"], "budget_exceeded")

            repo = root / "garlic-llm"
            repo.mkdir()
            (repo / "build_chat.py").write_text("# stub\n", encoding="utf-8")
            seen_cmds: list[list[str]] = []

            class _Proc:
                returncode = 0
                stdout = "ok"
                stderr = ""

            def _fake_runner(cmd, **kwargs):
                seen_cmds.append(list(cmd))
                return _Proc()

            ok_res = studio.run_ps4_auto_build_and_ftp(
                stage_root=root / "stage",
                title_id="GRLCCST01",
                garlic_llm_repo=repo,
                build_mode="thin-shell",
                embed_models=["garlic-decomp-lifter-9b"],
                ps4_free_gib=150.0,
                deliver_ftp=False,
                runner=_fake_runner,
            )
            self.assertTrue(ok_res["ok"], ok_res)
            build_cmds = [c for c in seen_cmds if any("build_chat.py" in part for part in c)]
            self.assertEqual(len(build_cmds), 1)
            self.assertIn("--thin-shell", build_cmds[0])
            self.assertIn("--embed-models=garlic-decomp-lifter-9b", build_cmds[0])

    def test_glk1_encryption_blocks_console_ports_and_allows_pc_relay(self) -> None:
        for bad_port in (21, 2121, 5000, 8080, 9021, 9090, 12800, 28200):
            with self.assertRaises(ValueError):
                lan_auth_transport.assert_glk1_port_safe(bad_port)
            with self.assertRaises(ValueError):
                lan_auth_transport.AuthenticatedLanClient(host="127.0.0.1", port=bad_port, secret=b"12345678")

        self.assertEqual(lan_auth_transport.assert_glk1_port_safe(8083), 8083)
        cli = lan_auth_transport.AuthenticatedLanClient(host="127.0.0.1", port=8083, secret=b"12345678")
        self.assertEqual(cli.port, 8083)

        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "test.pkg"
            pkg.write_bytes(b"\x7fCNT" + b"\x00" * 64)
            with self.assertRaises(ValueError):
                ps4_pkg_builder.deliver_pkg_authenticated_lan(
                    pkg, "127.0.0.1", port=2121, explicit_key="12345678", dry_run=True
                )

    def test_tk_renders_all_six_per_console_pages(self) -> None:
        try:
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"Tk display unavailable in this environment: {exc}")

        try:
            from garlic_queue.gui import THEMES
            with tempfile.TemporaryDirectory() as td:
                settings_file = Path(td) / "settings.toml"
                tab = consoles_tab.build(
                    root,
                    lambda: config.Settings(data_dir=td),
                    settings_file,
                    THEMES["dark"],
                    initial_console="og_xbox",
                )
                self.assertEqual(tab.active_console(), "og_xbox")
                for cid in self.EXPECTED_IDS:
                    tab.select_console(cid)
                    self.assertEqual(tab.active_console(), cid)
                    root.update_idletasks()
        finally:
            root.destroy()

    def test_android_apk_builder_and_cli_integration(self) -> None:
        from garlic_queue import android_apk_builder, cli

        info = android_apk_builder.inspect_android_project(config.Settings())
        self.assertTrue(info["ok"], info)
        self.assertTrue(info["build_script"].endswith("build-apk.sh"))

        dry = android_apk_builder.build_android_apk(config.Settings(), dry_run=True)
        self.assertTrue(dry["ok"], dry)
        self.assertEqual(dry["mode"], "dry-run")
        self.assertTrue(dry["work_dir"].endswith("android"))

        build_sh = Path(info["build_script"]).read_text(encoding="utf-8")
        self.assertNotIn("14ad2ba7", build_sh)
        self.assertIn("GARLIC_WORK_DIR_ANDROID", build_sh)

        parser = cli.build_parser()
        ns = parser.parse_args(["build-apk", "--check"])
        self.assertTrue(ns.check)
        self.assertIs(ns.func, cli.cmd_build_apk)


if __name__ == "__main__":
    unittest.main()
