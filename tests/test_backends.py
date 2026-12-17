"""Other places a question can go (garlic_queue/backends.py, the backend setting): a program on this computer
(cmd:) or another MCP server's tool (mcp:), used by the client in place of a server. Nothing here uses the network.

Run from the project folder:  python -m unittest discover -s tests
"""
import atexit
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
_TEST_HOME = tempfile.mkdtemp(prefix="garlic-queue-test-home-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["GARLIC_QUEUE_HOME"] = _TEST_HOME
os.environ.pop("GARLIC_QUEUE_CONFIG", None)

from garlic_queue import backends, config  # noqa: E402
from garlic_queue.client import Client, LLMError, ReplyCutOff  # noqa: E402


def tearDownModule():
    shutil.rmtree(_TEST_HOME, ignore_errors=True)


# A tiny MCP server over standard input and output: answers initialize, pings us once, and its "ask" tool answers
# with the prompt reversed (so the test can see the prompt arrived whole).
MCP_SERVER = r'''
import json, sys
def send(m):
    sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize":
        send({"jsonrpc": "2.0", "id": 99, "method": "ping"})
        send({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {}}})
    elif m.get("method") == "tools/call":
        args = m["params"]["arguments"]
        if m["params"]["name"] != "ask":
            send({"jsonrpc": "2.0", "id": m["id"], "result": {"isError": True,
                  "content": [{"type": "text", "text": "no such tool"}]}})
        else:
            send({"jsonrpc": "2.0", "id": m["id"], "result": {"content": [
                {"type": "text", "text": "got:" + args[sorted(args)[0]][::-1]}]}})
'''


def quoted(path):
    """A path as one word of a command line, on this system's rules."""
    return f'"{path}"' if os.name == "nt" else shlex.quote(str(path))


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="garlic-backend-"))
        self.python = quoted(sys.executable)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def script(self, name, text):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return quoted(path)

    def client(self, backend, **kw):
        s = config.Settings(backend=backend, data_dir=str(self.tmp / "data"), timeout_seconds=30, **kw)
        return Client(config.validate(s), opener=self.no_network)

    @staticmethod
    def no_network(*_args, **_kw):
        raise AssertionError("a backend must not use the network")

    def test_program_answers_and_thinking_is_removed(self):
        echo = self.script("model.py", "import sys\nq = sys.stdin.read()\n"
                                       "print('<think>adding</think>', len(q.split()))\n")
        client = self.client(f"cmd:{self.python} {echo}")
        answer, seconds = client.chat("one two three")
        self.assertEqual(answer, "3")
        self.assertGreaterEqual(seconds, 0)

    def test_conversation_reaches_a_program_as_one_text(self):
        echo = self.script("echo.py", "import sys\nsys.stdout.write(sys.stdin.read())\n")
        client = self.client(f"cmd:{self.python} {echo}")
        answer, _ = client.chat([{"role": "system", "content": "Be brief."},
                                 {"role": "user", "content": "What is 2+2?"}])
        self.assertIn("[Instructions]\nBe brief.", answer)
        self.assertIn("[User]\nWhat is 2+2?", answer)
        self.assertTrue(answer.endswith("[Assistant]"))

    def test_failing_program_is_an_error_naming_only_the_program(self):
        bad = self.script("broken.py", "import sys\nsys.stderr.write('model file missing')\nsys.exit(3)\n")
        client = self.client(f"cmd:{self.python} {bad} --secret-flag")
        with self.assertRaises(LLMError) as caught:
            client.chat("hi")
        message = str(caught.exception)
        self.assertIn("exit code 3", message)
        self.assertIn("model file missing", message)
        self.assertNotIn("--secret-flag", message)

    def test_unfinished_thinking_is_a_cut_off(self):
        thinker = self.script("thinker.py", "print('<think>still going')\n")
        with self.assertRaises(ReplyCutOff):
            self.client(f"cmd:{self.python} {thinker}").chat("hi")

    def test_empty_answer_is_an_error(self):
        quiet = self.script("quiet.py", "pass\n")
        with self.assertRaises(LLMError):
            self.client(f"cmd:{self.python} {quiet}").chat("hi")

    def test_key_reaches_the_program_only_through_its_environment_and_never_comes_back(self):
        os.environ["GARLIC_TEST_BACKEND_KEY"] = "k3y-0123456789abcdef"
        try:
            leak = self.script("leak.py", "import os\nprint('my key is', os.environ['GARLIC_TEST_BACKEND_KEY'])\n")
            client = self.client(f"cmd:{self.python} {leak}", api_key_env="GARLIC_TEST_BACKEND_KEY")
            answer, _ = client.chat("hi")
        finally:
            del os.environ["GARLIC_TEST_BACKEND_KEY"]
        self.assertEqual(answer, "my key is [key hidden]")

    def test_mcp_tool_answers(self):
        server = self.script("server.py", MCP_SERVER)
        answer, _ = self.client(f"mcp:{self.python} {server}#ask").chat("abc")
        self.assertEqual(answer, "got:cba")

    def test_mcp_tool_problem_is_an_error(self):
        server = self.script("server.py", MCP_SERVER)
        with self.assertRaises(LLMError) as caught:
            self.client(f"mcp:{self.python} {server}#other").chat("abc")
        self.assertIn("no such tool", str(caught.exception))

    def test_context_window_comes_from_settings_without_asking_anyone(self):
        echo = self.script("echo.py", "print('x')\n")
        self.assertEqual(self.client(f"cmd:{self.python} {echo}").context_tokens(), 4096)
        self.assertEqual(self.client(f"cmd:{self.python} {echo}", context_tokens=8192).context_tokens(), 8192)

    def test_nesting_stops(self):
        echo = self.script("echo.py", "print('x')\n")
        client = self.client(f"cmd:{self.python} {echo}")
        os.environ[backends.DEPTH_VARIABLE] = str(backends.MAX_DEPTH)
        try:
            with self.assertRaises(LLMError) as caught:
                client.chat("hi")
        finally:
            del os.environ[backends.DEPTH_VARIABLE]
        self.assertIn("nested", str(caught.exception))

    def test_openai_backend_becomes_base_url(self):
        s = config.validate(config.Settings(backend="openai:http://192.168.1.50:8080#small",
                                            data_dir=str(self.tmp / "data")))
        self.assertEqual((s.base_url, s.model, s.backend, s.backend_kind), ("http://192.168.1.50:8080", "small", "", ""))

    def test_bad_settings_are_refused(self):
        for spec in ("cmd:", "mcp:server", "ftp:thing", "openai:"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                config.validate(config.Settings(backend=spec, data_dir=str(self.tmp / "data")))


if __name__ == "__main__":
    unittest.main()
