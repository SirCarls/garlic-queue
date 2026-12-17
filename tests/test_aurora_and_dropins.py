"""Unit tests for Aurora delivery and drop-in oracle modules (Dec 15 garlic-queue-app compatible)."""
from __future__ import annotations

import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from typing import Any
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from garlic_queue import (
        aurora_deliver,
        oracle_toggle,
        overnight_queue_dedup,
        pc_oracle_client,
    )
    from garlic_queue.extended_modules import x360_aurora_oracle_mod
except ImportError:
    import aurora_deliver
    import oracle_toggle
    import overnight_queue_dedup
    import pc_oracle_client
    import x360_aurora_oracle_mod


class _FakeFTP:
    def __init__(self) -> None:
        self.connected = None
        self.logged_in = None
        self.pasv = None
        self.files: dict[str, bytes] = {}
        self.site_cmds: list[str] = []
        self.renamed: list[tuple[str, str]] = []

    def __enter__(self) -> "_FakeFTP":
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def connect(self, host: str, port: int, timeout: float = 30.0) -> None:
        self.connected = (host, port)

    def login(self, user: str = "anonymous", passwd: str = "") -> None:
        self.logged_in = (user, passwd)

    def set_pasv(self, val: bool) -> None:
        self.pasv = val

    def cwd(self, path: str) -> None:
        pass

    def mkd(self, path: str) -> None:
        pass

    def storbinary(self, cmd: str, fp: Any, blocksize: int = 8192, callback: Any = None) -> None:
        target = cmd.split(" ", 1)[1]
        buf = bytearray()
        while True:
            chunk = fp.read(blocksize)
            if not chunk:
                break
            buf.extend(chunk)
            if callback:
                callback(chunk)
        self.files[target] = bytes(buf)

    def size(self, path: str) -> int:
        return len(self.files[path])

    def delete(self, path: str) -> None:
        self.files.pop(path, None)

    def rename(self, src: str, dst: str) -> None:
        self.renamed.append((src, dst))
        if src in self.files:
            self.files[dst] = self.files.pop(src)

    def sendcmd(self, cmd: str) -> str:
        self.site_cmds.append(cmd)
        return f"200 OK {cmd}"


class _FakeHttpResp:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._buf = io.BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHttpResp":
        return self

    def __exit__(self, *args: object) -> None:
        pass


class _FakeNovaOpener:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, bytes | None]] = []

    def open(self, req: Any, timeout: float = 8.0) -> _FakeHttpResp:
        url = req.full_url
        body = req.data
        self.requests.append((req.get_method(), url, body))
        if url.endswith("/authenticate"):
            return _FakeHttpResp(200, json.dumps({"token": "fake-jwt-token"}).encode("utf-8"))
        if url.endswith("/title/launch"):
            return _FakeHttpResp(200, json.dumps({"ok": True}).encode("utf-8"))
        if url.endswith("/temperature"):
            return _FakeHttpResp(200, json.dumps({"cpu": 58, "gpu": 61}).encode("utf-8"))
        return _FakeHttpResp(200, json.dumps({"status": "ok"}).encode("utf-8"))


class TestAuroraAndDropins(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.xex = self.tmp_path / "default.xex"
        self.xex.write_bytes(
            b"XEX2" + struct.pack(">5I", 0x1, 0x2000, 0, 0x100, 1) + struct.pack(">2I", 0x00010100, 0x82000000)
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_aurora_blocks_root_default_xex_and_flash_files(self) -> None:
        with self.assertRaises(ValueError):
            aurora_deliver.validate_x360_remote_path("/Hdd1", "default.xex")
        with self.assertRaises(ValueError):
            aurora_deliver.validate_x360_remote_path("/Hdd1/Apps/Test", "updflash.bin")
        with self.assertRaises(ValueError):
            aurora_deliver.validate_private_lan_ip("8.8.8.8")

    def test_aurora_ftp_upload_and_nova_launch(self) -> None:
        fake_ftp = _FakeFTP()
        fake_nova = _FakeNovaOpener()
        res = aurora_deliver.deliver_and_optionally_launch(
            "192.168.1.60",
            self.xex,
            remote_dir="/Hdd1/Apps/MyHomebrew",
            launch_after_upload=True,
            dry_run=False,
            ftp_factory=lambda: fake_ftp,
            nova_opener=fake_nova,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(fake_ftp.logged_in, ("xboxftp", "xboxftp"))
        self.assertIn("/Hdd1/Apps/MyHomebrew/default.xex", fake_ftp.files)
        self.assertTrue(res["launch"]["ok"])
        self.assertEqual(res["launch"]["payload"]["path"], r"Hdd1:\Apps\MyHomebrew")
        self.assertEqual(res["launch"]["payload"]["exec"], "default.xex")

    def test_aurora_quarantine_stale_hdd_xenon_elf(self) -> None:
        fake_ftp = _FakeFTP()
        res = aurora_deliver.AuroraFtpClient(
            "192.168.1.60", ftp_factory=lambda: fake_ftp
        ).quarantine_hdd_xenon_elf(confirmed=True)
        self.assertTrue(res["ok"])
        self.assertEqual(fake_ftp.renamed, [("/Hdd1/xenon.elf", "/Hdd1/xenon.elf.bak")])

    def test_oracle_toggle_defaults_off_and_passthrough(self) -> None:
        tog = oracle_toggle.OracleToggle(self.tmp_path / "toggle.json")
        self.assertFalse(tog.enabled)
        d_off = tog.evaluate("x360", job_spec={"op": "addc"})
        self.assertFalse(d_off.allow_hardware_call)
        self.assertEqual(d_off.status, "Not assessed")
        self.assertTrue(d_off.passthrough)

        tog.set_enabled(True)
        d_on = tog.evaluate("x360", job_spec={"op": "addc"}, console_online=True)
        self.assertTrue(d_on.allow_hardware_call)
        self.assertEqual(d_on.status, "passthrough")

    def test_overnight_dedup_and_not_assessed_replay(self) -> None:
        items = [
            {"target": "x360", "op": "addc", "inputs": {"a": 1, "b": 2}, "hardware_status": "Not assessed"},
            {"target": "x360", "op": "addc", "inputs": {"b": 2, "a": 1}, "hardware_status": "Not assessed"},
            {"target": "ps3", "op": "fadds", "inputs": {"a": 1.0}, "status": "done"},
        ]
        deduped, summary = overnight_queue_dedup.deduplicate_items(items)
        self.assertEqual(summary.unique_kept, 2)
        self.assertEqual(summary.duplicates_dropped, 1)

        replay = overnight_queue_dedup.extract_not_assessed_replay(items, target_filter="x360")
        self.assertEqual(len(replay), 1)
        self.assertEqual(replay[0]["status"], "queued")
        self.assertFalse(replay[0]["hold"])

    def test_pc_oracle_client_refuses_silent_x360_substitution(self) -> None:
        cli = pc_oracle_client.PcOracleClient("127.0.0.1", port=8083)
        res = cli.exec_op("addc", {"ra": 1, "rb": 2}, requested_target="x360")
        self.assertFalse(res.ok)
        self.assertEqual(res.status, "Not assessed")
        self.assertIn("Refused silent substitution", res.reason)

    def test_x360_xenos_module_contract_and_math(self) -> None:
        self.assertIsNone(x360_aurora_oracle_mod.check(None))
        h = x360_aurora_oracle_mod.helper(None)
        self.assertIsNotNone(h)
        self.assertEqual(h.word, "X360XENOS")
        self.assertIn("1.0", h.run("7e3 0x180"))
        self.assertAlmostEqual(
            x360_aurora_oracle_mod.call("x360_xenos_reference", {"action": "7e3", "value": "0x180"})["float"],
            1.0,
            places=6,
        )
        self.assertEqual(x360_aurora_oracle_mod.xenos_endian_swap(b"\x01\x02\x03\x04", "8IN32"), b"\x04\x03\x02\x01")
        self.assertEqual(x360_aurora_oracle_mod.xenos_endian_swap(b"\x01\x02\x03\x04", "8IN16"), b"\x02\x01\x04\x03")
        t3d = x360_aurora_oracle_mod.xenos_tile_offset_3d(1, 0, 0, 64, 64, 4)
        self.assertEqual(t3d["byte_offset"], 4)

        xex_info = x360_aurora_oracle_mod.inspect_xex2_header(self.xex)
        self.assertEqual(xex_info["magic"], "XEX2")
        self.assertEqual(xex_info["optional_headers"][0]["name"], "ENTRY_POINT")

        buf = bytes(range(32))
        ref = x360_aurora_oracle_mod.vmx128_lvlx_lvrx_reference(buf, 3)
        self.assertIn("Software Reference", ref["provenance"])
        self.assertTrue(ref["lvlx_hex"].startswith("030405"))
        self.assertTrue(ref["lvrx_hex"].endswith("000102"))


if __name__ == "__main__":
    unittest.main()
