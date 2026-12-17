"""Unit tests for PS4 :8082 helper server and Not assessed fallback."""
from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import ps4_helper_8082  # noqa: E402


class TestPs4Helper8082(unittest.TestCase):
    def test_eval_x86_check_add_and_carry(self) -> None:
        res = ps4_helper_8082.eval_x86_check({
            "op": "add_u64",
            "a": "0xFFFFFFFFFFFFFFFF",
            "b": "0x0000000000000001",
        })
        self.assertTrue(res["ok"])
        self.assertEqual(res["arch"], "x86_64")
        self.assertEqual(res["result_hex"], "0x0000000000000000")
        self.assertEqual(res["carry_or_borrow"], 1)

    def test_live_server_health_and_x86_check(self) -> None:
        busy_flag = [False]
        srv = ps4_helper_8082.start_helper_server(
            host="127.0.0.1",
            port=0,
            llm_busy_fn=lambda: busy_flag[0],
        )
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        try:
            ok_outcome = ps4_helper_8082.check_ps4_helper_or_not_assessed(f"http://127.0.0.1:{port}")
            self.assertTrue(ok_outcome.ok)
            self.assertEqual(ok_outcome.status, "ok")

            busy_flag[0] = True
            busy_outcome = ps4_helper_8082.check_ps4_helper_or_not_assessed(f"http://127.0.0.1:{port}")
            self.assertFalse(busy_outcome.ok)
            self.assertEqual(busy_outcome.status, "Not assessed")
            self.assertTrue("busy" in busy_outcome.reason.lower() or "active" in busy_outcome.reason.lower())

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/x86-check",
                data=json.dumps({"op": "xor_u64", "a": "0xFF", "b": "0x0F"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2) as resp:
                got = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(got["result_hex"], "0x00000000000000F0")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_unreachable_or_invalid_url_returns_not_assessed(self) -> None:
        def boom(*args: object, **kwargs: object) -> object:
            raise urllib.error.URLError("connection refused")

        out = ps4_helper_8082.check_ps4_helper_or_not_assessed("http://192.168.1.50:8082", opener=boom)
        self.assertFalse(out.ok)
        self.assertEqual(out.status, "Not assessed")
        self.assertIn("unreachable", out.reason.lower())

        bad_host = ps4_helper_8082.check_ps4_helper_or_not_assessed("http://8.8.8.8:8082")
        self.assertFalse(bad_host.ok)
        self.assertEqual(bad_host.status, "Not assessed")


if __name__ == "__main__":
    unittest.main()
