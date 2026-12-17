"""The plain-text guide (GUIDE.txt, `garlic-queue guide`, the Guide tab) and `garlic-queue tool`."""
import atexit
import io
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

_TEST_HOME = tempfile.mkdtemp(prefix="garlic-queue-test-home-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["GARLIC_QUEUE_HOME"] = _TEST_HOME

from garlic_queue import cli, config, gui  # noqa: E402

GUIDE = ROOT_DIR / "GUIDE.txt"


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def guide_commands():
    """Every garlic-queue command line the guide gives: the quick reference, the indented example lines and the
    commands quoted in the text."""
    found = []
    prefix = r"(?:sh garlic\.sh|(?:bash\s+|\./)?garlic-queue\.sh)"
    win_prefix = r"(?:\.\\garlic\.bat|\.\\garlic-queue\.bat)"
    for line in GUIDE.read_text(encoding="utf-8").splitlines():
        texts = []
        m = re.match(rf"^[A-Z0-9_]+\s*=\s*{prefix}(.*)$", line) or \
            re.match(rf"^\s{{4,}}(?:{prefix}|{win_prefix})(.*)$", line)
        if m:
            rest = m.group(1)
            if not re.match(r"^\s+\(", rest):
                texts.append(re.split(r"\s+\(", rest, maxsplit=1)[0])  # drop a " (comment)" after the command
        texts += re.findall(rf'"{prefix} ([^"]+)"', line)
        found += [x.strip().replace('\\"', '"') for x in texts if x.strip()]
    return found


class GuideTests(unittest.TestCase):
    def test_guide_command_prints_the_file(self):
        code, out, _ = run_cli("guide")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), GUIDE.read_text(encoding="utf-8").strip())
        code, out, _ = run_cli("guide", "--path")
        self.assertEqual((code, Path(out.strip())), (0, GUIDE))

    def test_window_tab_shows_the_same_file(self):
        self.assertEqual(gui.GUIDE_FILE, GUIDE)
        self.assertEqual(gui.guide_text(), GUIDE.read_text(encoding="utf-8"))
        self.assertIn("isn't there", gui.guide_text(Path(_TEST_HOME) / "no-such-guide.txt"))

    def test_every_command_in_the_guide_is_a_real_command(self):
        # The guide is read by small models that copy commands exactly: each one must parse as written.
        parser = cli.build_parser()
        launcher_cmds = {"app", "monitor", "status", "where", "install", "uninstall"}
        commands = guide_commands()
        self.assertGreater(len(commands), 20)
        for text in commands:
            raw_words = [w.replace("JOB_ID", "1") for w in shlex.split(text)]
            if not raw_words or raw_words[0] in launcher_cmds:
                continue                                         # launcher-only verbs handled before garlic.sh
            if raw_words[:1] == ["tool"] and len(raw_words) > 2 and raw_words[2] == "name=value":
                continue                                         # the quick reference's placeholder line
            words = ["laptop" if w == "NAME" else w for w in raw_words]
            with self.subTest(command=text), redirect_stderr(io.StringIO()):
                try:
                    parser.parse_args(words)
                except SystemExit as e:
                    self.fail(f"the guide's command doesn't parse: {text} (exit {e.code})")

    def test_guide_has_the_parts_a_newcomer_needs(self):
        text = GUIDE.read_text(encoding="utf-8")
        for heading in ("0. QUICK REFERENCE", "2. FIRST-TIME SETUP", "6. REAL CONSOLES", "8. ORIGINAL XBOX MATH",
                        "12. IF SOMETHING FAILS"):
            self.assertIn(heading, text)
        # Only the documentation addresses the release check allows.
        for address in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
            self.assertIn(address, ("192.168.1.50", "192.168.1.60", "192.168.1.20"))


class ToolCommandTests(unittest.TestCase):
    def test_arguments_take_the_schemas_types(self):
        schema = {"properties": {"n": {"type": "integer"}, "x": {"type": "number"}, "on": {"type": "boolean"},
                                 "obj": {"type": "object"}, "imm": {"type": "array"}, "s": {"type": "string"}}}
        got = cli.tool_arguments(schema, ["n=0x10", "x=1.5", "on=yes", 'obj={"fa":"1.0"}', "imm=[5,2]", "s=a=b"])
        self.assertEqual(got, {"n": 16, "x": 1.5, "on": True, "obj": {"fa": "1.0"}, "imm": [5, 2], "s": "a=b"})
        for bad in (["n=ten"], ["on=maybe"], ["obj={nope"], ["justaword"], ["=1"], ["obj=fa:1"], ["obj=fa=1,=2"]):
            with self.assertRaises(ValueError, msg=bad):
                cli.tool_arguments(schema, bad)

    def test_shell_safe_comma_form(self):
        """The guide's commands have no quotes or braces, so they work in PowerShell and cmd as typed."""
        schema = {"properties": {"obj": {"type": "object"}, "imm": {"type": "array"}}}
        self.assertEqual(cli.tool_arguments(schema, ["obj=fa=1.5,fc=2,fb=0x3e800000", "imm=5,0x2"]),
                         {"obj": {"fa": "1.5", "fc": "2", "fb": "0x3e800000"}, "imm": [5, 2]})
        self.assertEqual(json.loads(cli.operands_json("fa=1.5, fb=2")), {"fa": "1.5", "fb": "2"})
        self.assertEqual(cli.operands_json('{"fa":"1"}'), '{"fa":"1"}')       # JSON passes through
        for bad in ("fa:1", "fa=", "=1", "1a=2"):
            with self.assertRaises(ValueError, msg=bad):
                cli.operands_json(bad)
        self.assertEqual([cli.plain_number(v) for v in ("5", "0x10", "1.5", "abc")], [5, 16, 1.5, "abc"])
        text, imm = cli.split_operands("va=00,vb=11,imm=4")          # imm slipped among the registers
        self.assertEqual((json.loads(text), imm), ({"va": "00", "vb": "11"}, "4"))
        with self.assertRaises(ValueError):
            cli.operands_json("va=00,imm=4")                         # the tool's operands: imm has its own input

    def test_value_decode_gives_the_bits_the_guide_promises(self):
        code, out, _ = run_cli("tool", "value_decode", "mode=float", "value=1.5", "format=f32")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["f32"]["bits"], "0x3fc00000")

    def test_calc_and_the_listing(self):
        code, out, _ = run_cli("tool", "calc", "expression=17*23")
        self.assertEqual((code, json.loads(out)["value"]), (0, "391"))
        code, out, _ = run_cli("tool")
        self.assertEqual(code, 0)
        self.assertIn("value_decode:", out)
        self.assertNotIn("ask_model", out)               # queue tools have their own commands
        code, out, _ = run_cli("tool", "value_decode", "--help-tool")
        self.assertIn("mode=string (required)", out)

    def test_refusals_are_plain(self):
        code, _, err = run_cli("tool", "ask_model", "prompt=hi")
        self.assertEqual(code, 2)
        self.assertIn("garlic-queue ask", err)
        code, _, err = run_cli("tool", "no_such_tool")
        self.assertEqual(code, 2)
        self.assertIn("garlic-queue tool lists them", err)
        code, _, err = run_cli("tool", "calc", "17*23")
        self.assertEqual(code, 2)
        self.assertIn("name=value", err)


if __name__ == "__main__":
    unittest.main()
