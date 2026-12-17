"""A console that doesn't answer its status check in time (garlic_queue/consoles.py why_silent): busy (its oracle
port takes connections: it serves one program at a time, e.g. a math feed), app-closed (the oracle port is shut,
the console's own page on port 80 answers) or offline. Owner 2026-12-08: "the app still isn't showing when the ps3
... is connected": a PS3 busy with the math feed showed as offline.

No network: the connection tries and the status request are stand-ins.
Run from the project folder:  python -m unittest discover -s tests
"""
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garlic_queue import consoles  # noqa: E402

PS3 = "192.168.1.50"     # the documented example address


def ports(*open_ports):
    tried = []

    def port_open(host, port):
        tried.append((host, port))
        return port in open_ports
    return port_open, tried


class WhySilent(unittest.TestCase):
    def test_busy_closed_and_off(self):
        port_open, _ = ports(8080, 80)
        self.assertEqual(consoles.why_silent(PS3, 8080, port_open), "busy")
        port_open, _ = ports(80)
        self.assertEqual(consoles.why_silent(PS3, 8080, port_open), "app-closed")
        port_open, _ = ports()
        self.assertEqual(consoles.why_silent(PS3, "8080", port_open), "offline")

    def test_a_link_bridge_or_a_public_address_is_never_judged(self):
        port_open, tried = ports(8080, 80)
        self.assertEqual(consoles.why_silent("127.0.0.1", 8080, port_open), "offline")
        self.assertEqual(consoles.why_silent("8.8.8.8", 8080, port_open), "offline")
        self.assertEqual(consoles.why_silent("not an address", 8080, port_open), "offline")
        self.assertEqual(tried, [], "no connection is even tried")

    def test_the_lights_say_it_in_words(self):
        self.assertEqual(consoles.light("busy")[0], "ok")
        self.assertIn("busy", consoles.light("busy")[1])
        self.assertEqual(consoles.light("app-closed")[0], "bad")
        self.assertIn("isn't open", consoles.light("app-closed")[1])


class StatusFallsBackToWhy(unittest.TestCase):
    def setUp(self):
        self._consoles, self._keys = consoles.consoles, consoles._keys
        consoles.consoles = lambda settings, environ=None: {"ps3": {"url": f"http://{PS3}:8080"}}
        consoles._keys = lambda settings, environ=None: {"ps3": "k" * 32}

    def tearDown(self):
        consoles.consoles, consoles._keys = self._consoles, self._keys

    def test_a_timed_out_status_on_a_busy_console(self):
        def slow(request, timeout):
            raise socket.timeout("timed out")
        port_open, tried = ports(8080, 80)
        st = consoles.console_status(None, "ps3", environ={}, opener=slow, port_open=port_open)
        self.assertEqual(st["state"], "busy")
        self.assertEqual(tried, [(PS3, 8080)])
        port_open, _ = ports(80)
        st = consoles.console_status(None, "ps3", environ={}, opener=slow, port_open=port_open)
        self.assertEqual(st["state"], "app-closed")


class FleetOracleStatusTests(unittest.TestCase):
    def test_fleet_ignores_stale_overnight_and_tracks_live_oracle_jobs(self):
        import json, os, tempfile, time
        from pathlib import Path
        from unittest import mock
        from garlic_queue import config, fleet

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s = config.Settings(base_dir=str(root), data_dir="data", ps3_url="http://192.168.1.50:8080", x360_url="http://192.168.1.60:8080")
            # 1. Stale overnight progress.json (>5 min old) must NOT falsely mark x360 as working
            stale_dir = s.data_path / "reports" / "overnight-cod3-x360-20261216-010000"
            stale_dir.mkdir(parents=True)
            pf = stale_dir / "progress.json"
            pf.write_text(json.dumps({"stopped_by": "running", "progress_pct": 12.0, "cycles_done": 5, "total_cases": 1250}), encoding="utf-8")
            old_ts = time.time() - 600
            os.utime(pf, (old_ts, old_ts))

            # 2. Fresh running sweep on x360 must mark x360 as working (or busy if /api/status briefly times out)
            sw_dir = s.data_path / "oracle-jobs" / "sweeps"
            sw_dir.mkdir(parents=True)
            (sw_dir / "status.json").write_text(
                json.dumps({"state": "running", "current": {"item": "x360-vmx128-4M", "server": "X360"}}),
                encoding="utf-8",
            )
            fake_states = {"ps3": {"state": "online"}, "x360": {"state": "offline"}}
            with mock.patch.object(consoles, "console_status", side_effect=lambda _s, cid: fake_states[cid]):
                snap = fleet.fleet_summary(s, check_live=True)
            by_id = {o["id"]: o for o in snap["oracles"]}
            self.assertEqual(by_id["ps3"]["state"], "online")
            self.assertEqual(by_id["x360"]["state"], "busy")
            self.assertIn("x360-vmx128-4M", by_id["x360"]["desc"])
            self.assertNotIn("Overnight", by_id["x360"]["desc"])
            self.assertEqual(snap["counts"]["oracle_busy"], 1)


if __name__ == "__main__":
    unittest.main()
