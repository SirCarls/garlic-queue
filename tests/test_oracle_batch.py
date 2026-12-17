"""oracle_batch: a file of instructions run on a console by hand, with a short summary, and the window's card for it."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from garlic_queue import oracle_batch


def client(answers):
    """A stand-in for consoles.run_client: answers by op, records the calls."""
    calls = []

    def run(settings, command, args, on=None):
        calls.append((command, list(args), on))
        got = answers.get(args[1])
        if got is None:
            return 1, "can't reach the console"
        return 0, "note\n" + json.dumps(got, indent=2)
    run.calls = calls
    return run


class Batch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.s = SimpleNamespace(data_path=self.tmp / "data")

    def write(self, *lines):
        p = self.tmp / "cases.jsonl"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def test_counts_and_summary_lists_only_problems(self):
        p = self.write('# a comment', '',
                       '{"op": "fadd", "operands": {"fa": "1"}, "tag": "a", "expect_fd": "0x7FF8000000000000"}',
                       '{"op": "fsub", "operands": {"fa": "1"}, "tag": "b", "expect": {"fd": "0x1", "cr": "0x0"}}',
                       '{"op": "fmul", "operands": {}, "tag": "c"}',
                       '{"op": "fdiv", "operands": {}, "tag": "d"}')
        run = client({"fadd": {"fd": "0x7ff8000000000000"}, "fsub": {"fd": "0x2", "cr": "0x00000000"},
                      "fmul": {"fd": "0x3"}})
        summary, folder = oracle_batch.run_batch(self.s, p, on="ps3", log=lambda t: None, run_client=run)
        self.assertIn("4 of 4 cases run. 1 match, 1 different, 1 recorded without an expectation, 1 got no answer",
                      summary)
        text = (folder / "SUMMARY.txt").read_text()
        self.assertIn("DIFFERENT: fsub b", text)
        self.assertIn("fd expected 0x1 got 0x2", text)
        self.assertNotIn("cr expected", text)            # 0x0 and 0x00000000 are the same number
        self.assertIn("NO ANSWER: fdiv d", text)
        self.assertNotIn("fadd", text)                   # what matched stays out of the summary
        rows = [json.loads(l) for l in (folder / "results.jsonl").read_text().splitlines()]
        self.assertEqual([r["verdict"] for r in rows], ["match", "different", "recorded", "no answer"])
        self.assertEqual(run.calls[0], ("exec", ["--op", "fadd", "--operands", '{"fa": "1"}'], "ps3"))

    def test_stops_when_nothing_answers_and_when_asked(self):
        p = self.write(*['{"op": "fadd", "operands": {}}'] * 30)
        run = client({})
        summary, _ = oracle_batch.run_batch(self.s, p, log=lambda t: None, run_client=run)
        self.assertEqual(len(run.calls), oracle_batch.NO_ANSWER_LIMIT)
        self.assertIn("Is the oracle app open", summary)
        stop = threading.Event()
        stop.set()
        run = client({"fadd": {"fd": "0x0"}})
        summary, _ = oracle_batch.run_batch(self.s, p, log=lambda t: None, run_client=run, stop=stop)
        self.assertEqual(run.calls, [])
        self.assertIn("Stopped by you", summary)

    def test_bad_files_say_which_line(self):
        for lines, said in ((['{"op": "fadd"}', "not json"], "line 2 isn't JSON"),
                            (['{"operands": {}}'], 'line 1 needs an "op"'),
                            (['{"op": "fadd", "operands": [1]}'], "line 1"),
                            (["# only a comment"], "no cases")):
            with self.assertRaises(ValueError) as e:
                oracle_batch.load_cases(self.write(*lines))
            self.assertIn(said, str(e.exception))

    def test_a_refused_request_is_a_no_answer_not_a_crash(self):
        def refuse(settings, command, args, on=None):
            raise RuntimeError("the Master Killswitch is on")
        summary, folder = oracle_batch.run_batch(self.s, self.write('{"op": "fadd", "operands": {}}'),
                                                 log=lambda t: None, run_client=refuse)
        self.assertIn("1 got no answer", summary)
        self.assertIn("Killswitch", (folder / "SUMMARY.txt").read_text())

    def test_the_nan_batch_format_loads(self):
        p = self.write('{"op": "fmuls", "operands": {"fa": "0x7ff8000020000000", "fc": "0xfffc000040000000"}, '
                       '"tag": "qA,qB", "expect_fd": "0x7ff8000020000000"}',
                       '{"op": "fadd", "operands": {"fa": "0x0", "fb": "0x0"}, "tag": "+0,+0", "expect_fd": null}')
        cases = oracle_batch.load_cases(p)
        self.assertEqual(cases[0]["expect"], {"fd": "0x7ff8000020000000"})
        self.assertEqual(cases[1]["expect"], {})


if __name__ == "__main__":
    unittest.main()
