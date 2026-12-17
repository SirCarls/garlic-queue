"""Tests for modules (garlic_queue/modules.py) and the two example modules. No model or server is needed.

Run from the project folder:  python3 -m unittest discover -s tests -p test_modules.py
"""
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from garlic_queue import askloop, modules  # noqa: E402

BUILTIN = ROOT_DIR / "garlic_queue" / "builtin_modules"
GOOD = '''
from garlic_queue.modules import Helper
NAME = "Echo"
ABOUT = "{about}"
def helper(settings):
    return Helper("{word}", lambda request: "said " + request, "`{word}: <text>` says it back")
'''


class TempFolders(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="garlic-queue-modules-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def folder(self, name, files):
        folder = self.tmp / name
        folder.mkdir()
        for file, text in files.items():
            (folder / file).write_text(text, encoding="utf-8")
        return folder


class LoaderTests(TempFolders):
    def test_builtin_examples_load(self):
        found = {m.file: m for m in modules.load([BUILTIN])}
        self.assertEqual({found["calculator.py"].problem, found["logic.py"].problem}, {None})
        self.assertEqual([t["name"] for m in found.values() for t in m.tools], ["calc", "logic"])
        self.assertEqual(sorted(h.word for h in modules.helpers(None, list(found.values()))), ["CALC", "LOGIC"])

    def test_default_folders(self):
        with mock.patch.dict("os.environ", {"GARLIC_QUEUE_HOME": str(self.tmp)}):
            self.assertEqual(modules.default_folders(), [BUILTIN, modules.EXTENDED, self.tmp / "modules"])
            self.assertEqual(modules.default_folders(include_extended=False), [BUILTIN, self.tmp / "modules"])

    def test_user_file_replaces_builtin_and_name_order(self):
        shipped = self.folder("shipped", {"b.py": GOOD.format(about="shipped", word="BEE"),
                                          "a.py": GOOD.format(about="first", word="AYE")})
        mine = self.folder("mine", {"b.py": GOOD.format(about="mine", word="BEE"),
                                    "_draft.py": "this is not python"})
        found = modules.load([shipped, mine])
        self.assertEqual([(m.file, m.about) for m in found], [("a.py", "first"), ("b.py", "mine")])
        self.assertEqual(found[1].path, mine / "b.py")

    def test_broken_files_are_reported_not_raised(self):
        folder = self.folder("broken", {
            "syntax.py": "def oops(:\n",
            "raises.py": "raise RuntimeError('no')\n",
            "exits.py": "import sys\nsys.exit(3)\n",
            "nothing.py": "NAME = 'Nothing'\n",
            "bad_helper.py": "helper = 5\n",
            "no_call.py": "TOOLS = [{'name': 'x_tool', 'description': 'd', 'inputSchema': {'type': 'object'}}]\n",
            "bad_tool.py": "TOOLS = [{'name': 'Bad Name'}]\ndef call(name, args): return {}\n",
            "big_tool.py": "TOOLS = [{'name': 'big', 'description': 'd' * 3000, 'inputSchema': {'type': 'object'}}]\n"
                           "def call(name, args): return {}\n"})
        found = {m.file: m.problem for m in modules.load([folder])}
        self.assertTrue(all(found.values()), found)
        self.assertIn("SyntaxError on line 1", found["syntax.py"])
        self.assertIn("RuntimeError", found["raises.py"])
        self.assertIn("SystemExit", found["exits.py"])
        self.assertIn("adds nothing", found["nothing.py"])
        self.assertIn("helper must be a function", found["bad_helper.py"])
        self.assertIn("def call", found["no_call.py"])
        self.assertIn("lower-case", found["bad_tool.py"])
        self.assertIn("1500", found["big_tool.py"])
        self.assertEqual(modules.mcp_tools(modules.load([folder])), [])
        text, ok = modules.report(modules=modules.load([folder]))
        self.assertFalse(ok)
        self.assertIn("[FAIL]", text)

    def test_tool_name_clashes(self):
        tool = "TOOLS = [{{'name': '{}', 'description': 'd', 'inputSchema': {{'type': 'object'}}}}]\n" \
               "def call(name, args): return {{'from': __name__}}\n"
        folder = self.folder("clash", {"a.py": tool.format("same"), "b.py": tool.format("same"),
                                       "c.py": tool.format("ask_model")})
        found = {m.file: m.problem for m in modules.load([folder])}
        self.assertIsNone(found["a.py"])
        self.assertIn("a tool in a.py", found["b.py"])
        self.assertIn("garlic-queue's own tools", found["c.py"])     # the default reserved names come from MCP
        found = {m.file: m.problem for m in modules.load([folder], reserved_tool_names={"same"})}
        self.assertIn("garlic-queue's own tools", found["a.py"])
        self.assertIsNone(found["c.py"])

    def test_helper_word_clashes(self):
        folder = self.folder("words", {"a.py": GOOD.format(about="", word="WIKI_LOOKUP"),
                                       "b.py": GOOD.format(about="", word="ECHO"),
                                       "c.py": GOOD.format(about="", word="ECHO"),
                                       "d.py": GOOD.format(about="", word="lower")})
        found = modules.load([folder])
        self.assertEqual([h.word for h in modules.helpers(None, found)], ["ECHO"])
        problems = {e["file"]: e["problem"] for e in modules.describe(found)}
        self.assertIn("offline wiki", problems["a.py"])
        self.assertIsNone(problems["b.py"])
        self.assertIn("already used by b.py", problems["c.py"])
        self.assertIn("capital letters", problems["d.py"])

    def test_cache_reads_a_file_again_only_when_it_changes(self):
        folder = self.folder("cache", {"a.py": GOOD.format(about="one", word="AYE")})
        first, again = modules.load([folder])[0], modules.load([folder])[0]
        self.assertIs(first.code, again.code)
        (folder / "a.py").write_text(GOOD.format(about="two, changed", word="AYE"), encoding="utf-8")
        self.assertEqual(modules.load([folder])[0].about, "two, changed")

    def test_a_failing_helper_never_crashes_a_question(self):
        folder = self.folder("fails", {"boom.py": (
            "from garlic_queue.modules import Helper\n"
            "def solve(request):\n    raise KeyError('bug')\n"
            "def helper(settings):\n    return Helper('BOOM', solve, '`BOOM: x` explodes')\n"),
            "slow.py": "def check(settings):\n    return 'needs a file'\n"
                       "def helper(settings):\n    raise AssertionError('not called when not ready')\n",
            "long.py": "from garlic_queue.modules import Helper\n"
                       "def helper(settings):\n    return Helper('LONG', str, 'x' * 500)\n"})
        found = modules.load([folder])
        helper, = modules.helpers(None, found)
        self.assertIn("module failed (KeyError", helper.run("x"))
        entries = {e["file"]: e for e in modules.describe(found)}
        self.assertEqual(entries["slow.py"]["note"], "not ready: needs a file")
        self.assertIn("keep it under 400", entries["long.py"]["problem"])

    def test_call_tool(self):
        found = modules.load([BUILTIN])
        self.assertEqual(json.loads(modules.call_tool("calc", {"expression": "1/4"}, found))["decimal"], "0.25")
        with self.assertRaisesRegex(ValueError, "division by zero"):
            modules.call_tool("calc", {"expression": "1/0"}, found)
        with self.assertRaisesRegex(ValueError, "no module has a tool"):
            modules.call_tool("nope", {}, found)
        folder = self.folder("buggy", {"bug.py": "TOOLS = [{'name': 'bug', 'description': 'd', 'inputSchema': "
                                                 "{'type': 'object'}}]\ndef call(name, args): return 1 / 0\n"})
        with self.assertRaisesRegex(ValueError, "module failed .ZeroDivisionError"):
            modules.call_tool("bug", {}, modules.load([folder]))

    def test_the_guide_example_works(self):
        guide = (ROOT_DIR / "docs" / "ADDING-MODULES.md").read_text(encoding="utf-8")
        code = re.search(r"```python\n(.*?)```", guide, re.S).group(1)
        days = modules.load([self.folder("guide", {"days.py": code})])
        helper, = modules.helpers(None, days)
        self.assertEqual(helper.run(helper.find("DAYS: 2024-01-01 to 2024-03-01")),
                         "DAYS_RESULT: 60 days from 2024-01-01 to 2024-03-01")
        self.assertIn("not done: write two dates", helper.run("2024-01-01"))


def module(name):
    return {m.file: m for m in modules.load([BUILTIN])}[name].code


class CalculatorTests(unittest.TestCase):
    def setUp(self):
        self.calc = module("calculator.py")

    def value(self, expression):
        return self.calc.calculate(expression)

    def test_exact_fractions(self):
        self.assertEqual(self.value("0.1 + 0.2"), {"expression": "0.1 + 0.2", "value": "3/10", "decimal": "0.3",
                                                   "exact": True})
        self.assertEqual(self.value("1/3")["decimal"], "0.33333333333333333333...")
        self.assertEqual(self.value("sqrt(9/4)")["value"], "3/2")
        self.assertEqual(self.value("4 ** 0.5")["value"], "2")
        self.assertEqual(self.value("log(1000, 10)")["value"], "3")
        self.assertFalse(self.value("sqrt(2)")["exact"])
        self.assertFalse(self.value("round(pi)")["exact"])

    def test_hex_and_bitwise(self):
        self.assertEqual(self.value("0xFF & 0x0F")["value"], "15")
        self.assertEqual(self.value("1 << 32")["hex"], "0x100000000")
        self.assertEqual(self.value("2**64 - 1")["hex"], "0xffffffffffffffff")
        self.assertEqual(self.value("~0")["value"], "-1")
        self.assertEqual(self.value("0b1010 ^ 0b0110")["value"], "12")
        self.assertIn("XOR", self.value("2^3")["note"])
        self.assertEqual(self.value("0o17 >> 1")["value"], "7")

    def test_limits_are_quick(self):
        for expression, words in (("2**10**10", "bigger than"), ("9**9**9", "bigger than"),
                                  ("1 << 10**6", "shift count"), ("round(1, 10**9)", "100 decimal"),
                                  ("1e999999", "too big"), ("2**4000", "bigger than"), ("1+" * 200 + "1", "longer"),
                                  ("10**600 * 10**600", "bigger than")):
            started = time.monotonic()
            with self.assertRaisesRegex(ValueError, words):
                self.value(expression)
            self.assertLess(time.monotonic() - started, 0.5, expression)

    def test_only_arithmetic_is_allowed(self):
        for expression in ("__import__('os')", "(1).__class__", "x", "'a'", "True + 1", "[1, 2]", "1 if 1 else 2",
                           "sqrt(*[4])", "1 < 2", "lambda: 1", "", "1.5 & 1", "1/0", "sqrt(-1)", "log(0)"):
            with self.assertRaises(ValueError, msg=expression):
                self.value(expression)

    def test_helper_text(self):
        helper = self.calc.helper(None)
        self.assertEqual(helper.run(helper.find("**CALC:** `0.1 + 0.2`")), "CALC_RESULT: 0.1 + 0.2 = 3/10 (exact) = 0.3")
        self.assertIsNone(helper.find("Calc: an answer that merely starts with the word"))
        self.assertIn("not done: division by zero", helper.run("1/0"))


class LogicTests(unittest.TestCase):
    def setUp(self):
        self.logic = module("logic.py")

    def check(self, formula, **kw):
        return self.logic.analyze(formula, **kw)

    def test_formulas(self):
        self.assertEqual(self.check("p | !p")["verdict"], "tautology")
        self.assertEqual(self.check("(p -> q) <-> (not q implies not p)")["verdict"], "tautology")
        self.assertEqual(self.check("p & ~p")["verdict"], "contradiction")
        result = self.check("p and not q")
        self.assertEqual((result["verdict"], result["true_in"], result["example_true"]),
                         ("satisfiable", 1, {"p": True, "q": False}))
        self.assertEqual(self.check("p -> q -> r")["true_in"], 7)          # right to left: p -> (q -> r)

    def test_arguments(self):
        self.assertEqual(self.check("p -> q; p; therefore q")["verdict"], "valid")
        result = self.check("p -> q, q therefore p")
        self.assertEqual((result["verdict"], result["counterexample"]), ("invalid", {"p": False, "q": True}))
        self.assertIn("never all be true", self.check("p; !p; therefore q")["note"])

    def test_tables_and_limits(self):
        self.assertEqual(self.check("table p -> q")["table"][1:], ["T T | T", "T F | F", "F T | T", "F F | T"])
        with self.assertRaisesRegex(ValueError, "up to 6 letters"):
            self.check("a & b & c & d & e & f & g", table=True)
        started = time.monotonic()
        self.assertEqual(self.check(" & ".join("abcdefghijklmnop"))["true_in"], 1)
        self.assertLess(time.monotonic() - started, 2)
        with self.assertRaisesRegex(ValueError, "at most 16"):
            self.check(" & ".join("abcdefghijklmnopq"))
        for bad in ("p &", "(p", "p q", "p ? q", "", "p therefore q therefore r", "(" * 60 + "p" + ")" * 60):
            with self.assertRaises(ValueError, msg=bad):
                self.check(bad)

    def test_helper_cuts_a_table_to_its_room(self):
        helper = self.logic.helper(None)
        text = helper.run("table a & b & c & d & e & f", 400)
        self.assertLessEqual(len(text), 400)
        self.assertRegex(text, r"\(\d+ more rows not shown\)$")
        self.assertIn("invalid. Counterexample: p=F q=T", helper.run("p -> q; q; therefore p"))


class AskLoopTests(unittest.TestCase):
    def test_ask_with_a_scripted_model(self):
        """A whole question through the helper loop: the model uses CALC, then answers with the result."""
        seen = []

        def chat(messages, max_tokens):
            seen.append(messages)
            return ("CALC: 0.1 + 0.2" if len(seen) == 1 else "It is exactly 0.3."), 0.5
        helpers = modules.helpers(None, modules.load([BUILTIN]))
        answer, seconds, uses = askloop.ask_with_helpers(chat, "What is 0.1 + 0.2?", helpers, budget_chars=3000)
        self.assertEqual((answer, seconds, uses), ("It is exactly 0.3.", 1.0, {"CALC": 1, "LOGIC": 0}))
        self.assertIn("CALC_RESULT: 0.1 + 0.2 = 3/10", seen[1][-1]["content"])
        self.assertIn("LOGIC:", seen[0][0]["content"])

    def test_module_results_never_outgrow_the_budget(self):
        requests = ["LOGIC: table a & b & c & d & e & f", "CALC: 10**600", "LOGIC: table a | b | c | d | e | f",
                    "CALC: " + "9" * 290]
        for budget in range(1500, 9000, 250):
            sizes = []

            def chat(messages, max_tokens):
                sizes.append(askloop.conversation_size(messages))
                return requests[len(sizes) % len(requests)], 0.0
            askloop.ask_with_helpers(chat, "q?", modules.helpers(None, modules.load([BUILTIN])),
                                     budget_chars=budget)
            self.assertTrue(all(size <= budget for size in sizes), (budget, sizes))


if __name__ == "__main__":
    unittest.main()
