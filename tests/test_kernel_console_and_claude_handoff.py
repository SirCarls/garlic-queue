"""Deterministic kernel-level tests, PS4 oracle/GoldHEN FTP sync tests,
and C trap-recovery checks whose results can be handed directly to Claude next week.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from garlic_queue import kernel_helpers, ps4_pkg_builder, usage_router  # noqa: E402
from garlic_queue.extended_modules import kernel_console_mod  # noqa: E402


class _MockGoldHenFtp:
    def __init__(self) -> None:
        self.cwd_calls: list[str] = []
        self.mkd_calls: list[str] = []
        self.stored: list[tuple[str, bytes]] = []

    def __enter__(self) -> "_MockGoldHenFtp":
        return self

    def __exit__(self, *_a) -> None:
        return None

    def connect(self, host: str, port: int, timeout: float = 15.0) -> None:
        self.host, self.port = host, port

    def login(self, user: str = "anonymous", password: str = "") -> None:
        self.user = user

    def set_pasv(self, pasv: bool) -> None:
        self.pasv = pasv

    def cwd(self, path: str) -> None:
        self.cwd_calls.append(path)
        if path != "/":
            raise ps4_pkg_builder.ftplib.error_perm("550 not found")

    def mkd(self, path: str) -> None:
        self.mkd_calls.append(path)

    def storbinary(self, cmd: str, fh, blocksize: int = 16384) -> None:
        self.stored.append((cmd, fh.read()))


class KernelHelperSuiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.suite = kernel_helpers.KernelHelperSuite()

    def test_ps3_lv2_syscalls_nid_and_cell_errors(self) -> None:
        r348 = self.suite.lookup("ps3", "348")
        self.assertTrue(r348["found"])
        self.assertEqual(r348["symbol"], "sys_memory_allocate")
        self.assertEqual(r348["mode_bits"], 64)

        spu = self.suite.lookup("ps3", "sys_spu")
        self.assertTrue(spu["found"])
        self.assertTrue(any(m["symbol"] == "sys_spu_initialize" for m in spu["matches"]))

        err = self.suite.decode_status("ps3", "0x80010002")
        self.assertEqual(err["name"], "CELL_EINVAL")
        self.assertFalse(err["ok"])

    def test_x360_kernel_ordinals_ntstatus_and_trap_vectors(self) -> None:
        krnl = self.suite.lookup("x360", "0x012B")
        self.assertTrue(krnl["found"])
        self.assertEqual(krnl["symbol"], "NtAllocateVirtualMemory")
        self.assertEqual(krnl["mode_bits"], 32)

        xam = self.suite.lookup("x360", "XamUserGetXUID")
        self.assertTrue(xam["found"])
        self.assertTrue(any(m["module"] == "xam.xex" for m in xam["matches"]))

        nt = self.suite.decode_status("x360", "0xC0000023")
        self.assertEqual(nt["name"], "STATUS_BUFFER_TOO_SMALL")
        self.assertFalse(nt["nt_success"])

        vec = self.suite.decode_status("x360", "0x700")
        self.assertEqual(vec["kind"], "trap_vector")
        self.assertIn("Program Exception", vec["name"])

    def test_og_xbox_x86_kernel_table_and_isolation_warnings(self) -> None:
        irql = self.suite.lookup("xbox", "KeGetCurrentIrql")
        self.assertTrue(irql["found"])
        self.assertTrue(any(m["symbol"] == "KeGetCurrentIrql" for m in irql["matches"]))

        diff = self.suite.compare_targets("ps3", "x360")
        self.assertTrue(any("MSR[SF]=1" in w for w in diff["isolation_warnings"]))
        diff_xb = self.suite.compare_targets("x360", "xbox")
        self.assertTrue(any("xboxkrnl.exe" in w for w in diff_xb["isolation_warnings"]))

    def test_kernel_module_and_usage_router_tier0(self) -> None:
        hlp = kernel_console_mod.helper()
        out = hlp.run("ps3 0x80010002")
        self.assertIn("CELL_EINVAL", out)
        tool_out = kernel_console_mod.call("kernel_arch_diff", {"target_a": "ps3", "target_b": "x360"})
        self.assertTrue(tool_out["isolation_warnings"])

        dec = usage_router.route_prompt("Check PS3 LV2 syscall sys_memory_allocate and 0x80010002")
        self.assertEqual(dec.tier, usage_router.TIER0_ORACLE)
        self.assertEqual(dec.target_console, "ps3")
        self.assertIn("kernel_console_mod", dec.matched_helpers)


class Ps4OraclesSyncAndTrapTelemetryTests(unittest.TestCase):
    def test_sync_oracles_manifest_via_goldhen_ftp(self) -> None:
        ftp = _MockGoldHenFtp()
        res = ps4_pkg_builder.sync_oracles_manifest_via_ftp(
            "192.168.1.20",
            {"ps3": "http://192.168.1.50:8080", "x360": "http://192.168.1.60:8080"},
            port=2121,
            dry_run=False,
            ftp_factory=lambda: ftp,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["target"], "ftp://192.168.1.20:2121/data/garlic_custom/oracles.json")
        self.assertEqual(ftp.stored[0][0], "STOR /data/garlic_custom/oracles.json")
        manifest = json.loads(ftp.stored[0][1].decode("utf-8"))
        self.assertEqual(manifest["oracles"]["ps3"], "http://192.168.1.50:8080")
        self.assertEqual(manifest["oracles"]["x360"], "http://192.168.1.60:8080")

    def test_x360_trap_recovery_c_sources_present_and_armed(self) -> None:
        oracle_c = (_ROOT / "console-oracle" / "oracle" / "oracle_common.c").read_text(encoding="utf-8")
        self.assertIn("oracle_try_handle_exception", oracle_c)
        self.assertIn("oracle_try_ctx.armed = 1;", oracle_c)
        main_c = (_ROOT / "console-oracle" / "x360" / "source" / "main.c").read_text(encoding="utf-8")
        self.assertIn("x360_install_try_trap_handlers();", main_c)
        self.assertIn('\\"mode_bits\\":32', main_c)
        self.assertIn('\\"trap_count\\":%u', main_c)
        hook_c = _ROOT / "console-oracle" / "x360" / "source" / "x360_try_trap_hook.c"
        self.assertTrue(hook_c.is_file())

        gcc = shutil.which("gcc")
        if gcc:
            with tempfile.TemporaryDirectory() as td:
                obj = Path(td) / "hook.o"
                proc = subprocess.run(
                    [gcc, "-Wall", "-Wextra", "-c", str(hook_c), "-I", str(_ROOT / "console-oracle" / "oracle"), "-o", str(obj)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
