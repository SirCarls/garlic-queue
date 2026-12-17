"""A server that takes a question but doesn't answer in time (a PC busy with its own use) hands the request to the
next server in the pool instead of failing it (garlic_queue/pool.py); alone, its timeout is still the failure.

Fake servers run on this computer only (127.0.0.1). Run from the project folder:  python -m unittest discover -s tests
"""
import time
import unittest

import test_pool as tp
from garlic_queue.client import ServerTimedOut, ServerUnavailable
from garlic_queue.pool import ServerPool


def quick_timeout(pool, name):
    """1 s instead of the 5 s settings minimum, so the tests stay quick (set on the member's own client)."""
    next(m for m in pool.members if m.name == name).client.s.timeout_seconds = 1


class TimeoutTests(tp.PoolCase):
    def fake(self, *a, **k):
        f = super().fake(*a, **k)
        f.httpd.handle_error = lambda *_: None      # the late answer to a client that gave up: not worth a trace
        return f

    def test_slow_server_hands_over_to_the_next(self):
        slow, main = self.fake("legion", health=200, delay=3), self.fake("main")
        pool = ServerPool(self.settings(main.url, {"legion": {"base_url": slow.url, "health_path": "/health"}}),
                          order=["legion", "main"])
        quick_timeout(pool, "legion")
        started = time.monotonic()
        self.assertEqual(pool.chat("hi")[0], "main")
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(len(slow.bodies), 1, "the slow server was asked first")

    def test_timeout_is_the_failure_when_nobody_else_can_answer(self):
        slow = self.fake("main", delay=3)
        pool = ServerPool(self.settings(slow.url))
        quick_timeout(pool, "main")
        with self.assertRaises(ServerTimedOut):
            pool.chat("hi")

    def test_off_beats_timeout_as_the_reason(self):
        """A timeout and a server that's off: "try again later" (unavailable), not a failed question."""
        slow = self.fake("legion", health=200, delay=3)
        pool = ServerPool(self.settings(tp.closed_port_url(), {"legion": {"base_url": slow.url, "health_path": "/health"}}),
                          order=["legion", "main"])
        quick_timeout(pool, "legion")
        with self.assertRaises(ServerUnavailable):
            pool.chat("hi")


if __name__ == "__main__":
    unittest.main()
