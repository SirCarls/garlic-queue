"""Unit tests for the unified OOP MasterKillSwitch and garlic_queue/garlic_suite compatibility."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import killswitch as gq_ks  # noqa: E402
from garlic_suite.core import killswitch as suite_ks  # noqa: E402


class TestUnifiedOopKillswitch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.user_flag = self.root / "user_cfg" / "SUITE_OFF.flag"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_env_off_does_not_falsely_engage(self) -> None:
        ks = gq_ks.MasterKillSwitch(self.root, data_dir=self.data, user_sentinel_path=self.user_flag)
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "off", "GARLIC_SUITE_OFF": "0"}):
            self.assertFalse(ks.is_engaged())
        with mock.patch.dict(os.environ, {"GARLIC_MASTER_OFF": "1"}):
            self.assertTrue(ks.is_engaged())

    def test_hooks_fire_once_until_reset_and_are_thread_safe(self) -> None:
        ks = gq_ks.MasterKillSwitch(self.root, data_dir=self.data, user_sentinel_path=self.user_flag)
        hits: list[int] = []
        lock = threading.Lock()

        def hook() -> None:
            with lock:
                hits.append(1)

        ks.register_shutdown_hook(hook)
        ks.register_shutdown_hook(hook)

        threads = [
            threading.Thread(target=ks.engage, kwargs={"reason": f"t{i}"})
            for i in range(6)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(hits), 1)
        self.assertTrue(ks.stop_event.is_set())

        ks.reset()
        self.assertFalse(ks.stop_event.is_set())
        ks.engage(reason="second_trip")
        self.assertEqual(len(hits), 2)

    @unittest.skipIf(os.name == "nt", "POSIX symlink test")
    def test_symlink_sentinel_is_refused(self) -> None:
        ks = gq_ks.MasterKillSwitch(self.root, data_dir=self.data, user_sentinel_path=self.user_flag)
        victim = self.root / "victim.txt"
        victim.write_text("keep", encoding="utf-8")
        os.symlink(victim, ks.sentinel_path)
        with self.assertRaises(RuntimeError):
            ks.engage(reason="symlink_attack")
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_portable_flag_is_detected_and_cleared(self) -> None:
        ks = gq_ks.MasterKillSwitch(self.root, data_dir=self.data, user_sentinel_path=self.user_flag)
        ks.portable_flag.parent.mkdir(parents=True, exist_ok=True)
        ks.portable_flag.write_text("portable stop\n", encoding="utf-8")
        self.assertTrue(ks.is_engaged())
        self.assertIn("portable stop", ks.reason())
        ks.reset()
        self.assertFalse(ks.portable_flag.exists())
        self.assertFalse(ks.is_engaged())

    def test_guard_decorator_and_context_manager(self) -> None:
        ks = gq_ks.MasterKillSwitch(self.root, data_dir=self.data, user_sentinel_path=self.user_flag)

        @ks.guard("deploy_pkg")
        def work() -> str:
            return "ok"

        self.assertEqual(work(), "ok")
        ks.engage(reason="thermal")
        with self.assertRaises(gq_ks.KillswitchEngaged) as ctx:
            work()
        self.assertIsNotNone(ctx.exception.status)
        self.assertEqual(ctx.exception.status.reason, "thermal")

        with self.assertRaises(gq_ks.KillswitchEngaged):
            with ks.guarded("step"):
                pass

    def test_suite_shim_and_legacy_facade_agree(self) -> None:
        s = SimpleNamespace(base_dir=str(self.root), data_path=self.data)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GARLIC_MASTER_OFF", None)
            os.environ.pop("GARLIC_SUITE_OFF", None)
            gq_ks.engage(s, why="facade trip")
            suite_inst = suite_ks.MasterKillSwitch(self.root, user_sentinel_path=self.user_flag)
            self.assertTrue(suite_inst.is_off())
            with self.assertRaises(suite_ks.KillswitchEngaged):
                suite_inst.assert_running()
            gq_ks.clear(s)
            self.assertFalse(suite_inst.is_off())


if __name__ == "__main__":
    unittest.main()
