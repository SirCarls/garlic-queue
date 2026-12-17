"""Unit tests for emergency Killswitch, fleet budgets/badges, multi-console non-collision, remote deploy, and handoff workflows."""
from __future__ import annotations

import ftplib
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from garlic_queue import (  # noqa: E402
    cli,
    config,
    console_deploy,
    consoles,
    dashboard_tab,
    fleet,
    handoff_workflow,
    keys,
    killswitch,
)


class KillswitchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg_path = self.root / "settings.toml"
        self.cfg_path.write_text('base_url = "http://127.0.0.1:8080"\n', encoding="utf-8")
        self.s = config.Settings(
            base_url="http://127.0.0.1:8080",
            base_dir=str(self.root),
            data_dir=str(self.root / "data"),
            source=str(self.cfg_path),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_engage_assert_and_clear(self) -> None:
        with mock.patch("garlic_queue.config.app_home", return_value=self.root):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GARLIC_MASTER_OFF", None)
                os.environ.pop("GARLIC_SUITE_OFF", None)
                self.assertFalse(killswitch.is_engaged(self.s))

                extra_stop = self.root / "jobs" / "STOP"
                st = killswitch.engage(self.s, why="emergency test", extra_stop_files=[extra_stop])
                self.assertTrue(st["engaged"])
                self.assertEqual(st["state"], "kill")
                self.assertTrue(extra_stop.is_file())
                self.assertTrue((self.root / "data" / "MASTER_OFF").is_file())
                self.assertTrue((self.root / "data" / "STOP").is_file())
                self.assertTrue((self.root / "SUITE_OFF.flag").is_file())

                with self.assertRaises(killswitch.KillswitchEngaged):
                    killswitch.assert_active(self.s, "send prompt")

                st2 = killswitch.clear(self.s, extra_stop_files=[extra_stop])
                self.assertFalse(st2["engaged"])
                self.assertFalse(extra_stop.exists())

    def test_env_var_keeps_killswitch_active(self) -> None:
        with mock.patch("garlic_queue.config.app_home", return_value=self.root):
            with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
                self.assertTrue(killswitch.is_engaged(self.s))
                with self.assertRaises(killswitch.KillswitchEngaged):
                    killswitch.assert_active(self.s, "run queue")


class FleetAndConsolesTests(unittest.TestCase):
    def test_symbols_and_memory_budgets(self) -> None:
        for st, expect_substr in (
            ("online", "[ON]"),
            ("busy", "[RUN]"),
            ("cooling", "[COOL]"),
            ("ram-low", "[RAM]"),
            ("warn", "[WARN]"),
            ("offline", "[OFF]"),
            ("kill", "[KILL]"),
            ("idle", "[IDLE]"),
        ):
            badge, _lvl, _desc = fleet.symbol_for(st)
            self.assertIn(expect_substr, badge)

        igpu_budget = fleet.safe_memory_budget(16384, machine_type="laptop_igpu")
        self.assertGreater(igpu_budget["max_commit_mb"], 2000)
        self.assertLessEqual(igpu_budget["max_commit_mb"], 16384)
        self.assertGreater(igpu_budget["min_free_ram_mb"], 0)
        self.assertEqual(igpu_budget["recommended_ctx"], 8192)
        self.assertIn("integrated", igpu_budget["profile_title"].lower())

        ps4_budget = fleet.safe_memory_budget(8192, machine_type="ps4")
        self.assertGreaterEqual(ps4_budget["min_free_ram_mb"], 1024)
        self.assertLess(ps4_budget["max_commit_mb"], 8192)
        self.assertLessEqual(ps4_budget["recommended_ctx"], 4096)

    def test_unlimited_consoles_non_collision_and_private_keys(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = root / "settings.toml"
            cfg.write_text('base_url = "http://127.0.0.1:8080"\n', encoding="utf-8")
            with mock.patch("garlic_queue.keys.keys_folder", return_value=root / "privkeys"):
                config.set_console_value_in_file(cfg, "ps3_a", "type", "ps3")
                config.set_console_value_in_file(cfg, "ps3_a", "label", "PS3 #1")
                config.set_console_value_in_file(cfg, "ps3_a", "url", "http://192.168.1.50:6400")
                config.set_console_value_in_file(cfg, "ps3_b", "type", "ps3")
                config.set_console_value_in_file(cfg, "ps3_b", "label", "PS3 #2")
                config.set_console_value_in_file(cfg, "ps3_b", "url", "http://192.168.1.60:6400")
                keys.save_console_key(cfg, "test-console-key-abcdef", "ps3_a")

            cfg_text = cfg.read_text(encoding="utf-8")
            self.assertNotIn("test-console-key-abcdef", cfg_text)

            s = config.load(str(cfg), environ={})
            all_c = consoles.all_consoles(s, environ={})
            self.assertIn("ps3_a", all_c)
            self.assertIn("ps3_b", all_c)
            self.assertEqual(consoles.detect_conflicts(s, environ={}), [])

            config.set_console_value_in_file(cfg, "ps3_dup", "type", "ps3")
            config.set_console_value_in_file(cfg, "ps3_dup", "url", "http://192.168.1.50:6400")
            s2 = config.load(str(cfg), environ={})
            conflicts = consoles.detect_conflicts(s2, environ={})
            self.assertTrue(any("192.168.1.50:6400" in c for c in conflicts))


class ConsoleDeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.s = config.Settings(base_dir=str(self.root), data_dir=str(self.root / "data"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_lan_only_and_safety_guards(self) -> None:
        xex = self.root / "x360_oracle.xex"
        xex.write_bytes(b"XEX2" + b"\x00" * 60)

        with self.assertRaises(ValueError):
            console_deploy.deploy_artifact(self.s, "x360", "8.8.8.8", xex, dry_run=True)

        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/Hdd1", "default.xex", console_type="x360")

        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/dev_flash/sys", "test.elf", console_type="ps3")

        with self.assertRaises(ValueError):
            console_deploy.validate_remote_target("/Hdd1/Apps/GarlicOracle", "updflash.bin", console_type="x360")

        res = console_deploy.deploy_artifact(self.s, "x360", "192.168.1.60", xex, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry-run")
        self.assertIn("XEX2", res["message"])

    def test_mocked_ftp_xex_deploy_and_killswitch_block(self) -> None:
        xex = self.root / "x360_oracle.xex"
        xex.write_bytes(b"XEX2" + b"\x00" * 60)

        stored = {}

        class FakeFTP:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def connect(self, host, port, timeout=20):
                stored["connect"] = (host, port)

            def login(self, user, pwd):
                stored["login"] = user

            def cwd(self, d):
                pass

            def mkd(self, d):
                pass

            def storbinary(self, cmd, fobj, blocksize=65536):
                stored["cmd"] = cmd
                stored["bytes"] = fobj.read()

        with mock.patch("garlic_queue.config.app_home", return_value=self.root):
            with mock.patch.object(ftplib, "FTP", FakeFTP):
                out = console_deploy.deploy_artifact(
                    self.s, "x360", "192.168.1.60", xex, remote_dir="/Hdd1/Apps/GarlicOracle", dry_run=False
                )
            self.assertTrue(out["ok"])
            self.assertEqual(stored["connect"], ("192.168.1.60", 21))
            self.assertEqual(stored["cmd"], "STOR x360_oracle.xex")

            killswitch.engage(self.s, why="block deploy")
            try:
                with self.assertRaises(killswitch.KillswitchEngaged):
                    console_deploy.deploy_artifact(self.s, "x360", "192.168.1.60", xex, dry_run=True)
            finally:
                killswitch.clear(self.s)


class HandoffWorkflowAndSnapshotTests(unittest.TestCase):
    def test_workflows_batch_queue_and_dashboard_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            st_file = root / "worker" / "status.json"
            st_file.parent.mkdir(parents=True)
            st_file.write_text('{"state": "running", "title": "Decomp Wave", "done": 4, "total": 10}', encoding="utf-8")
            s = config.Settings(
                base_dir=str(root),
                data_dir=str(root / "data"),
                status_files=[str(st_file)],
            )
            with mock.patch("garlic_queue.config.app_home", return_value=root), \
                 mock.patch("garlic_queue.handoff_workflow._find_workspace_root", return_value=None), \
                 mock.patch("garlic_queue.zim_manager.auto_gvfs_wiki_dirs", return_value=[]):
                wfs = handoff_workflow.list_workflows(s)
                self.assertEqual(len(wfs), 1)
                self.assertEqual(wfs[0].state, "running")

                created = handoff_workflow.queue_handoff_jobs(
                    s, [{"prompt": "Explain addi r3, r4, 1", "name": "Handoff 1", "wiki": False}]
                )
                self.assertEqual(len(created), 1)

                import contextlib
                import io
                snap = dashboard_tab.dashboard_snapshot(s, check_live=False)
                self.assertFalse(snap["killswitch"]["engaged"])
                self.assertEqual(snap["queue_counts"].get("queued"), 1)

                # CLI fleet & killswitch smoke checks
                cfg = root / "settings.toml"
                cfg.write_text('base_url = "http://127.0.0.1:8080"\nstatus_files = ["worker/status.json"]\n', encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(cli.main(["--config", str(cfg), "fleet", "--offline", "--json"]), 0)
                    self.assertEqual(cli.main(["--config", str(cfg), "killswitch", "on"]), 0)
                    self.assertEqual(cli.main(["--config", str(cfg), "killswitch", "status"]), 1)
                    self.assertEqual(cli.main(["--config", str(cfg), "killswitch", "off"]), 0)


if __name__ == "__main__":
    unittest.main()
