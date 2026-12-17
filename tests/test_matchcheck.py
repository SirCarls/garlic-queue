"""match_check (garlic_queue/matchcheck.py): readable C++ for a recompiled function checked against the original
through rexmatch. A stand-in rexmatch.py and a stand-in compiler play the three steps (gen, compile, run), so the
test needs no compiler, no SDK and no game; nothing uses the network.

Run from the project folder:  python -m unittest discover -s tests
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
_TEST_HOME = tempfile.mkdtemp(prefix="garlic-queue-test-home-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["GARLIC_QUEUE_HOME"] = _TEST_HOME
os.environ.pop("GARLIC_QUEUE_CONFIG", None)

from garlic_queue import config, matchcheck  # noqa: E402
from garlic_queue.mcp_server import McpServer  # noqa: E402


def tearDownModule():
    shutil.rmtree(_TEST_HOME, ignore_errors=True)


# rexmatch.py's command line as match_check uses it. gen copies the candidate into the test unit (refusing one with
# no REX_HOOK_RAW, as the real one does); cmd prints a compile command, quoting words with a space like the real one.
FAKE_REXMATCH = r'''
import sys
cmd = sys.argv[1]
if cmd == "gen":
    index, name = sys.argv[2], sys.argv[3]
    cand = sys.argv[sys.argv.index("--candidate") + 1]
    out = sys.argv[sys.argv.index("-o") + 1]
    text = open(cand).read()
    if "REX_HOOK_RAW(" + name + ")" not in text:
        sys.exit("rexmatch: the candidate must define exactly one REX_HOOK_RAW")
    open(out, "w").write(text)
elif cmd == "cmd":
    args = sys.argv[2:]
    cxx = args[args.index("--cxx") + 1]
    o = args[args.index("-o") + 1]
    test = args[-1]
    words = [cxx, "-std=c++23", "-I", args[args.index("--sdk-include") + 1], "-I", args[args.index("--gen-dir") + 1],
             test, "-o", o]
    print(" ".join("'" + w + "'" if " " in w else w for w in words))
'''

# The compiler: "compiles" the test unit into a program that writes the harness's JSON. The candidate's text picks
# the outcome: COMPILE_ERROR fails to compile, DIFFERS differs on one case, anything else matches.
FAKE_CXX = r'''#!PYTHON
import os, sys
args = sys.argv[1:]
test, out = args[args.index("-o") - 1], args[args.index("-o") + 1]
text = open(test).read()
if "COMPILE_ERROR" in text:
    sys.stderr.write(test + ":3:5: error: use of undeclared identifier 'oops'\n1 error generated.\n")
    sys.exit(1)
differ = "DIFFERS" in text
open(out, "w").write("""#!PYTHON
import json, sys
a = sys.argv[1:]
n = int(a[a.index("--cases") + 1])
image = "--image" in a
r = {"function": "f", "matched": n - %d, "differed": %d, "both_escaped": 0, "inconclusive": 0,
     "image": "true" if image else "null", "first_failure": %r}
json.dump(r, open(a[a.index("--json") + 1], "w"))
sys.exit(1 if r["differed"] else 0)
""".replace("PYTHON", sys.executable) % (1 if differ else 0, 1 if differ else 0,
                                          "case 7: r3 0x1 vs 0x2" if differ else ""))
os.chmod(out, 0o755)
'''


@unittest.skipIf(os.name == "nt", "match_check needs Linux or macOS (rexmatch's test programs)")
class MatchCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="garlic-match-", suffix=" with space"))
        (self.tmp / "rexmatch.py").write_text(FAKE_REXMATCH, encoding="utf-8")
        cxx = self.tmp / "fake-cxx"
        cxx.write_text(FAKE_CXX.replace("PYTHON", sys.executable, 1), encoding="utf-8")
        cxx.chmod(0o755)
        (self.tmp / "sdk").mkdir()
        (self.tmp / "generated").mkdir()
        self.index = self.tmp / "index.json"
        self.index.write_text(json.dumps({"format": "rexmatch-index/1", "gen_dir": str(self.tmp / "generated"),
                                          "functions": {}}), encoding="utf-8")
        self.s = config.Settings(data_dir=str(self.tmp / "data"), match_tool=str(self.tmp / "rexmatch.py"),
                                 match_sdk_include=str(self.tmp / "sdk"), match_compiler=str(cxx), match_cases=500)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_available(self):
        self.assertEqual(matchcheck.available(self.s), (True, ""))
        self.assertFalse(matchcheck.available(replace(self.s, match_tool=""))[0])
        self.assertFalse(matchcheck.available(replace(self.s, match_tool=str(self.tmp / "nope.py")))[0])
        self.assertFalse(matchcheck.available(replace(self.s, match_sdk_include=str(self.tmp / "nope")))[0])
        self.assertFalse(matchcheck.available(replace(self.s, match_image=str(self.tmp / "nope.bin")))[0])

    def test_words_undo_rexmatch_quoting(self):
        self.assertEqual(matchcheck._words("clang++ -I '/a b/c' -o x.bin '/d e.cpp'"),
                         ["clang++", "-I", "/a b/c", "-o", "x.bin", "/d e.cpp"])

    def test_passes_differs_and_errors(self):
        good = "// rexmatch: returns = r3\nREX_HOOK_RAW(VectorLength) { ctx.r3.u64 = 1; }\n"
        r = matchcheck.check(self.s, str(self.index), "VectorLength", good)
        self.assertTrue(r["passed"])
        self.assertEqual((r["cases"], r["matched"], r["differed"], r["seed"]), (500, 500, 0, matchcheck.DEFAULT_SEED))
        r = matchcheck.check(self.s, str(self.index), "VectorLength", good + "// DIFFERS\n", cases=20, seed=3)
        self.assertFalse(r["passed"])
        self.assertEqual((r["differed"], r["seed"]), (1, 3))
        self.assertIn("r3 0x1 vs 0x2", r["first_difference"])
        r = matchcheck.check(self.s, str(self.index), "VectorLength", good + "// COMPILE_ERROR\n")
        self.assertEqual((r["passed"], r["stage"]), (False, "compile"))
        self.assertIn("undeclared identifier", r["problem"])
        self.assertNotIn(str(self.tmp / "data"), r["problem"])               # the work folder isn't spelled out
        r = matchcheck.check(self.s, str(self.index), "VectorLength", "int main() {}\n")
        self.assertEqual((r["passed"], r["stage"]), (False, "gen"))
        self.assertIn("REX_HOOK_RAW", r["problem"])
        self.assertEqual(list((self.tmp / "data" / "match").iterdir()), [])  # every work folder is gone
        image = self.tmp / "default.pe"
        image.write_bytes(b"\0" * 16)
        self.assertTrue(matchcheck.check(replace(self.s, match_image=str(image)), str(self.index), "VectorLength",
                                         good)["image"])

    def test_wrap_goes_before_the_compile(self):
        log = self.tmp / "wrapped.txt"
        wrap = self.tmp / "wrap.sh"
        wrap.write_text(f'#!/bin/sh\n[ "$1" = "--" ] && shift\necho "$@" > "{log}"\nexec "$@"\n',   # like a build queue
                        encoding="utf-8")
        wrap.chmod(0o755)
        s = replace(self.s, match_wrap=f"'{wrap}' --")
        self.assertTrue(matchcheck.check(s, str(self.index), "f", "REX_HOOK_RAW(f) {}\n")["passed"])
        self.assertIn("-std=c++23", log.read_text(encoding="utf-8"))

    def test_refuses_bad_arguments(self):
        good = "REX_HOOK_RAW(f) {}\n"
        for index, name, source in ((str(self.tmp / "missing.json"), "f", good),
                                    (str(self.index), "f; rm -rf /", good),
                                    (str(self.index), "f", ""),
                                    (str(self.index), "f", "x" * (matchcheck.MAX_SOURCE_CHARS + 1))):
            with self.assertRaises(ValueError):
                matchcheck.check(self.s, index, name, source)
        other = self.tmp / "other.json"
        other.write_text('{"format": "something else"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            matchcheck.check(self.s, str(other), "f", good)
        with self.assertRaises(ValueError):
            matchcheck.check(self.s, str(self.index), "f", good, cases=10**9)
        with self.assertRaises(ValueError):
            matchcheck.check(replace(self.s, match_tool=""), str(self.index), "f", good)

    def test_mcp_lists_it_only_when_set_up_and_for_x360(self):
        def names(s):
            return {t["name"] for t in McpServer(s, run_queue=False, log=lambda m: None).tools()}
        self.assertIn("match_check", names(self.s))
        self.assertIn("match_check", names(replace(self.s, tool_profile="x360")))
        self.assertNotIn("match_check", names(replace(self.s, tool_profile="ps3")))
        self.assertNotIn("match_check", names(replace(self.s, match_tool="")))
        server = McpServer(self.s, run_queue=False, log=lambda m: None)
        reply = server.call_tool("match_check", {"generated_index": str(self.index), "function_name": "f",
                                                 "candidate_source": "REX_HOOK_RAW(f) {}\n", "cases": 50})
        self.assertFalse(reply["isError"])
        self.assertEqual(json.loads(reply["content"][0]["text"])["cases"], 50)
        self.assertTrue(server.call_tool("match_check", {"generated_index": "", "function_name": "f",
                                                         "candidate_source": "x"})["isError"])


if __name__ == "__main__":
    unittest.main()
