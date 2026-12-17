"""Tests for portable payload autodownload + backup failover, hardened FTP deploy,
low-usage chat/task routing, hold/release CLI, and CoD3 PS3 decomp determinism.
"""
from __future__ import annotations

import atexit
import hashlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (str(_ROOT), str(_ROOT / "tools"), str(_ROOT / "console-oracle")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_TEST_HOME = tempfile.mkdtemp(prefix="garlic-queue-test-home-")
os.environ.setdefault("GARLIC_QUEUE_HOME", _TEST_HOME)
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)

import badavatar_unshackled_builder as bub  # noqa: E402
import badavatar_usb_builder as busb  # noqa: E402
import sync_deps_and_unify as sdu  # noqa: E402
from garlic_queue import (  # noqa: E402
    cli,
    console_deploy,
    ps3_spu_oracle,
    ps4_pkg_builder,
    queue,
    usage_router,
)
from garlic_queue.config import Settings  # noqa: E402


class _FakeUrlResp:
    def __init__(self, body: bytes) -> None:
        self._bio = io.BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._bio.read(n)

    def __enter__(self) -> "_FakeUrlResp":
        return self

    def __exit__(self, *_a) -> None:
        return None


class _FakeFTP:
    def __init__(self, *, reported_size: int | None = None, existing_dirs: set[str] | None = None) -> None:
        self.reported_size = reported_size
        self.cwd_calls: list[str] = []
        self.mkd_calls: list[str] = []
        self.commands: list[str] = []
        self.stored: list[tuple[str, bytes]] = []
        self.existing_dirs = set(existing_dirs or {"/"})
        self.cwd_now = "/"

    def __enter__(self) -> "_FakeFTP":
        return self

    def __exit__(self, *_a) -> None:
        return None

    def connect(self, host: str, port: int, timeout: float = 0) -> None:
        self.host = host
        self.port = port

    def login(self, user: str, pwd: str) -> None:
        self.user = user

    def set_pasv(self, flag: bool) -> None:
        self.pasv = flag

    def cwd(self, path: str) -> None:
        self.cwd_calls.append(path)
        if path == "/":
            self.cwd_now = "/"
            return
        cand = path if path.startswith("/") else f"{self.cwd_now.rstrip('/')}/{path}"
        if cand not in self.existing_dirs:
            raise console_deploy.ftplib.error_perm(f"550 {cand} not found")
        self.cwd_now = cand

    def mkd(self, path: str) -> None:
        self.mkd_calls.append(path)
        cand = path if path.startswith("/") else f"{self.cwd_now.rstrip('/')}/{path}"
        self.existing_dirs.add(cand)

    def voidcmd(self, cmd: str) -> None:
        self.commands.append(cmd)

    def storbinary(self, cmd: str, fh, blocksize: int = 65536) -> None:
        self.stored.append((cmd, fh.read()))

    def size(self, _name: str) -> int | None:
        if self.reported_size is not None:
            return self.reported_size
        return len(self.stored[-1][1]) if self.stored else 0


class SyncDepsAutoDownloadAndCleanTempTests(unittest.TestCase):
    def test_all_github_payloads_auto_download_and_have_backups(self) -> None:
        by_id = {d.dep_id: d for d in sdu.UPSTREAM_MANIFEST}
        expected_ids = (
            "ps4_goldhen",
            "ps4_vue_after_free",
            "ps4_garlic_llm_source",
            "ps3_ps3dev_psl1ght",
            "x360_datarrest_iptvhaxx",
            "x360_abadavatar_v13",
            "ps2_fmcb_installer",
            "ps2_ps2sdk",
            "og_xbox_rocky5",
            "ps5_etahen",
        )
        for dep_id in expected_ids:
            dep = by_id[dep_id]
            self.assertEqual(dep.kind, "download", f"{dep_id} must auto-download")
            self.assertTrue(dep.github_repo, f"{dep_id} missing github_repo")
            self.assertTrue(dep.backup_urls, f"{dep_id} missing backup_urls")

    def test_portable_default_dir_never_pollutes_home_cache(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GARLIC_CACHE_DIR", None)
            deps = sdu.default_portable_deps_dir(_ROOT)
            self.assertEqual(deps, (_ROOT / ".runtime" / "deps").resolve())
            self.assertEqual(bub.default_cache_dir(), _ROOT / ".runtime" / "downloads" / "badavatar_unshackled")
            self.assertEqual(busb.default_portable_cache_dir(), _ROOT / ".runtime" / "downloads" / "badavatar_usb")

    def test_backup_failover_and_zero_temp_leftovers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            deps_dir = Path(td)
            calls: list[str] = []
            payload_ok = b"ELF-BACKUP-OK"
            payload_sha = hashlib.sha256(payload_ok).hexdigest()
            manifest_subset = (
                next(d for d in sdu.UPSTREAM_MANIFEST if d.dep_id == "ps4_goldhen"),
                sdu.UpstreamDependency(
                    dep_id="ps4_test_pinned_backup",
                    console="ps4",
                    name="Test Pinned Backup Dep",
                    version="1.0",
                    url="https://github.com/drakmor/nanoDNS/releases/download/v0.4/nanodns-ps4.elf",
                    filename="test-pinned.elf",
                    kind="download",
                    hash_alg="sha256",
                    expected_hash=payload_sha,
                    backup_urls=("https://github.com/drakmor/nanoDNS/archive/refs/heads/main.zip",),
                ),
            )

            def fake_urlopen(req, timeout=30):
                url = req.full_url
                calls.append(url)
                if "api.github.com" in url:
                    payload = json.dumps([
                        {
                            "assets": [
                                {
                                    "name": "GoldHEN_v2.4b18.zip",
                                    "browser_download_url": "https://github.com/GoldHEN/GoldHEN/releases/download/v2.4/GoldHEN_v2.4b18.zip",
                                }
                            ]
                        }
                    ]).encode("utf-8")
                    return _FakeUrlResp(payload)
                if "releases/download" in url and "nanodns" in url:
                    return _FakeUrlResp(b"corrupted-primary-bytes")
                if "releases/download" in url:
                    raise urllib.error.URLError("simulated primary asset timeout")
                if "archive/refs/heads/main.zip" in url and "nanoDNS" in url:
                    return _FakeUrlResp(payload_ok)
                return _FakeUrlResp(b"PK\x03\x04backup-payload")

            with mock.patch.object(sdu, "UPSTREAM_MANIFEST", manifest_subset):
                res = sdu.download_dependencies(deps_dir, consoles={"ps4"}, dry_run=False, url_open=fake_urlopen)
            by_id = {r["dep_id"]: r for r in res["results"]}
            self.assertTrue(by_id["ps4_goldhen"]["used_backup"])
            self.assertTrue(by_id["ps4_test_pinned_backup"]["used_backup"])
            self.assertTrue(any("api.github.com" in u for u in calls))
            self.assertFalse(list(deps_dir.rglob("*.part*")))
            self.assertFalse(list(deps_dir.rglob("*.tmp*")))

    def test_all_urls_failing_leaves_zero_part_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            deps_dir = Path(td)

            def always_fail(req, timeout=30):
                raise urllib.error.URLError("offline")

            with self.assertRaises(RuntimeError):
                sdu.download_dependencies(deps_dir, consoles={"ps5"}, dry_run=False, url_open=always_fail)
            self.assertFalse(list(deps_dir.rglob("*.part*")))
            self.assertFalse(list(deps_dir.rglob("*.tmp*")))


class ConsoleDeployAndPs4FtpHardeningTests(unittest.TestCase):
    def test_x360_ftp_deploy_verifies_size_and_ps3_webman_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            xex = root / "x360_oracle.xex"
            xex.write_bytes(b"XEX2" + b"\x00" * 64)
            s = Settings(data_dir=str(root / "data"))

            good_ftp = _FakeFTP()
            res = console_deploy.deploy_artifact(
                s, "x360", "192.168.1.60", xex, dry_run=False, ftp_factory=lambda: good_ftp
            )
            self.assertTrue(res["ok"])
            self.assertTrue(good_ftp.stored[0][0].startswith("STOR "))
            self.assertIn("x360_oracle.xex", good_ftp.stored[0][0])

            bad_ftp = _FakeFTP(reported_size=12)
            with self.assertRaises(RuntimeError):
                console_deploy.deploy_artifact(
                    s, "x360", "192.168.1.60", xex, dry_run=False, ftp_factory=lambda: bad_ftp
                )

            pkg = root / "ps3-oracle.pkg"
            pkg.write_bytes(b"\x7fPKG" + b"\x00" * 64)
            seen_urls: list[tuple[str, str | None]] = []

            class _FakeOpener:
                def open(self, req, timeout=8):
                    seen_urls.append((req.full_url, req.get_header("Authorization")))
                    if "/install_ps3/" in req.full_url:
                        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", http.client.HTTPMessage(), None)
                    return _FakeUrlResp(b"OK")

            with mock.patch("garlic_queue.console_deploy.urllib.request.build_opener", return_value=_FakeOpener()):
                ps3_res = console_deploy.deploy_artifact(
                    s,
                    "ps3",
                    "192.168.1.50",
                    pkg,
                    username="webman",
                    password="secret",
                    trigger_ps3_install=True,
                    dry_run=False,
                    ftp_factory=lambda: _FakeFTP(),
                )
            self.assertIn("/install.ps3", ps3_res["message"])
            self.assertEqual(len(seen_urls), 2)
            self.assertTrue(seen_urls[0][1].startswith("Basic "))

    def test_ps4_deliver_pkg_creates_parent_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "Garlic-Custom.pkg"
            pkg.write_bytes(b"\x7fCNT" + b"\x00" * 128)
            ftp = _FakeFTP(existing_dirs={"/"})
            res = ps4_pkg_builder.deliver_pkg_via_ftp(
                pkg, "192.168.1.20", dry_run=False, ftp_factory=lambda: ftp
            )
            self.assertTrue(res["ok"])
            self.assertTrue(any(m.endswith("pkg") for m in ftp.mkd_calls))
            self.assertIn("Garlic-Custom.pkg", ftp.stored[0][0])


class UsageRouterAndHoldReleaseCliTests(unittest.TestCase):
    def test_routing_separates_ps3_vs_x360_and_saves_tokens(self) -> None:
        router = usage_router.UsageRouter(console_ready={"ps3": True, "x360": False})
        d_ps3 = router.route("verify fctid saturation edge cases on ps3")
        self.assertEqual(d_ps3.tier, usage_router.TIER0_ORACLE)
        self.assertEqual(d_ps3.target_console, "ps3")
        self.assertFalse(d_ps3.hold_recommended)
        self.assertFalse(d_ps3.cross_check)

        d_x360 = router.route("check addc and subfe XER[CA] carry flag")
        self.assertEqual(d_x360.tier, usage_router.TIER0_ORACLE)
        self.assertEqual(d_x360.target_console, "x360")
        self.assertTrue(d_x360.hold_recommended)

        d_x360_live = router.route("check addc XER[CA]", x360_ready=True)
        self.assertFalse(d_x360_live.hold_recommended)

        d_fast = router.route("What does CoD3 sub_82104000 return in r3?")
        self.assertEqual(d_fast.tier, usage_router.TIER1_LOCAL_FAST)
        self.assertEqual(d_fast.enable_thinking, "off")
        self.assertFalse(d_fast.cross_check)

        card = router.compact_handover_card("debug issue", decision=d_x360, findings=["fact 1"], file_refs=["a.py"])
        self.assertLessEqual(len(card), 1200)

    def test_cli_hold_release_and_route(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "data"
            cfg_path = Path(td) / "settings.toml"
            cfg_path.write_text(f'data_dir = "{data_dir.as_posix()}"\n', encoding="utf-8")
            store = queue.JobStore(data_dir)
            job = store.add("qa", {"prompt": "test held x360 job", "hold": False})
            jid = job["id"]

            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                self.assertEqual(cli.main(["--config", str(cfg_path), "hold", jid]), 0)
            self.assertEqual(store.load(jid)["status"], "held")

            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                self.assertEqual(cli.main(["--config", str(cfg_path), "release", jid]), 0)
            self.assertEqual(store.load(jid)["status"], "queued")

            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                self.assertEqual(cli.main(["--config", str(cfg_path), "route", "--json", "check adde XER[CA]"]), 0)
            routed = json.loads(buf.getvalue())
            self.assertEqual(routed["target_console"], "x360")
            self.assertTrue(routed["hold_recommended"])


class Ps3SpuAndCod3OracleDeterministicTests(unittest.TestCase):
    def test_spu_ftz_smax_rtz_determinism(self) -> None:
        eng = ps3_spu_oracle.CellSpuFloat32Engine
        # Denormal flushed to +0.0 on Cell SPU (FTZ)
        self.assertEqual(eng.float_to_spu_bits(1e-40), 0x00000000)
        # +/-inf clamped to +/-Smax (finite extended 0xFF range)
        self.assertEqual(eng.float_to_spu_bits(float("inf")), ps3_spu_oracle.SPU_SMAX_POS_BITS)
        self.assertEqual(eng.float_to_spu_bits(float("-inf")), ps3_spu_oracle.SPU_SMAX_NEG_BITS)
        # FTZ addition + Not assessed stamp until verified on hardware
        self.assertEqual(eng.eval_op_bits("fa", 0x00000001, 0x00000000), 0x00000000)
        ev = ps3_spu_oracle.eval_spu_lanes("fma", [1.5], [2.0], [0.25])
        self.assertEqual(ev.hardware_status, "Not assessed")


if __name__ == "__main__":
    unittest.main()
