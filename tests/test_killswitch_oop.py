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

    def test_persistent_toggle_survives_relaunch_and_blocks_http_and_runner(self) -> None:
        from garlic_queue import consoles, fleet, gui
        from garlic_queue.config import Settings

        s1 = Settings(base_dir=str(self.root), data_dir=str(self.data), ps3_url="http://192.168.1.124:8080")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GARLIC_MASTER_OFF", None)
            os.environ.pop("GARLIC_SUITE_OFF", None)

            # Toggle ON
            st_on = gq_ks.toggle(s1, enabled=True, why="persist test")
            self.assertTrue(st_on["engaged"])
            self.assertTrue((self.data / "MASTER_OFF").is_file())
            self.assertTrue((self.data / "STOP").is_file())

            # Simulate fresh app launch with brand-new Settings object
            s2 = Settings(base_dir=str(self.root), data_dir=str(self.data), ps3_url="http://192.168.1.124:8080")
            self.assertTrue(gq_ks.is_engaged(s2))
            self.assertEqual(gq_ks.reason(s2), "persist test")

            # console_status must return kill without hitting opener
            def _boom(*_a, **_kw):
                raise AssertionError("HTTP opener must not be called while Killswitch is ON!")

            cst = consoles.console_status(s2, "ps3", opener=_boom)
            self.assertEqual(cst["state"], "kill")

            # fleet_summary(check_live=True) must force check_live=False (zero HTTP)
            with mock.patch("garlic_queue.consoles.console_status", side_effect=_boom):
                fs = fleet.fleet_summary(s2, check_live=True)
            self.assertTrue(fs["killswitch"]["engaged"])

            # WindowRunner.start() must refuse and leave data/STOP intact
            wr = gui.WindowRunner(lambda: s2, lambda _m: None)
            with mock.patch("garlic_queue.gui.threading.Thread") as m_thread:
                msg = wr.start()
                self.assertIn("Killswitch is ON", msg)
                m_thread.assert_not_called()
                self.assertTrue((self.data / "STOP").is_file())

            # Toggle OFF -> fresh launch sees armed state
            st_off = gq_ks.toggle(s2, enabled=False)
            self.assertFalse(st_off["engaged"])
            s3 = Settings(base_dir=str(self.root), data_dir=str(self.data))
            self.assertFalse(gq_ks.is_engaged(s3))

    def test_engage_aborts_active_http_ftp_subprocess_and_releases_ram(self) -> None:
        import subprocess
        import sys

        closed = []

        class _FakeSock:
            def shutdown(self, _how):
                closed.append("sock_shutdown")

            def close(self):
                closed.append("sock_close")

        class _FakeFTP:
            def __init__(self):
                self.sock = _FakeSock()

            def close(self):
                closed.append("ftp_close")

        class _FakeHTTPResp:
            def close(self):
                closed.append("http_close")

        cache_cleared = []
        gq_ks.register_memory_releaser(lambda: cache_cleared.append("cleared"))

        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            t_ftp = gq_ks.register_transfer(_FakeFTP(), label="ftp://test", kind="ftp")
            t_http = gq_ks.register_transfer(_FakeHTTPResp(), label="http://test", kind="http")
            t_proc = gq_ks.register_transfer(proc, label="subproc:sleep", kind="subprocess")
            self.assertGreaterEqual(gq_ks.active_transfer_count(), 3)

            s = SimpleNamespace(base_dir=str(self.root), data_path=self.data)
            res = gq_ks.engage(s, why="abort test")

            self.assertGreaterEqual(res["aborted_transfers"], 3)
            self.assertEqual(gq_ks.active_transfer_count(), 0)
            self.assertIn("sock_shutdown", closed)
            self.assertIn("sock_close", closed)
            self.assertIn("ftp_close", closed)
            self.assertIn("http_close", closed)
            self.assertIsNotNone(proc.poll(), "Subprocess must be terminated when Killswitch engages")
            self.assertIn("cleared", cache_cleared)
            self.assertIn("memory_released", res)
            self.assertGreaterEqual(res["memory_released"]["released_caches"], 1)
            gq_ks.clear(s)
        finally:
            gq_ks.unregister_transfer(proc)
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)

    def test_mid_flight_http_aborts_immediately_before_headers(self) -> None:
        import http.server
        import threading
        import time
        import urllib.request
        from garlic_queue import client as gq_client

        release_srv = threading.Event()

        class _SlowHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                release_srv.wait(timeout=10.0)
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"late")
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), _SlowHandler)
        port = srv.server_address[1]
        srv_t = threading.Thread(target=srv.handle_request, daemon=True)
        srv_t.start()

        s = SimpleNamespace(base_dir=str(self.root), data_path=self.data)
        err_box: list[BaseException] = []

        def _fetch():
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}/slow", method="GET")
                with gq_client._default_open(req, timeout=10) as r:
                    r.read()
            except BaseException as exc:  # noqa: BLE001
                err_box.append(exc)

        t0 = time.monotonic()
        fetch_t = threading.Thread(target=_fetch, daemon=True)
        fetch_t.start()
        time.sleep(0.15)
        try:
            gq_ks.engage(s, why="mid-flight http abort")
            fetch_t.join(timeout=2.5)
            elapsed = time.monotonic() - t0
            self.assertFalse(fetch_t.is_alive(), "Blocked HTTP request did not abort on Killswitch!")
            self.assertLess(elapsed, 2.5)
            self.assertTrue(err_box, "Expected an exception when HTTP socket was aborted")
        finally:
            release_srv.set()
            gq_ks.clear(s)
            srv.server_close()

    def test_ftp_finalize_never_deletes_console_binary_when_killswitch_trips(self) -> None:
        from garlic_queue import console_deploy
        from garlic_queue.config import Settings

        s = Settings(base_dir=str(self.root), data_dir=str(self.data))
        elf = self.root / "xenon.elf"
        elf.write_bytes(b"\x7fELF" + b"\x00" * 1024)
        deleted: list[str] = []
        renamed: list[tuple[str, str]] = []

        class _FakeFTP:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def connect(self, *_a, **_kw):
                pass

            def set_pasv(self, *_a):
                pass

            def login(self, *_a):
                pass

            def cwd(self, *_a):
                pass

            def storbinary(self, _cmd, fp, blocksize=65536, callback=None):
                data = fp.read()
                if callback:
                    callback(data)
                # Trip killswitch right after upload finishes, BEFORE finalize delete+rename
                gq_ks.engage(s, why="mid-finalize trip")

            def retrlines(self, _cmd, cb):
                cb("-rw-r--r-- 1 user group 1028 Jan 1 00:00 xenon.elf.part")

            def delete(self, name):
                deleted.append(name)

            def rename(self, a, b):
                renamed.append((a, b))

        try:
            with self.assertRaises(gq_ks.KillswitchEngaged):
                console_deploy.deploy_artifact(
                    s,
                    "x360",
                    "192.168.1.113",
                    elf,
                    remote_dir="/Usb0",
                    remote_filename="xenon.elf",
                    dry_run=False,
                    ftp_factory=_FakeFTP,
                )
            self.assertNotIn("xenon.elf", deleted, "Existing working console binary must NEVER be deleted on killswitch!")
            self.assertEqual(renamed, [])
        finally:
            gq_ks.clear(s)

    def test_runner_refuses_start_and_preserves_stop_file_when_killswitch_on(self) -> None:
        from garlic_queue import queue as job_queue
        from garlic_queue.config import Settings

        s = Settings(base_dir=str(self.root), data_dir=str(self.data))
        store = job_queue.JobStore(s.data_path)
        j = store.add("qa", {"prompt": "hello", "name": "blocked-job"})
        gq_ks.engage(s, why="runner guard")
        try:
            runner = job_queue.Runner(s, client=object(), store=store, log=lambda _m: None)
            steps = runner.run(once=True)
            self.assertEqual(steps, 0)
            self.assertTrue(store.stop_file.is_file(), "Runner.run() must not delete data/STOP when Killswitch is ON!")
            self.assertEqual(store.load(j["id"])["status"], "queued")
        finally:
            gq_ks.clear(s)

    def test_per_console_killswitch_oop_isolation_persistence_and_queue(self) -> None:
        from garlic_queue import consoles, fleet, queue as job_queue
        from garlic_queue.config import Settings

        s1 = Settings(
            base_dir=str(self.root),
            data_dir=str(self.data),
            ps3_url="http://192.168.1.124:8080",
            x360_url="http://192.168.1.113:8080",
        )
        # Path-traversal console_id must be rejected
        with self.assertRaises(ValueError):
            gq_ks.normalize_console_id("../evil")

        # Register transfers for x360, ps3, and an untagged LLM
        aborted: list[str] = []
        tok_x = gq_ks.register_transfer(lambda: aborted.append("x360"), label="x360-ftp", kind="ftp", console_id="x360")
        tok_p = gq_ks.register_transfer(lambda: aborted.append("ps3"), label="ps3-http", kind="http", console_id="ps3")
        tok_l = gq_ks.register_transfer(lambda: aborted.append("llm"), label="llm-http", kind="http")
        try:
            # Engage ONLY x360 via OOP ConsoleKillSwitch
            xks = gq_ks.console_killswitch(s1, "x360")
            res = xks.engage(reason="x360 maintenance")
            self.assertTrue(res["engaged"] and res["individual"] and not res["global_engaged"])
            self.assertEqual(res["aborted_transfers"], 1)
            self.assertEqual(aborted, ["x360"], "Only x360 transfers should be aborted!")
            self.assertEqual(gq_ks.active_transfer_count("x360"), 0)
            self.assertEqual(gq_ks.active_transfer_count("ps3"), 1)

            # Simulate fresh relaunch: x360 stays ON, ps3 stays OFF
            s2 = Settings(
                base_dir=str(self.root),
                data_dir=str(self.data),
                ps3_url="http://192.168.1.124:8080",
                x360_url="http://192.168.1.113:8080",
            )
            self.assertTrue(gq_ks.is_console_engaged(s2, "x360"))
            self.assertFalse(gq_ks.is_console_engaged(s2, "ps3"))
            self.assertEqual(gq_ks.engaged_consoles(s2), ["x360"])

            # console_status for x360 returns kill without HTTP
            def _boom(*_a, **_kw):
                raise AssertionError("HTTP opener must not be called for killswitched console!")

            self.assertEqual(consoles.console_status(s2, "x360", opener=_boom)["state"], "kill")

            # fleet_summary marks x360 killswitched while ps3 stays non-kill
            fs = fleet.fleet_summary(s2, check_live=False)
            by_id = {o["id"]: o for o in fs["oracles"]}
            self.assertTrue(by_id["x360"]["killswitch_engaged"])
            self.assertTrue(by_id["x360"]["killswitch_individual"])
            self.assertFalse(by_id["ps3"]["killswitch_engaged"])

            # Queue Runner runs ps3 job while deferring x360 job safely
            store = job_queue.JobStore(s2.data_path)
            j_x = store.add("cod3_oracle", {"name": "X360-job", "suite": "cod3", "mode": "x360"})
            j_p = store.add("cod3_oracle", {"name": "PS3-job", "suite": "cod3", "mode": "ps3"})

            def _fake_step(self_task, state, _llm):
                state["status"] = "done"

            with mock.patch("garlic_queue.tasks.cod3_oracle.Cod3OracleTask.step", _fake_step):
                runner = job_queue.Runner(s2, client=object(), store=store, log=lambda _m: None)
                runner.run(once=True)

            self.assertEqual(store.load(j_p["id"])["status"], "done")
            self.assertEqual(store.load(j_x["id"])["status"], "queued")

            # Global Master Killswitch overrides ps3 too (individual=False, global_engaged=True)
            gq_ks.engage(s2, why="global override")
            pst = gq_ks.console_status(s2, "ps3")
            self.assertTrue(pst["engaged"])
            self.assertFalse(pst["individual"])
            self.assertTrue(pst["global_engaged"])
            gq_ks.clear(s2)

            # Clear x360 individually -> both armed again
            gq_ks.toggle_console(s2, "x360", enabled=False)
            self.assertFalse(gq_ks.is_console_engaged(s2, "x360"))
            self.assertEqual(gq_ks.engaged_consoles(s2), [])
        finally:
            gq_ks.unregister_transfer(tok_x)
            gq_ks.unregister_transfer(tok_p)
            gq_ks.unregister_transfer(tok_l)
            gq_ks.clear_console(s1, "x360")
            gq_ks.clear(s1)

    def test_multiple_same_console_parallel_queue_failover_and_fleet_deploy(self) -> None:
        import threading
        import time
        from garlic_queue import console_deploy, consoles, queue as job_queue
        from garlic_queue.config import Settings

        s = Settings(
            base_dir=str(self.root),
            data_dir=str(self.data),
            ps3_url="http://192.168.1.50:8080",
            consoles={
                "ps3_2": {
                    "type": "ps3",
                    "label": "PS3 (#2)",
                    "url": "http://192.168.1.51:8080",
                    "enabled": True,
                }
            },
        )
        fl = consoles.ConsoleFleet(s)
        self.assertEqual([u.id for u in fl.by_family("ps3")], ["ps3", "ps3_2"])

        # 1. Parallel execution of 2 generic PS3 jobs across ps3 and ps3_2
        store = job_queue.JobStore(s.data_path)
        j1 = store.add("cod3_oracle", {"name": "PS3-A", "suite": "cod3", "mode": "ps3"})
        j2 = store.add("cod3_oracle", {"name": "PS3-B", "suite": "cod3", "mode": "ps3"})

        lock = threading.Lock()
        active_units: set[str] = set()
        seen_units: set[str] = set()
        max_parallel = 0

        def _fake_step(self_task, state, _llm):
            nonlocal max_parallel
            uid = state.get("assigned_console_id") or ""
            with lock:
                active_units.add(uid)
                seen_units.add(uid)
                max_parallel = max(max_parallel, len(active_units))
            time.sleep(0.08)
            with lock:
                active_units.discard(uid)
            state["status"] = "done"

        with mock.patch("garlic_queue.tasks.cod3_oracle.Cod3OracleTask.step", _fake_step):
            job_queue.Runner(s, client=object(), store=store, log=lambda _m: None).run(once=True)

        self.assertEqual(seen_units, {"ps3", "ps3_2"})
        self.assertGreaterEqual(max_parallel, 2, "Two PS3 units should run 2 PS3 jobs in parallel!")

        # 2. Killswitch ps3 -> generic PS3 job fails over to ps3_2, pinned ps3 job stays queued
        gq_ks.toggle_console(s, "ps3", enabled=True, why="ps3 maintenance")
        try:
            j_gen = store.add("cod3_oracle", {"name": "PS3-Gen", "suite": "cod3", "mode": "ps3"})
            j_pin = store.add("cod3_oracle", {"name": "PS3-Pinned", "suite": "cod3", "mode": "ps3", "console_id": "ps3"})
            ran_on: list[str] = []

            def _fake_step2(self_task, state, _llm):
                ran_on.append(state.get("assigned_console_id") or "")
                state["status"] = "done"

            with mock.patch("garlic_queue.tasks.cod3_oracle.Cod3OracleTask.step", _fake_step2):
                job_queue.Runner(s, client=object(), store=store, log=lambda _m: None).run(once=True)

            self.assertEqual(ran_on, ["ps3_2"])
            self.assertEqual(store.load(j_gen["id"])["status"], "done")
            self.assertEqual(store.load(j_pin["id"])["status"], "queued")

            # 3. deploy_to_fleet skips halted ps3 and dry-runs ps3_2 cleanly
            pkg = self.root / "oracle.pkg"
            pkg.write_bytes(b"\x7fPKG" + b"\x00" * 256)
            fres = console_deploy.deploy_to_fleet(s, "ps3", pkg, dry_run=True)
            self.assertTrue(fres["results"]["ps3"]["skipped"])
            self.assertTrue(fres["results"]["ps3_2"]["ok"])

            # 4. Duplicate-IP alias pointing to a halted unit must NOT bypass that unit's killswitch
            s_dup = Settings(
                base_dir=str(self.root),
                data_dir=str(self.data),
                ps3_url="http://192.168.1.50:8080",
                consoles={
                    "ps3_alias": {
                        "type": "ps3",
                        "label": "PS3 Alias",
                        "url": "http://192.168.1.50:8080",
                        "enabled": True,
                    }
                },
            )
            fres_dup = console_deploy.deploy_to_fleet(s_dup, "ps3", pkg, dry_run=True)
            self.assertTrue(fres_dup["results"]["ps3"]["skipped"])
            self.assertTrue(fres_dup["results"]["ps3_alias"]["skipped"])
            self.assertIn("halted by PS3", fres_dup["results"]["ps3_alias"]["reason"])

            # 5. Global Master Killswitch fails deploy_to_fleet closed immediately
            gq_ks.engage(s, why="global fleet halt")
            try:
                with self.assertRaises(gq_ks.KillswitchEngaged):
                    console_deploy.deploy_to_fleet(s, "ps3", pkg, dry_run=True)
            finally:
                gq_ks.clear(s)
        finally:
            gq_ks.clear_console(s, "ps3")

    def test_oop_deployer_workflow_manager_and_dashboard_controller(self) -> None:
        from garlic_queue import console_deploy, dashboard_tab, handoff_workflow
        from garlic_queue.config import Settings

        s = Settings(
            base_dir=str(self.root),
            data_dir=str(self.data),
            ps3_url="http://192.168.1.50:8080",
        )
        # ConsoleDeployer & FleetDeployer
        pkg = self.root / "demo.pkg"
        pkg.write_bytes(b"\x7fPKG" + b"\x00" * 128)
        cd = console_deploy.ConsoleDeployer(s, "ps3", "192.168.1.50", console_id="ps3")
        self.assertEqual(cd.plan(pkg).console_type, "ps3")
        self.assertTrue(cd.deploy(pkg, dry_run=True)["ok"])
        fd = console_deploy.FleetDeployer(s, "ps3")
        self.assertTrue(fd.deploy(pkg, dry_run=True)["ok"])

        # WorkflowManager & DashboardController headless
        wm = handoff_workflow.WorkflowManager(s)
        self.assertIsInstance(wm.list(probe_subprocesses=False), list)
        ctrl = dashboard_tab.DashboardController(lambda: s, on_start_queue=lambda: "Started!")
        self.assertEqual(ctrl.start_queue(), "Started!")
        res_on = ctrl.engage_killswitch(async_stop_scripts=False)
        self.assertTrue(res_on["engaged"])
        with self.assertRaises(gq_ks.KillswitchEngaged):
            ctrl.start_queue()
        res_off = ctrl.reset_killswitch()
        self.assertFalse(res_off["engaged"])

        # FleetMonitor, ZimManager & ConsoleStudioController (headless)
        from garlic_queue import consoles_tab, fleet, zim_manager

        fm = fleet.FleetMonitor(s)
        self.assertIn("oracles", fm.summary(check_live=False))
        self.assertIn("total_mb", fm.local_memory())

        zm = zim_manager.ZimManager(s)
        self.assertIsInstance(zm.discover(include_gvfs=False), list)

        cfg_file = self.root / "settings.toml"
        cfg_file.write_text('ps3_url = "http://192.168.1.50:8080"\n', encoding="utf-8")
        sc = consoles_tab.ConsoleStudioController(lambda: s, cfg_file)
        new_id, new_url = sc.add_unit("ps3", "192.168.1.51")
        self.assertEqual(new_id, "ps3_2")
        self.assertEqual(new_url, "http://192.168.1.51:8080")
        # Instant reload sees ps3_2 without restart
        self.assertEqual([u.id for u in sc.fleet().by_family("ps3")], ["ps3", "ps3_2"])
        turned_on, st_ks = sc.toggle_unit_killswitch("ps3_2")
        self.assertTrue(turned_on and st_ks["individual"])
        fres = sc.deploy_fleet("ps3", pkg, dry_run=True)
        self.assertTrue(fres["results"]["ps3"]["ok"])
        self.assertTrue(fres["results"]["ps3_2"]["skipped"])
        turned_on2, _ = sc.toggle_unit_killswitch("ps3_2")
        self.assertFalse(turned_on2)


if __name__ == "__main__":
    unittest.main()
