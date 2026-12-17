"""Find my consoles (BuilderBackend.find_consoles in console-oracle/ps3_oracle_core.py): a stand-in oracle on this
computer's loopback address plays a console that is ready, busy for a moment, busy for too long, or running a
program with another key. Nothing leaves this computer and no settings file is written.

Run from the project folder:  python -m unittest discover -s tests
"""
import importlib.util
import ipaddress
import json
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CORE = ROOT_DIR / "console-oracle" / "ps3_oracle_core.py"
KEY = "k" * 64                       # the stand-in's key (a test value, not a real one)


def load_core():
    spec = importlib.util.spec_from_file_location("oracle_core_find_test", CORE)
    module = importlib.util.module_from_spec(spec)
    writing = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writing
    return module


class FakeOracle(BaseHTTPRequestHandler):
    """The start page needs no key; /api/status needs KEY and says which console it is."""
    slow_status = 0                   # how many /api/status answers come late
    delay = 0.0
    status_calls = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/":
            self.reply(200, b"<html><title>Instruction oracle</title></html>", "text/html")
            return
        if self.path == "/api/status":
            cls = type(self)
            cls.status_calls += 1
            if cls.slow_status > 0:
                cls.slow_status -= 1
                time.sleep(cls.delay)
            if self.headers.get("X-API-Key") != KEY:
                self.reply(401, b'{"error":"Invalid or missing X-API-Key"}')
                return
            self.reply(200, json.dumps({"oracle": {"target": "ps3", "hash": "x", "ops": 1}}).encode())
            return
        self.reply(404, b"{}")

    def reply(self, code, body, kind="application/json"):
        try:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass                      # the finder gave up waiting: fine


@unittest.skipUnless(CORE.is_file(), "console-oracle isn't next to garlic-queue")
class FindConsolesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = load_core()
        cls.core.FIND_ANSWER_SECONDS = 0.4   # keep the test quick; the real wait is a few seconds
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOracle)
        cls.server.daemon_threads = True
        cls.port = str(cls.server.server_address[1])
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeOracle.slow_status, FakeOracle.delay, FakeOracle.status_calls = 0, 0.0, 0

    def find(self, key=KEY):
        b = self.core.BuilderBackend()
        b.cfg.update({"port": self.port, "x360_port": self.port, "api_key": key, "x360_key": ""})
        saved = {}
        b.save_cfg = saved.update                                     # never write the settings file
        b.local_subnets = lambda: [ipaddress.IPv4Network("127.0.0.0/30")]   # this computer only
        return b.find_consoles(), saved, b.logs

    def test_ready_console_is_found_and_saved(self):
        found, saved, _ = self.find()
        self.assertEqual(found["ps3"], ("127.0.0.1", self.port))
        self.assertEqual((saved["ps3_ip"], saved["port"]), ("127.0.0.1", self.port))

    def test_a_console_busy_for_a_moment_is_still_found(self):
        FakeOracle.slow_status, FakeOracle.delay = 1, 1.0             # the first answer comes too late
        found, _, _ = self.find()
        self.assertEqual(found["ps3"], ("127.0.0.1", self.port))
        self.assertEqual(FakeOracle.status_calls, 2)

    def test_a_console_busy_too_long_is_busy_not_a_wrong_key(self):
        FakeOracle.slow_status, FakeOracle.delay = 5, 1.0
        found, saved, logs = self.find()
        self.assertIsNone(found["ps3"])
        self.assertEqual(found["busy"], [("127.0.0.1", self.port)])
        self.assertEqual(found["unknown"], [])
        self.assertEqual(saved, {})
        self.assertTrue(any("too busy" in line for line in logs))
        self.assertFalse(any("didn't accept the keys" in line for line in logs))

    def test_another_key_is_reported_and_never_shown(self):
        other = "z" * 64
        found, saved, logs = self.find(key=other)
        self.assertIsNone(found["ps3"])
        self.assertEqual(found["unknown"], [("127.0.0.1", self.port)])
        self.assertEqual(saved, {})
        self.assertFalse(any(other in line or KEY in line for line in logs))


if __name__ == "__main__":
    unittest.main()
