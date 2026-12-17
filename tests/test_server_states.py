"""The servers' states and counters (garlic_queue/pool.py, server_use.py): a server whose key isn't there yet is
"not paired" and never asked, and each server's answers are counted in the shared slots folder.

Fake servers run on this computer only (127.0.0.1). Run from the project folder:  python -m unittest discover -s tests
"""
import unittest

import test_pool as tp
from garlic_queue import server_use
from garlic_queue.client import ServerUnavailable
from garlic_queue.pool import ServerPool


class StateTests(tp.PoolCase):
    def test_unpaired_server_is_never_asked(self):
        main, legion = self.fake("main"), self.fake("legion", health=200, key="k" * 64)
        missing = self.tmp / "legion-llm.key"                 # not made yet
        pool = ServerPool(self.settings(main.url, {"legion": {"base_url": legion.url, "health_path": "/health",
                                                              "api_key_file": str(missing)}}),
                          order=["legion", "main"])
        self.assertEqual(pool.chat("hi")[0], "main")
        self.assertEqual(legion.bodies, [])
        self.assertIn(("legion", "", "not paired"), pool.status())
        missing.write_text("k" * 64 + "\n")                  # paired: now it's asked first
        pool = ServerPool(self.settings(main.url, {"legion": {"base_url": legion.url, "health_path": "/health",
                                                              "api_key_file": str(missing)}}),
                          order=["legion", "main"])
        self.assertEqual(pool.chat("hi")[0], "legion")

    def test_only_unpaired_servers_is_unavailable_not_too_large(self):
        legion = self.fake("legion", health=200)
        pool = ServerPool(self.settings(legion.url, {"legion": {"base_url": legion.url,
                                                                "api_key_file": str(self.tmp / "none.key")}}),
                          order=["legion"])
        with self.assertRaises(ServerUnavailable):
            pool.chat("hi")

    def test_answers_are_counted_per_server(self):
        main, laptop = self.fake("main"), self.fake("laptop", health=200)
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health"}}))
        pool.chat("one")
        pool.chat("two")
        held = pool.members[0].take_slot()
        try:
            pool.chat("three")                               # main busy: the laptop answers
        finally:
            held.release()
        counts = server_use.load(pool.folder)
        self.assertEqual(counts["main"]["answered"], 2)
        self.assertEqual(counts["laptop"]["answered"], 1)
        self.assertEqual(server_use.short(counts["main"]), "answered 2 questions")
        self.assertEqual(server_use.short(counts["laptop"]), "answered 1 question")
        self.assertEqual(server_use.short(None), "")


if __name__ == "__main__":
    unittest.main()
