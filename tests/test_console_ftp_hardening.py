"""Regression unit tests for Xbox 360, PS3, PS4 FTP hardening, drop-in modules, and CLI fixes."""
from __future__ import annotations

import ftplib
import io
import json
import os
import struct
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import aurora_deliver, cli, config, console_deploy, modules
from garlic_queue.extended_modules import (
    ps3_ftp_deploy_mod,
    ps4_ftp_deploy_mod,
    x360_badupdate_guard_mod,
    x360_ftp_profiles_mod,
)
from garlic_suite.oracles import ftp_client_manager, ftp_delivery


def _make_ppc32_elf() -> bytes:
    hdr = bytearray(52)
    hdr[0:4] = b"\x7fELF"
    hdr[4] = 1  # ELFCLASS32
    hdr[5] = 2  # ELFDATA2MSB
    hdr[6] = 1  # EV_CURRENT
    struct.pack_into(">HH", hdr, 16, 2, 20)  # ET_EXEC, EM_PPC
    return bytes(hdr) + b"\x00" * 64


def _make_xex2() -> bytes:
    return b"XEX2" + struct.pack(">5I", 1, 0x2000, 0, 0x100, 0) + b"\x00" * 64


class _MockConsoleFTP:
    """Mock FTP server simulating XeXMenu 1.2 (no SIZE, DOS LIST, 550 on overwrite) or Unix/GoldHEN."""

    def __init__(self, *, support_size: bool = True, dos_list: bool = False, fail_rename_existing: bool = True, fail_cwd_part: str = "", corrupt_size: int | None = None) -> None:
        self.support_size = support_size
        self.dos_list = dos_list
        self.fail_rename_existing = fail_rename_existing
        self.fail_cwd_part = fail_cwd_part
        self.corrupt_size = corrupt_size
        self.cwd_path = "/"
        self.dirs: set[str] = {"/"}
        self.files: dict[str, bytes] = {}
        self.ops: list[str] = []
        self.logged_in: tuple[str, str] | None = None

    def __enter__(self) -> "_MockConsoleFTP":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def connect(self, host: str, port: int, timeout: float = 30.0) -> str:
        self.ops.append(f"CONNECT {host}:{port}")
        return "220 Mock Console FTP ready"

    def login(self, user: str = "anonymous", passwd: str = "") -> str:
        self.logged_in = (user, passwd)
        self.ops.append(f"LOGIN {user}")
        return "230 Logged in"

    def set_pasv(self, val: bool) -> None:
        self.ops.append(f"PASV {val}")

    def _resolve(self, name: str) -> str:
        if name.startswith("/"):
            return name.rstrip("/") or "/"
        base = self.cwd_path.rstrip("/")
        return f"{base}/{name}"

    def cwd(self, path: str) -> str:
        if self.fail_cwd_part and self.fail_cwd_part in path:
            raise ftplib.error_perm("550 Directory unavailable")
        target = self._resolve(path)
        if target not in self.dirs:
            raise ftplib.error_perm(f"550 No such directory: {target}")
        self.cwd_path = target
        self.ops.append(f"CWD {target}")
        return "250 OK"

    def mkd(self, path: str) -> str:
        target = self._resolve(path)
        self.dirs.add(target)
        self.ops.append(f"MKD {target}")
        return target

    def storbinary(self, cmd: str, fp: Any, blocksize: int = 8192, callback: Any = None) -> str:
        name = cmd.split(" ", 1)[1]
        full = self._resolve(name)
        buf = bytearray()
        while True:
            chunk = fp.read(blocksize)
            if not chunk:
                break
            buf.extend(chunk)
            if callback:
                callback(chunk)
        self.files[full] = bytes(buf)
        self.ops.append(f"STOR {full}")
        return "226 Transfer complete"

    def size(self, path: str) -> int:
        if not self.support_size:
            raise ftplib.error_perm("502 SIZE not implemented")
        full = self._resolve(path)
        if full not in self.files:
            raise ftplib.error_perm("550 Not found")
        return self.corrupt_size if self.corrupt_size is not None else len(self.files[full])

    def retrlines(self, cmd: str, callback: Any) -> str:
        prefix = self.cwd_path.rstrip("/") + "/"
        for full, data in self.files.items():
            if not full.startswith(prefix):
                continue
            rel = full[len(prefix):]
            if "/" in rel:
                continue
            sz = self.corrupt_size if self.corrupt_size is not None else len(data)
            if self.dos_list:
                callback(f"12-15-26  10:00AM  {sz}  {rel}")
            else:
                callback(f"-rw-r--r-- 1 user group {sz} Dec 15 10:00 {rel}")
        return "226 List done"

    def delete(self, path: str) -> str:
        full = self._resolve(path)
        if full not in self.files:
            raise ftplib.error_perm("550 Not found")
        del self.files[full]
        self.ops.append(f"DELE {full}")
        return "250 Deleted"

    def rename(self, src: str, dst: str) -> str:
        full_src = self._resolve(src)
        full_dst = self._resolve(dst)
        if self.fail_rename_existing and full_dst in self.files:
            raise ftplib.error_perm("550 Target already exists")
        self.files[full_dst] = self.files.pop(full_src)
        self.ops.append(f"RENAME {full_src} -> {full_dst}")
        return "250 Renamed"

    def quit(self) -> str:
        return "221 Bye"

    def close(self) -> None:
        pass


class ConsoleFtpHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parse_ftp_list_size_64bit_spaces_dos_and_no_wrong_file_fallback(self) -> None:
        lines = [
            "-rw-r--r-- 1 user group 12345 Dec 15 10:00 other.pkg",
            "-rw-r--r-- 1 user group 5368709120 Dec 15 10:01 my game file.pkg.tmp",
            "12-15-26  10:02AM  987654  DEFAULT.XEX",
        ]
        self.assertEqual(ftp_delivery.parse_ftp_list_size(lines, "my game file.pkg.tmp"), 5368709120)
        self.assertEqual(ftp_delivery.parse_ftp_list_size(lines, "default.xex"), 987654)
        self.assertIsNone(ftp_delivery.parse_ftp_list_size(lines, "missing.pkg"))

    def test_x360_xexmenu_profile_dos_list_and_42char_fatx_filename(self) -> None:
        # 42-character FATX filename (would fail if naive '.part' suffix made it 47 chars!)
        name42 = "a" * 38 + ".xex"
        self.assertEqual(len(name42), 42)
        f = self.tmp / name42
        f.write_bytes(_make_xex2())

        mock_ftp = _MockConsoleFTP(support_size=False, dos_list=True, fail_rename_existing=True)
        # Pre-seed existing target to verify DELE-before-RENAME
        mock_ftp.dirs.update({"/Hdd1", "/Hdd1/Apps", "/Hdd1/Apps/MyApp"})
        mock_ftp.files[f"/Hdd1/Apps/MyApp/{name42}"] = b"old"

        res = x360_ftp_profiles_mod.deploy_x360_profile_ftp(
            host="192.168.1.60",
            local_path=str(f),
            server_profile="xexmenu",
            remote_dir="/Hdd1/Apps/MyApp",
            remote_filename=name42,
            dry_run=False,
            ftp_factory=lambda: mock_ftp,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(mock_ftp.logged_in, ("xbox", "xbox"))
        self.assertEqual(mock_ftp.files[f"/Hdd1/Apps/MyApp/{name42}"], _make_xex2())

        # 43-char filename MUST be blocked on /Hdd1
        bad43 = "b" * 39 + ".xex"
        res_bad = x360_ftp_profiles_mod.deploy_x360_profile_ftp(
            host="192.168.1.60",
            local_path=str(f),
            remote_dir="/Hdd1/Apps/MyApp",
            remote_filename=bad43,
            dry_run=True,
        )
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["status"], "path_blocked")

    def test_x360_blocks_4gb_emmc_e71_root_and_unsafe_launch_ini(self) -> None:
        xex = self.tmp / "default.xex"
        xex.write_bytes(_make_xex2())

        # 4GB internal eMMC wear guard
        r_emmc = x360_ftp_profiles_mod.deploy_x360_profile_ftp(
            host="192.168.1.60", local_path=str(xex), remote_dir="/IntMu/Apps/Test", remote_filename="default.xex"
        )
        self.assertFalse(r_emmc["ok"])
        self.assertIn("eMMC", r_emmc["error"])

        # Root /Usb0/default.xex E71 block
        r_e71 = x360_ftp_profiles_mod.deploy_x360_profile_ftp(
            host="192.168.1.60", local_path=str(xex), remote_dir="/Usb0", remote_filename="default.xex"
        )
        self.assertFalse(r_e71["ok"])
        self.assertIn("E71", r_e71["error"])

        # launch.ini last-value-wins guard
        ini = self.tmp / "launch.ini"
        ini.write_text("[Settings]\nliveblock = true\nlivestrong = true\nliveblock = false\n", encoding="utf-8")
        r_ini = x360_ftp_profiles_mod.deploy_x360_profile_ftp(
            host="192.168.1.60", local_path=str(ini), remote_dir="/Usb0", remote_filename="launch.ini"
        )
        self.assertFalse(r_ini["ok"])
        self.assertEqual(r_ini["status"], "unsafe_launch_ini")

        ini.write_text("[Settings]\n; comment\nliveblock = true\nlivestrong = true\n", encoding="utf-8")
        r_ini_ok = x360_ftp_profiles_mod.deploy_x360_profile_ftp(
            host="192.168.1.60", local_path=str(ini), remote_dir="/Usb0", remote_filename="launch.ini"
        )
        self.assertTrue(r_ini_ok["ok"], r_ini_ok)

    def test_x360_killswitch_off_string_does_not_engage(self) -> None:
        with mock.patch.dict(os.environ, {"GARLIC_SUITE_OFF": "off", "GARLIC_MASTER_OFF": "off"}):
            self.assertFalse(x360_ftp_profiles_mod._suite_is_off())
            self.assertFalse(x360_badupdate_guard_mod._suite_is_off())
        with mock.patch.dict(os.environ, {"GARLIC_SUITE_OFF": "1"}):
            self.assertTrue(x360_ftp_profiles_mod._suite_is_off())
            self.assertTrue(x360_badupdate_guard_mod._suite_is_off())

    def test_aurora_app_directory_uploads_default_xex_last_and_cwd_failure_raises(self) -> None:
        app_dir = self.tmp / "MyApp"
        (app_dir / "media").mkdir(parents=True)
        (app_dir / "default.xex").write_bytes(_make_xex2())
        (app_dir / "media" / "icon.bin").write_bytes(b"ICONDATA12345678")

        mock_ftp = _MockConsoleFTP(support_size=True, dos_list=False)
        client = aurora_deliver.AuroraFtpClient("192.168.1.60", server_profile="xexmenu", ftp_factory=lambda: mock_ftp)
        res = client.upload_app_directory(app_dir, "/Hdd1/Apps/MyApp", dry_run=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["files_count"], 2)
        self.assertEqual(res["files"][-1]["remote_path"], "/Hdd1/Apps/MyApp/default.xex")

        # Verify _ensure_dirs raises instead of silently uploading to wrong folder
        broken_ftp = _MockConsoleFTP(fail_cwd_part="MyApp")
        broken_client = aurora_deliver.AuroraFtpClient("192.168.1.60", ftp_factory=lambda: broken_ftp)
        with self.assertRaises(RuntimeError):
            broken_client.upload_file(app_dir / "default.xex", "/Hdd1/Apps/MyApp", dry_run=False)

    def test_x360_badupdate_guard_rules(self) -> None:
        r_rgh = x360_badupdate_guard_mod.evaluate_x360_session(
            {"console_state": "rgh_jtag", "exploit_mode": "abadavatar_1_3", "board": "trinity"}
        )
        self.assertFalse(r_rgh["ok"])
        self.assertEqual(r_rgh["status"], "blocked_rgh_exploit_mismatch")

        r_win = x360_badupdate_guard_mod.evaluate_x360_session(
            {"console_state": "stock_17559", "exploit_mode": "abadavatar_1_3", "board": "winchester", "xell_variant": "xell-2f.bin"}
        )
        self.assertFalse(r_win["ok"])
        self.assertEqual(r_win["status"], "blocked_xell_board_mismatch")

        r_xell = x360_badupdate_guard_mod.evaluate_x360_session(
            {"console_state": "active_xell_oracle", "exploit_mode": "abadavatar_1_3", "board": "jasper"}
        )
        self.assertTrue(r_xell["ok"])
        self.assertFalse(r_xell["ftp_available"])
        self.assertEqual(r_xell["recommended_transport"], "http_8080_ram_update")

    def test_ps3_ftp_deploy_magic_cross_port_verify_and_webman_probe(self) -> None:
        ps4_pkg = self.tmp / "wrong.pkg"
        ps4_pkg.write_bytes(b"\x7fCNT" + b"\x00" * 64)
        r_wrong = ps3_ftp_deploy_mod.safe_ps3_ftp_deploy(
            {"host": "192.168.1.50", "local_path": str(ps4_pkg), "confirmed": False}
        )
        self.assertFalse(r_wrong["ok"])
        self.assertIn("PS4", r_wrong["error"])

        ps3_pkg = self.tmp / "ps3_oracle.pkg"
        ps3_pkg.write_bytes(b"\x7fPKG" + b"\x00" * 64)
        r_port = ps3_ftp_deploy_mod.safe_ps3_ftp_deploy(
            {"host": "192.168.1.50", "port": 2121, "local_path": str(ps3_pkg), "confirmed": False}
        )
        self.assertFalse(r_port["ok"])
        self.assertIn("2121", r_port["error"])

        mock_ftp = _MockConsoleFTP(support_size=False)
        r_ok = ps3_ftp_deploy_mod.safe_ps3_ftp_deploy(
            {"host": "192.168.1.50", "local_path": str(ps3_pkg), "confirmed": True},
            ftp_factory=lambda: mock_ftp,
        )
        self.assertTrue(r_ok["ok"], r_ok)
        self.assertIn("/dev_hdd0/packages/ps3_oracle.pkg", mock_ftp.files)

        # webMAN :80 returning HTTP 401 should still count as app_closed_webman_up
        class _FakeOpener:
            def open(self, req: Any, timeout: float = 2.0) -> Any:
                if ":8080/" in req.full_url:
                    raise urllib.error.URLError("connection refused")
                raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

        pr = ps3_ftp_deploy_mod.probe_ps3_console("192.168.1.50", opener=_FakeOpener())
        self.assertTrue(pr["ok"])
        self.assertEqual(pr["state"], "app_closed_webman_up")

    def test_ps4_ftp_deploy_magic_title_id_headroom_and_upload(self) -> None:
        ps3_pkg = self.tmp / "ps3.pkg"
        ps3_pkg.write_bytes(b"\x7fPKG" + b"\x00" * 64)
        r_wrong = ps4_ftp_deploy_mod.safe_execute_ps4_ftp_push(
            {"host": "192.168.1.70", "local_path": str(ps3_pkg), "confirmed": False}
        )
        self.assertFalse(r_wrong["ok"])

        ps4_pkg = self.tmp / "garlic_custom.pkg"
        ps4_pkg.write_bytes(b"\x7fCNT" + b"\x00" * 64)
        r_tid = ps4_ftp_deploy_mod.safe_execute_ps4_ftp_push(
            {"host": "192.168.1.70", "local_path": str(ps4_pkg), "title_id": "PSAI00001", "confirmed": False}
        )
        self.assertFalse(r_tid["ok"])

        r_hdd = ps4_ftp_deploy_mod.safe_execute_ps4_ftp_push(
            {"host": "192.168.1.70", "local_path": str(ps4_pkg), "free_hdd_gib": 5.0, "confirmed": False}
        )
        self.assertFalse(r_hdd["ok"])

        mock_ftp = _MockConsoleFTP(support_size=False)
        r_ok = ps4_ftp_deploy_mod.safe_execute_ps4_ftp_push(
            {"host": "192.168.1.70", "local_path": str(ps4_pkg), "title_id": "GRLCCST01", "free_hdd_gib": 40.0, "confirmed": True},
            ftp_factory=lambda: mock_ftp,
        )
        self.assertTrue(r_ok["ok"], r_ok)
        self.assertIn("/data/pkg/garlic_custom.pkg", mock_ftp.files)

    def test_ftp_client_manager_cross_console_magic_and_x360_default_password(self) -> None:
        client = ftp_client_manager.ConsoleFtpClient(self.tmp)
        ps4_pkg = self.tmp / "ps4.pkg"
        ps4_pkg.write_bytes(b"\x7fCNT" + b"\x00" * 64)
        plan = client.validate_transfer_plan(console_id="ps3", host="192.168.1.50", local_file=ps4_pkg)
        self.assertFalse(plan["ok"])
        self.assertIn("wrong_console_pkg_magic", plan["error"])

        xenon = self.tmp / "xenon.elf"
        xenon.write_bytes(_make_ppc32_elf())
        mock_ftp = _MockConsoleFTP(support_size=False, dos_list=True)
        res = client.upload_file(
            console_id="x360",
            host="192.168.1.60",
            local_file=xenon,
            remote_path="/Usb0/xenon.elf",
            dry_run=False,
            ftp_factory=lambda: mock_ftp,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(mock_ftp.logged_in, ("xboxftp", "xboxftp"))

    def test_extended_modules_contract_cli_dark_and_decomp_profile_import(self) -> None:
        s = config.Settings(use_extended_modules=True, use_extended_mcp=True)
        loaded = modules.load(modules.folders_for(s))
        by_name = {m.name: m for m in loaded}
        for req_name in ("x360_ftp_profiles", "x360_badupdate_guard", "ps3_ftp_deploy", "ps4_ftp_deploy"):
            self.assertIn(req_name, by_name, f"Missing module {req_name}: {sorted(by_name)}")
            self.assertIsNone(by_name[req_name].problem, f"Module {req_name} had problem: {by_name[req_name].problem}")
        helpers_list = modules.helpers(s)
        by_word = {h.word: h for h in helpers_list}
        for word in ("X360FTPPROFILE", "X360BADUPDATE", "PS3FTPDEPLOY", "PS4FTPDEPLOY"):
            self.assertIn(word, by_word)
            self.assertLessEqual(len(by_word[word].describe()), modules.DESCRIBE_MAX)
            self.assertLessEqual(len(by_word[word].prompt()), modules.PROMPT_MAX)
        tool_names = {t["name"] for t in modules.mcp_tools(loaded)}
        for tname in ("x360_ftp_profile_deploy", "x360_badupdate_preflight", "ps3_ftp_deploy", "ps3_webman_probe", "ps4_ftp_safe_deploy"):
            self.assertIn(tname, tool_names)

        parser = cli.build_parser()
        ns = parser.parse_args(["setup", "--dark", "--tab", "Queue"])
        self.assertTrue(ns.dark)
        self.assertEqual(ns.tab, "Queue")

        import garlic_suite.local_decomp.decomp_profile as dp
        self.assertTrue(hasattr(dp, "register_all_decomp_tools"))

    def test_console_deploy_x360_aurora_and_xexmenu_quirks(self) -> None:
        # 1. XeXMenu 1.2: no SIZE, DOS LIST, xexmenu credentials, overwrite existing default.xex
        xex = self.tmp / "default.xex"
        xex.write_bytes(_make_xex2())
        mock_ftp = _MockConsoleFTP(support_size=False, dos_list=True, fail_rename_existing=True)
        mock_ftp.dirs.add("/Hdd1")
        mock_ftp.dirs.add("/Hdd1/Apps")
        mock_ftp.dirs.add("/Hdd1/Apps/GarlicOracle")
        mock_ftp.files["/Hdd1/Apps/GarlicOracle/default.xex"] = b"OLD"

        res = console_deploy.deploy_artifact(
            config.Settings(),
            "x360",
            "192.168.1.42",
            xex,
            remote_dir="/Hdd1/Apps/GarlicOracle",
            remote_filename="default.xex",
            ftp_profile="xexmenu",
            dry_run=False,
            ftp_factory=lambda: mock_ftp,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["size_verification"], "LIST_64BIT")
        self.assertEqual(mock_ftp.logged_in, ("xbox", "xbox"))
        self.assertEqual(mock_ftp.files["/Hdd1/Apps/GarlicOracle/default.xex"], xex.read_bytes())

        # 2. FATX 42-char filename uses 15-char _gq_<8hex>.tmp instead of >42-char .part
        long_xex_name = ("a" * 38) + ".xex"  # 42 chars
        long_xex = self.tmp / long_xex_name
        long_xex.write_bytes(_make_xex2())
        mock_long = _MockConsoleFTP(support_size=False, dos_list=True, fail_rename_existing=True)
        res_long = console_deploy.deploy_artifact(
            config.Settings(),
            "x360",
            "192.168.1.42",
            long_xex,
            remote_dir="/Hdd1/Apps/GarlicOracle",
            remote_filename=long_xex_name,
            ftp_profile="aurora",
            dry_run=False,
            ftp_factory=lambda: mock_long,
        )
        self.assertTrue(res_long["ok"], res_long)
        stor_ops = [op for op in mock_long.ops if op.startswith("STOR ")]
        self.assertTrue(stor_ops and stor_ops[0].endswith(".tmp"), stor_ops)
        self.assertLessEqual(len(stor_ops[0].rsplit("/", 1)[-1]), 42)
        self.assertEqual(mock_long.logged_in, ("xboxftp", "xboxftp"))

        # 3. 4 GB eMMC and NAND/flash paths are blocked
        for bad_dir in ("/IntMu/Apps/Test", "/OnBoardMU/Apps/Test", "/MmcMu/Apps/Test", "/Flash/Apps", "/HddX/Apps"):
            with self.assertRaises(ValueError):
                console_deploy.validate_remote_target(bad_dir, "default.xex", console_type="x360")

        # 4. Aborted upload cleans up temp file
        class _AbortingFTP(_MockConsoleFTP):
            def storbinary(self, cmd: str, fp: Any, blocksize: int = 8192, callback: Any = None) -> str:
                super().storbinary(cmd, fp, blocksize=blocksize, callback=callback)
                raise RuntimeError("simulated link drop")

        mock_abort = _AbortingFTP(support_size=False, dos_list=True)
        with self.assertRaises(RuntimeError):
            console_deploy.deploy_artifact(
                config.Settings(),
                "x360",
                "192.168.1.42",
                xex,
                remote_dir="/Hdd1/Apps/GarlicOracle",
                remote_filename="default.xex",
                ftp_profile="aurora",
                dry_run=False,
                ftp_factory=lambda: mock_abort,
            )
        self.assertEqual(mock_abort.files, {})


if __name__ == "__main__":
    unittest.main()
