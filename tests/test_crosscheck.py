"""cross_check: an answer is used only when two servers agree; on a split a third is asked, and no server decides alone."""
import unittest

import test_pool as tp
from garlic_queue import crosscheck
from garlic_queue.client import NoAgreement, ServerUnavailable
from garlic_queue.pool import ServerPool


class AgreeTests(unittest.TestCase):
    def test_final_answers(self):
        self.assertTrue(crosscheck.agree("work...\nFINAL: 0x10", "so it is 16.\nFinal answer: 16"))
        self.assertTrue(crosscheck.agree("FINAL: 3.25", "Answer = 3.250"))
        self.assertTrue(crosscheck.agree("FINAL: 1,000", "FINAL: 1000"))
        self.assertTrue(crosscheck.agree("FINAL: **True**", "FINAL: true."))
        self.assertFalse(crosscheck.agree("FINAL: 41", "FINAL: 42"))
        self.assertFalse(crosscheck.agree("FINAL: 1 2", "FINAL: 2 1"))
        self.assertFalse(crosscheck.agree("", "FINAL: 1"))
        self.assertEqual(crosscheck.final_answer("a\nFINAL: x = 5\n\n"), "x = 5")

    def test_hint_is_added_once_to_a_copy(self):
        msgs = [{"role": "user", "content": "q"}]
        once = crosscheck.with_final_hint(msgs)
        self.assertEqual(msgs[0]["content"], "q")
        self.assertEqual(crosscheck.with_final_hint(once)[0]["content"].count("FINAL:"), 1)


class TrialTests(tp.PoolCase):
    def pool(self, main, legion=None, laptop=None, legion_checked=False, **laptop_extra):
        extra = {}
        if legion is not None:
            extra["legion"] = {"base_url": legion.url if hasattr(legion, "url") else legion}
            if legion_checked:
                extra["legion"]["cross_check"] = True
        extra["laptop"] = dict({"base_url": laptop.url, "cross_check": True}, **laptop_extra)
        main_url = main.url if hasattr(main, "url") else main
        return ServerPool(self.settings(main_url, extra), order=["laptop"] + (["legion"] if legion else []) + ["main"])

    def test_confirmed_by_the_legion(self):
        main, legion, laptop = self.fake("FINAL: 42"), self.fake("it's 42\nFINAL: 42"), self.fake("FINAL: 42.0")
        pool = self.pool(main, legion, laptop, top_p=0.8, top_k=20, presence_penalty=1.5)
        self.assertEqual(pool.chat("6*7?")[0], "FINAL: 42.0")
        self.assertEqual(pool.last_server.name, "laptop")
        self.assertEqual(main.bodies, [])                           # the third isn't asked when the two agree
        body = laptop.bodies[0]
        self.assertIn("FINAL:", body["messages"][-1]["content"])
        self.assertEqual((body["top_p"], body["top_k"], body["presence_penalty"]), (0.8, 20, 1.5))
        self.assertNotIn("top_p", legion.bodies[0])                 # only the server that sets them sends them
        tally = crosscheck.tally(pool.folder)
        self.assertEqual((tally["laptop"]["agreed"], tally["legion"]["agreed"]), (1, 1))

    def test_two_checked_servers_can_confirm_each_other(self):
        main, legion, laptop = self.fake("FINAL: 9"), self.fake("FINAL: 42"), self.fake("FINAL: 42")
        pool = self.pool(main, legion, laptop, legion_checked=True)
        self.assertEqual(pool.chat("6*7?")[0], "FINAL: 42")
        self.assertEqual(main.bodies, [])

    def test_a_split_goes_to_a_third_server_and_two_agreeing_win(self):
        main, legion, laptop = self.fake("FINAL: 42"), self.fake("FINAL: 42"), self.fake("FINAL: 41")
        pool = self.pool(main, legion, laptop)
        self.assertEqual(pool.chat("6*7?")[0], "FINAL: 42")
        self.assertEqual(pool.last_server.name, "legion")           # the second's answer, the third agreeing
        tally = crosscheck.tally(pool.folder)
        self.assertEqual(tally["laptop"]["overruled"], 1)
        self.assertEqual((tally["legion"]["agreed"], tally["main"]["agreed"]), (1, 1))

    def test_the_third_can_side_with_the_first(self):
        main, legion, laptop = self.fake("FINAL: 42"), self.fake("FINAL: 43"), self.fake("FINAL: 42")
        pool = self.pool(main, legion, laptop)
        self.assertEqual(pool.chat("6*7?")[0], "FINAL: 42")
        self.assertEqual(pool.last_server.name, "laptop")
        self.assertEqual(crosscheck.tally(pool.folder)["legion"]["overruled"], 1)

    def test_no_server_decides_alone(self):
        # Before 18:17 UTC the main server's answer won a split of two; now a split with no third is no answer.
        main, laptop = self.fake("FINAL: 42"), self.fake("FINAL: 41")
        pool = self.pool(main, None, laptop)
        with self.assertRaises(NoAgreement):
            pool.chat("6*7?")
        tally = crosscheck.tally(pool.folder)
        self.assertEqual((tally["laptop"]["disputed"], tally["main"]["disputed"]), (1, 1))

    def test_three_different_answers_give_none(self):
        main, legion, laptop = self.fake("FINAL: 42"), self.fake("FINAL: 43"), self.fake("FINAL: 41")
        pool = self.pool(main, legion, laptop)
        with self.assertRaises(NoAgreement):
            pool.chat("6*7?")
        self.assertEqual(crosscheck.tally(pool.folder)["main"]["disputed"], 1)

    def test_nobody_to_check_means_try_later(self):
        laptop = self.fake("FINAL: 41")
        pool = self.pool(tp.closed_port_url(), tp.closed_port_url(), laptop)
        with self.assertRaises(ServerUnavailable):
            pool.chat("6*7?")
        self.assertEqual(crosscheck.tally(pool.folder)["laptop"]["unchecked"], 1)

    def test_without_cross_check_nothing_changes(self):
        main, laptop = self.fake("main"), self.fake("laptop")
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url}}), order=["laptop", "main"])
        self.assertEqual(pool.chat("hi")[0], "laptop")
        self.assertEqual(main.bodies, [])
        self.assertNotIn("FINAL:", laptop.bodies[0]["messages"][-1]["content"])


if __name__ == "__main__":
    unittest.main()
