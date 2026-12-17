"""Tests that need no real LLM server: a tiny fake OpenAI-style server runs on this computer for the duration.

Run from the project folder:  python -m unittest discover -s tests
"""
import atexit
import re
import time
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from contextlib import redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import replace
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from garlic_queue import cli, config  # noqa: E402

# The tests never touch a real settings file or data folder: everything "portable" goes to a throwaway folder.
_TEST_HOME = tempfile.mkdtemp(prefix="garlic-queue-test-home-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["GARLIC_QUEUE_HOME"] = _TEST_HOME
os.environ.pop("GARLIC_QUEUE_CONFIG", None)
from garlic_queue.client import Client, LLMError, PromptTooLarge, estimate_tokens, strip_thinking  # noqa: E402
from garlic_queue.client import ReplyCutOff, _error_detail  # noqa: E402
from garlic_queue.queue import JobStore, Runner, pick_next  # noqa: E402
from garlic_queue.tally import Tally  # noqa: E402
from garlic_queue.tasks.log_triage import judge, scrub  # noqa: E402
from garlic_queue.tasks.review_loop import code_block_of, verdict_of  # noqa: E402
from garlic_queue.wiki import LOOKUP_LINE, ask_with_wiki, html_to_text  # noqa: E402


class FakeServer:
    """Answers /props, /v1/models and /v1/chat/completions. `reply(messages)` decides each answer."""

    def __init__(self, reply, n_ctx=8192, key=None):
        outer = self
        self.reply, self.n_ctx, self.key, self.requests = reply, n_ctx, key, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self):
                return outer.key is None or self.headers.get("Authorization") == "Bearer " + outer.key

            def do_GET(self):
                if not self._authorized():
                    return self._send(401, {"error": "bad key"})
                if self.path == "/props":
                    return self._send(200, {"default_generation_settings": {"n_ctx": outer.n_ctx}})
                if self.path == "/v1/models":
                    return self._send(200, {"data": getattr(outer, "models", None) or [{"id": "fake"}]})
                self._send(404, {})

            def do_POST(self):
                if not self._authorized():
                    return self._send(401, {"error": "bad key"})
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                text = outer.reply(body["messages"])
                choice = text if isinstance(text, dict) else {"message": {"role": "assistant", "content": text}}
                self._send(200, {"choices": [choice]})

        # The loopback address: only this computer can reach the fake server.
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def settings_for(url, data_dir, **extra):
    s = config.Settings(base_url=url, data_dir=str(data_dir), pause_seconds=0, timeout_seconds=10)
    for k, v in extra.items():
        setattr(s, k, v)
    return s


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


class ConfigTests(TempDirCase):
    def test_file_then_env_override(self):
        p = self.tmp / "c.toml"
        p.write_text('[server]\nbase_url = "http://localhost:9999"\n[limits]\ncontext_tokens = 2048\n')
        s = config.load(str(p), environ={"GARLIC_QUEUE_MODEL": "m1"})
        self.assertEqual(s.base_url, "http://localhost:9999")
        self.assertEqual(s.context_tokens, 2048)
        self.assertEqual(s.model, "m1")
        s = config.load(str(p), environ={"GARLIC_QUEUE_BASE_URL": "http://localhost:7777/v1"})
        self.assertEqual(s.chat_url, "http://localhost:7777/v1/chat/completions")
        self.assertEqual(s.server_root, "http://localhost:7777")

    def test_api_addresses_for_each_kind_of_server(self):
        cases = {
            # base_url: (chat_url, models_url, server_root)
            "http://localhost:8080": ("http://localhost:8080/v1/chat/completions",
                                      "http://localhost:8080/v1/models", "http://localhost:8080"),
            "http://localhost:1234/v1": ("http://localhost:1234/v1/chat/completions",
                                         "http://localhost:1234/v1/models", "http://localhost:1234"),
            "http://localhost:11434/v1/": ("http://localhost:11434/v1/chat/completions",
                                           "http://localhost:11434/v1/models", "http://localhost:11434"),
            "https://generativelanguage.googleapis.com/v1beta/openai/": (
                "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                "https://generativelanguage.googleapis.com/v1beta/openai/models",
                "https://generativelanguage.googleapis.com"),
            "https://example.test/api/v1": ("https://example.test/api/v1/chat/completions",
                                            "https://example.test/api/v1/models", "https://example.test/api"),
            "https://example.test/llm": ("https://example.test/llm/v1/chat/completions",
                                         "https://example.test/llm/v1/models", "https://example.test/llm"),
            "http://localhost:8080/v1/chat/completions": ("http://localhost:8080/v1/chat/completions",
                                                          "http://localhost:8080/v1/models", "http://localhost:8080"),
        }
        for base, (chat, models, root) in cases.items():
            s = config.Settings(base_url=base)
            self.assertEqual((s.chat_url, s.models_url, s.server_root), (chat, models, root), base)

    def test_thinking_cut_off_and_google_errors(self):
        # Templates that put the opening <think> in the prompt: the reply only has the closing tag.
        self.assertEqual(strip_thinking("planning... </think> answer"), "answer")
        self.assertEqual(strip_thinking("<think>a</think> b <think>c</think> d"), "b  d")
        # Google can wrap errors in a list.
        self.assertEqual(_error_detail(b'[{"error": {"code": 400, "message": "API key not valid"}}]'),
                         "API key not valid")

        def opener_for(payload):
            class Reply:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self):
                    return json.dumps(payload).encode()
            return lambda req, timeout=None: Reply()

        s = config.Settings(context_tokens=8192)
        length_empty = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
        with self.assertRaises(ReplyCutOff):
            Client(s, opener=opener_for(length_empty)).chat("hi", max_tokens=50)
        unfinished = {"choices": [{"message": {"content": "<think>still going"}, "finish_reason": "length"}]}
        with self.assertRaises(ReplyCutOff):
            Client(s, opener=opener_for(unfinished)).chat("hi", max_tokens=50)
        empty = {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}
        with self.assertRaises(LLMError) as caught:
            Client(s, opener=opener_for(empty)).chat("hi")
        self.assertNotIsInstance(caught.exception, ReplyCutOff)
        listed = [{"error": {"code": 400, "message": "API key not valid"}}]
        with self.assertRaisesRegex(LLMError, "API key not valid"):
            Client(s, opener=opener_for(listed)).chat("hi")
        ok = {"choices": [{"message": {"content": "<think>x</think>ready"}, "finish_reason": "stop"}]}
        self.assertEqual(Client(s, opener=opener_for(ok)).chat("hi")[0], "ready")
        self.assertEqual(config.Settings(base_url="http://h/V1").chat_url, "http://h/V1/chat/completions")

    def test_setting_given_twice_is_refused(self):
        p = self.tmp / "twice.toml"
        p.write_text('base_url = "http://localhost:1234/v1"\n[server]\nbase_url = "http://localhost:8080"\n')
        with self.assertRaisesRegex(ValueError, "base_url is set twice"):
            config.load(str(p), environ={})

    def test_job_names_and_saving_only_the_draft(self):
        from garlic_queue import cli
        from garlic_queue.queue import JobStore
        src = self.tmp / "FUN_1.c"
        src.write_text("int f(void) { return 1; }\n")
        store = JobStore(self.tmp / "data")
        job = store.add("review", {"file": str(src), "goal": "tidy"})
        self.assertEqual(job["name"], "FUN_1.c")
        self.assertEqual(store.add("qa", {"prompt": "hi", "name": "  my   question "})["name"], "my question")
        with self.assertRaises(ValueError):
            store.add("qa", {"prompt": "hi", "name": 5})
        # Not finished yet: nothing to save.
        self.assertEqual(cli.show_result_only(job, str(self.tmp / "out.c")), 1)
        job["status"], job["state"]["draft"] = "done", "int f(void)\n{\n    return 1;\n}"
        out = self.tmp / "out.c"
        self.assertEqual(cli.show_result_only(job, str(out)), 0)
        self.assertEqual(out.read_bytes(), b"int f(void)\n{\n    return 1;\n}\n")
        self.assertEqual(cli.show_result_only(job, str(self.tmp / "missing-dir" / "x.c")), 1)

    def test_key_in_file_is_refused(self):
        p = self.tmp / "c.toml"
        p.write_text('api_key = "abc"\n')
        with self.assertRaises(ValueError):
            config.load(str(p), environ={})

    def test_example_config_parses(self):
        example = Path(cli.__file__).resolve().parent / "config.example.toml"
        s = config.load(str(example), environ={})
        self.assertEqual(s.base_url, "http://localhost:8080")


class ClientTests(TempDirCase):
    def test_chat_context_and_thinking(self):
        srv = FakeServer(lambda m: "<think>hmm</think>ready", n_ctx=4096, key="k")
        try:
            os.environ["GQ_TEST_KEY"] = "k"
            c = Client(settings_for(srv.url, self.tmp, api_key_env="GQ_TEST_KEY"))
            self.assertEqual(c.context_tokens(), 4096)
            answer, _ = c.chat("hi")
            self.assertEqual(answer, "ready")
        finally:
            os.environ.pop("GQ_TEST_KEY", None)
            srv.close()

    def test_size_guard_never_sends(self):
        srv = FakeServer(lambda m: "x", n_ctx=1000)
        try:
            c = Client(settings_for(srv.url, self.tmp, max_reply_tokens=500, safety_margin_tokens=100))
            with self.assertRaises(PromptTooLarge):
                c.chat("word " * 2000)
            self.assertEqual(srv.requests, [])
        finally:
            srv.close()

    def test_key_is_masked_in_answers_and_config(self):
        fake_key = "placeholder-not-a-real-key"
        srv = FakeServer(lambda m: "your key is " + fake_key, key=fake_key)
        try:
            os.environ["GQ_TEST_KEY"] = fake_key
            s = settings_for(srv.url, self.tmp, api_key_env="GQ_TEST_KEY")
            answer, _ = Client(s).chat("hi")
            self.assertNotIn(fake_key, answer)
            out = io.StringIO()
            with redirect_stdout(out):
                cli.cmd_config(None, s)
            self.assertNotIn(fake_key, out.getvalue())
        finally:
            os.environ.pop("GQ_TEST_KEY", None)
            srv.close()

    def test_reasoning_effort_sent_only_when_set(self):
        srv = FakeServer(lambda m: "ok")
        try:
            Client(settings_for(srv.url, self.tmp)).chat("hi")
            self.assertNotIn("reasoning_effort", srv.requests[-1])
            Client(config.validate(settings_for(srv.url, self.tmp, reasoning_effort=" None "))).chat("hi")
            self.assertEqual(srv.requests[-1]["reasoning_effort"], "none")
            with self.assertRaises(ValueError):
                config.validate(settings_for(srv.url, self.tmp, reasoning_effort="off"))
        finally:
            srv.close()

    def test_thinking_in_separate_field_and_cut_off_answers(self):
        # Servers that return thinking in reasoning_content: only content is the answer. A reply that stops at the
        # token limit is never passed on, whether it stopped while thinking or mid-answer.
        replies = [{"message": {"content": "391", "reasoning_content": "17*23 = 340+51"}, "finish_reason": "stop"},
                   {"message": {"content": "", "reasoning_content": "still going"}, "finish_reason": "length"},
                   {"message": {"content": "def f(x):\n    return", "reasoning_content": "..."},
                    "finish_reason": "length"}]
        srv = FakeServer(lambda m: replies.pop(0))
        try:
            c = Client(settings_for(srv.url, self.tmp))
            self.assertEqual(c.chat("q")[0], "391")
            with self.assertRaisesRegex(ReplyCutOff, "before answering"):
                c.chat("q")
            with self.assertRaisesRegex(ReplyCutOff, "mid-answer"):
                c.chat("q")
        finally:
            srv.close()

    def test_review_requests_share_their_start(self):
        # Servers reuse what they already read when a request starts like the last one: review, compare and revise
        # of one draft must start with the same original-and-draft text.
        from garlic_queue.tasks import review_loop as rl
        state = {"goal": "g", "original": "orig code", "draft": "new code"}
        built = [rl.ReviewLoopTask._size(state, tpl) for tpl in (rl.REVIEW, rl.COMPARE, rl.REVISE)]
        self.assertTrue(all(built))
        prefix = rl.DRAFT_PART.format(original="orig code", draft="new code", fence="```")
        for tpl in (rl.REVIEW, rl.COMPARE, rl.REVISE):
            text = tpl.format(goal="g", original="orig code", draft="new code", fence="```", review="", compare="")
            self.assertTrue(text.startswith(prefix))
        first = rl.DRAFT.format(goal="g", original="orig code", fence="```")
        self.assertTrue(prefix.startswith(rl.ORIGINAL_PART.format(original="orig code", fence="```")))
        self.assertTrue(first.startswith(rl.ORIGINAL_PART.format(original="orig code", fence="```")))

    def test_retry_after_context_length_and_per_job_thinking(self):
        from garlic_queue.client import ServerUnavailable, retry_after_seconds
        self.assertEqual(retry_after_seconds({"Retry-After": "5"}), 5)
        self.assertEqual(retry_after_seconds({"Retry-After": "99999"}), 600)
        self.assertIsNone(retry_after_seconds({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}))
        # A server that lists a model that isn't running (loaded: false) and reports context_length.
        calls = []

        def handler(h):
            if h.path.endswith("/models"):
                body = {"data": [{"id": "big", "loaded": False}, {"id": "small", "loaded": True,
                                                                     "context_length": 65536}]}
                code = 200
            elif h.command == "POST":
                calls.append(1)
                body, code = ({"error": {"message": "busy", "code": "busy"}}, 503) if len(calls) == 1 else \
                    ({"error": {"message": "too long", "code": "context_length_exceeded"}}, 400)
            else:
                body, code = {"error": "no"}, 404
            data = json.dumps(body).encode()
            h.send_response(code)
            if code == 503:
                h.send_header("Retry-After", "5")
            h.send_header("Content-Type", "application/json")
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            h.wfile.write(data)
        httpd, url = tiny_server(handler)
        try:
            c = Client(settings_for(url, self.tmp))
            self.assertEqual(c.context_tokens(), 65536)
            with self.assertRaises(ServerUnavailable) as busy:
                c.chat("q")
            self.assertEqual(busy.exception.retry_after, 5)
            with self.assertRaisesRegex(PromptTooLarge, "chars_per_token"):
                c.chat("q")
        finally:
            httpd.shutdown()
            httpd.server_close()
        store = JobStore(self.tmp / "jobs")
        self.assertEqual(store.add("qa", {"prompt": "p", "reasoning_effort": "High"})["reasoning_effort"], "high")
        self.assertIsNone(store.add("qa", {"prompt": "p"})["reasoning_effort"])
        with self.assertRaises(ValueError):
            store.add("qa", {"prompt": "p", "reasoning_effort": "off"})

    def test_window_job_result_text(self):
        """The Jobs tab shows a job's result in the window: the report when finished, else where it stands."""
        from garlic_queue.gui import job_result_text, next_steps, think_setting
        store = JobStore(self.tmp / "d")
        job = store.add("qa", {"prompt": "why?"})
        self.assertIn("Not answered yet", job_result_text(store, job["id"]))
        self.assertIn("why?", job_result_text(store, job["id"]))
        held = store.add_answering({"prompt": "slow"}, hold_seconds=60)
        self.assertIn("answering it right now", job_result_text(store, held["id"]))
        store.finish_answering(held["id"], answer="because")
        self.assertIn("because", job_result_text(store, held["id"]))
        self.assertIn("Can't read job", job_result_text(store, "nope"))
        self.assertIn("Ask tab", next_steps("linux"))
        self.assertIsNone(think_setting(False))
        self.assertEqual(think_setting(True), "high")

    def test_ps3_layout_matches_the_oracle(self):
        """The 'what goes where' box on the Consoles tab must say what the oracle's engine really does."""
        from garlic_queue.consoles_tab import PS3_LAYOUT
        core = (ROOT_DIR / "console-oracle" / "ps3_oracle_core.py").read_text(encoding="utf-8")
        for fact in ('"/dev_hdd0/packages/ps3-math-node.pkg"', "install_ps3", '"appid": "MATHV0001"',
                     '"ps3-math-node.gnpdrm.pkg"', '"/dev_hdd0/game/" APP_ID_STR "/USRDIR/config.txt"'):
            self.assertIn(fact, core)
        for shown in ("/dev_hdd0/packages/ps3-math-node.pkg", "install_ps3", "/dev_hdd0/game/MATHV0001/",
                      "ps3-math-node.gnpdrm.pkg", "USRDIR/config.txt", "USRDIR/EBOOT.BIN"):
            self.assertIn(shown, PS3_LAYOUT)

    def test_x360_stick_rules(self):
        """XeLL starts files it prefers before xenon.elf (updflash.bin even re-flashes the console): the copy
        refuses such a stick, and the 360 box says the same names the oracle's engine uses."""
        from garlic_queue.consoles_tab import X360_LAYOUT, XELL_FIRST, xell_problem
        stick = self.tmp / "stick"
        stick.mkdir()
        (stick / "notes.txt").write_text("x")
        self.assertIsNone(xell_problem(stick))
        (stick / "UPDFLASH.BIN").write_bytes(b"x")
        self.assertIn("re-flash", xell_problem(stick))
        (stick / "UPDFLASH.BIN").unlink()
        (stick / "kboot.conf").write_text("x")
        self.assertIn("kboot.conf", xell_problem(stick))
        self.assertIn("can't be read", xell_problem(self.tmp / "missing"))
        # One stick for both consoles (owner 2026-12-08: "double check the usb having both folders doesn't cause
        # problems"): the PS3 .pkg, the 360's xenon.elf and the usual folders side by side are fine.
        both = self.tmp / "both"
        for folder in ("PS3", "PS3/UPDATE", "BadUpdatePayload", "Content", "vmlinux"):
            (both / folder).mkdir(parents=True)
        (both / "ps3-math-node.pkg").write_bytes(b"\x7fPKG")
        (both / "xenon.elf").write_bytes(b"\x7fELF")
        self.assertIsNone(xell_problem(both))
        core = (ROOT_DIR / "console-oracle" / "ps3_oracle_core.py").read_text(encoding="utf-8")
        self.assertIn('usb_safety.safe_copy_file(X360_ELF, usb, "xenon.elf")', core)
        self.assertIn('X360_ELF = X360_DIR / "xenon_oracle.elf32"', core)
        for shown in ("xenon.elf", "xenon_oracle.elf32", *XELL_FIRST):
            self.assertIn(shown, X360_LAYOUT)

    def test_connection_bar(self):
        """Owner 2026-12-08: "make sure it's obvious when it's connected". Green with the model and address, else
        red or amber with what's wrong; only the model list is asked for, never a question."""
        from garlic_queue import gui
        self.assertEqual(gui.connection_check(config.Settings(), saved=False)[0], "bad")
        srv = FakeServer(lambda m: "never asked")
        try:
            s = config.Settings(base_url=srv.url, data_dir=str(self.tmp / "d"))
            state, line = gui.connection_check(s)
            self.assertEqual(state, "ok")
            self.assertIn("Connected to fake at 127.0.0.1:", line)
            self.assertEqual(srv.requests, [])                     # no question was sent
            state, line = gui.connection_check(replace(s, model="other"))
            self.assertEqual(state, "warn")
            state, line = gui.connection_check(replace(s, base_url="http://127.0.0.1:9"))
            self.assertEqual(state, "bad")
            self.assertIn("nothing answers at 127.0.0.1:9", line)
        finally:
            srv.close()

    def test_connection_bar_key_missing_or_refused(self):
        """Owner 2026-12-08: the bar was red ("wants a key") while the key worked elsewhere: the window had been
        opened from the app menu, where the key's variable isn't set. The bar now says which of the two it is."""
        import urllib.error
        from garlic_queue import gui

        def refuse(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)
        s = config.Settings(base_url="http://127.0.0.1:9", api_key_env="GQ_TEST_KEY_VAR")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GQ_TEST_KEY_VAR", None)
            state, line = gui.connection_check(s, opener=refuse)
            self.assertEqual(state, "bad")
            self.assertIn("GQ_TEST_KEY_VAR isn't set where this window was opened", line)
            os.environ["GQ_TEST_KEY_VAR"] = "not-the-right-one"
            state, line = gui.connection_check(s, opener=refuse)
            self.assertEqual(state, "bad")
            self.assertIn("refused the key in GQ_TEST_KEY_VAR", line)
            self.assertNotIn("not-the-right-one", line)

    def test_connect_button(self):
        """The one-button setup: finds the program on this computer or at a typed address, in plain words."""
        from garlic_queue import gui
        self.assertEqual(gui.normalize_address(" 192.168.1.20:8080/ "), "http://192.168.1.20:8080")
        self.assertEqual(gui.normalize_address("https://x.example/v1"), "https://x.example/v1")
        self.assertEqual(gui.normalize_address(""), "")
        srv = FakeServer(lambda m: "ready")
        try:
            base = config.Settings(data_dir=str(self.tmp / "d"))
            settings, message = gui.connect(base, srv.url.replace("http://", ""))
            self.assertIsNotNone(settings, message)
            self.assertEqual(settings.model, "fake")
            self.assertIn("Connected", message)
            with mock.patch.object(gui, "LOCAL_SERVERS", (("Nothing", "http://127.0.0.1:9"),)), \
                    mock.patch.object(gui.find_servers, "scan", return_value=[]):
                settings, message = gui.connect(base, "")
            self.assertIsNone(settings)
            self.assertIn("couldn't find a model program", message)
            with mock.patch.object(gui, "LOCAL_SERVERS", (("Nothing", "http://127.0.0.1:9"), ("Fake", srv.url))), \
                    mock.patch.object(gui.find_servers, "scan", return_value=[]):
                settings, message = gui.connect(base, "")
            self.assertIn("Connected to Fake", message)
            settings, message = gui.connect(base, "127.0.0.1:9")
            self.assertIsNone(settings)
            self.assertIn("Nothing answered", message)
            # A server that says which of its models is running (Garlic LLM's package with both models): the
            # running one is listed first and the model setting stays empty, so the server never switches models.
            srv.models = [{"id": "a-big", "loaded": False}, {"id": "b-small", "loaded": True}]
            listed = gui.model_ids(config.Settings(base_url=srv.url))
            self.assertEqual((list(listed), listed.marks_loaded, listed.running), (["b-small", "a-big"], True,
                                                                                   "b-small"))
            settings, message = gui.connect(base, srv.url)
            self.assertEqual(settings.model, "")
            self.assertIn("(model b-small)", message)
            self.assertEqual(gui.connection_check(settings), ("ok", f"Connected to b-small at "
                                                                    f"{gui.address_of(settings)}"))
            self.assertEqual(gui.connect(replace(base, model="a-big"), srv.url)[0].model, "a-big")  # asked for
            self.assertEqual(gui.pick_model("", ["x", "y"]), "x")             # no loaded marks: the first one
        finally:
            srv.close()

    def test_launchers_and_next_steps(self):
        import subprocess
        from garlic_queue.gui import next_steps
        self.assertIn(r".\garlic.bat ask", next_steps("win32"))
        self.assertIn("./garlic.sh ask", next_steps("linux"))
        root = Path(__file__).resolve().parent.parent
        bat = (root / "garlic.bat").read_bytes()
        self.assertIn(b"\r\n", bat)                       # cmd.exe needs Windows line ends
        self.assertIn(b"-m garlic_queue", bat)
        if os.name != "nt":
            out = subprocess.run(["sh", str(root / "garlic.sh"), "--version"], capture_output=True, text=True,
                                 cwd=self.tmp, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertRegex(out.stdout.strip(), r"^\d+\.\d+")

    def test_helpers(self):
        self.assertGreater(estimate_tokens("a" * 35), 9)
        self.assertEqual(strip_thinking("<think>a\nb</think> ok "), "ok")


class TallyTests(TempDirCase):
    def test_add_and_verdict(self):
        t = Tally(self.tmp)
        self.assertEqual(t.add("ask", "topic one", "answered", 1.23), 1)
        self.assertEqual(t.add("queue", "topic | two", "no answer", 0), 2)
        t.set_verdict(1, "right")
        rows = t.rows()
        self.assertEqual(rows[0]["verdict"], "right")
        self.assertIn("topic / two", t.markdown())


class TriageTests(unittest.TestCase):
    LOG = ["start", "WARNING: slow", "step ok", "ERROR: boom", "end"]

    def test_script_owns_verdict(self):
        self.assertEqual(judge(self.LOG, 0, [r"ERROR"], [r"WARNING"])[0], "FAIL")
        self.assertEqual(judge(self.LOG, 0, [], [r"WARNING"])[0], "WARN")
        self.assertEqual(judge(self.LOG, 0)[0], "PASS")
        self.assertEqual(judge(self.LOG, 3)[0], "FAIL")

    def test_scrub(self):
        line = scrub("user a.b@example.com at 203.0.113.7 wrote /home/exampleuser/x and C:\\Users\\exampleuser\\y " + "Z" * 40)
        for secret in ("example.com", "203.0.113.7", "/home/exampleuser", "Users", "Z" * 40):
            self.assertNotIn(secret, line)


class ReviewHelperTests(unittest.TestCase):
    def test_verdict_and_code(self):
        self.assertEqual(verdict_of("blah\nVERDICT: clean"), "CLEAN")
        self.assertEqual(verdict_of("no verdict"), "ISSUES")
        self.assertEqual(verdict_of("VERDICT: CLEAN ... VERDICT: ISSUES"), "ISSUES")
        self.assertEqual(code_block_of("x\n```py\nprint(1)\n```\n"), "print(1)")


def scripted_reviewer(messages):
    prompt = messages[-1]["content"]
    if "Rewrite the original" in prompt:
        return "```python\ndef f(v):\n    return [x for x in v if x % 2 == 0]\n```\nrisks: none"
    return "Looks equivalent.\nVERDICT: CLEAN"


class QueueTests(TempDirCase):
    def run_queue(self, srv, **extra):
        s = settings_for(srv.url, self.tmp, **extra)
        runner = Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None)
        runner.run(once=True)
        return JobStore(s.data_path)

    def test_context_window_is_respected_everywhere(self):
        # 4096-token server, 1500-token replies: about 8,000 characters per request.
        def grower(messages):
            text = messages[-1]["content"]
            if "Rewrite the original" in text or "Fix them" in text:
                return "```\n" + "x = 1  # padding\n" * 600 + "```"   # a draft far bigger than the original
            return "Looks fine.\nVERDICT: ISSUES"
        srv = FakeServer(grower, n_ctx=4096)
        try:
            s = settings_for(srv.url, self.tmp)
            store = JobStore(s.data_path)
            huge = store.add("review", {"goal": "tidy", "original": "y = 2\n" * 1200})
            grows = store.add("review", {"goal": "tidy", "original": "y = 2\n"})
            log = self.tmp / "wide.log"
            log.write_text("start\n" + ("ERROR " + "z" * 5000 + "\n") * 60 + "end\n")
            tri = store.add("triage", {"log": str(log), "exit_code": 1, "fail_patterns": ["ERROR"]})
            store = self.run_queue(srv)
            big = store.load(huge["id"])
            self.assertEqual(big["status"], "too large")      # refused before any call was spent
            self.assertEqual(big["calls"], [])
            g = store.load(grows["id"])
            self.assertEqual(g["status"], "unsure")           # kept its draft instead of failing
            self.assertIn("context window", g["state"]["note"])
            tr = store.load(tri["id"])
            self.assertEqual(tr["status"], "done")
            self.assertEqual(tr["state"]["verdict"], "FAIL")
            self.assertIn("to fit its context window", tr["state"]["summary_note"])
            self.assertTrue(all(len(line) <= 506 for line in tr["state"]["picked"]))
            for body in srv.requests:                        # nothing sent was bigger than the window allows
                chars = sum(len(m["content"]) for m in body["messages"])
                self.assertLessEqual(chars / 3.5 + body["max_tokens"], 4096)
        finally:
            srv.close()

    def test_server_with_no_room_left(self):
        # The server reports 1024 tokens but replies may be 1500: nothing can fit. Nothing may be sent, the review
        # must end "too large" at once, and the triage must still give its verdict, without a summary.
        srv = FakeServer(lambda m: "VERDICT: CLEAN", n_ctx=1024)
        try:
            s = settings_for(srv.url, self.tmp)
            store = JobStore(s.data_path)
            rev = store.add("review", {"goal": "tidy", "original": "y = 2\n"})
            log = self.tmp / "a.log"
            log.write_text("ok\nFAILED here\n")
            tri = store.add("triage", {"log": str(log), "fail_patterns": ["FAILED"], "name": "bad\x1b[31mname"})
            store = self.run_queue(srv)
            self.assertEqual(store.load(rev["id"])["status"], "too large")
            t = store.load(tri["id"])
            self.assertEqual((t["status"], t["state"]["verdict"], t["state"]["summary"]), ("done", "FAIL", None))
            self.assertNotIn("\x1b", t["name"])
            self.assertEqual(srv.requests, [])
        finally:
            srv.close()

    def test_base_url_edge_cases(self):
        s = config.validate(config.Settings(base_url="  http://localhost:1234/v1 "))
        self.assertEqual(s.base_url, "http://localhost:1234/v1")
        for bad in ("http://user:hunter2pass@host:8080", "https://h/v1?api-version=1", "http://h/v 1"):
            with self.assertRaises(ValueError) as caught:
                config.validate(config.Settings(base_url=bad))
            self.assertNotIn("hunter2pass", str(caught.exception))

    def test_instruction_oracle_link(self):
        """The PS3 / 360 oracle: addresses and keys from its builder, keys only in the client's environment and
        never in output, status from a fake console, and the MCP tools listed only when it is set up."""
        from garlic_queue import consoles, gui
        from garlic_queue.mcp_server import McpServer
        fake_key, env_key = "builder-key-0123456789abcdef", "env-key-abcdef0123456789"

        class FakeConsole(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/":
                    body, code = b"<html>oracle</html>", 200
                elif self.headers.get("X-API-Key") == env_key:
                    body, code = json.dumps({"board": "Falcon"}).encode(), 200
                else:
                    body, code = b"{}", 401
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeConsole)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        port = httpd.server_address[1]
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "oracle"
            (folder / "tools").mkdir(parents=True)
            (folder / "tools" / "oracle_client.py").write_text(
                "import os, sys\n"
                "print('args', ' '.join(sys.argv[1:]))\n"
                "print('ps3 key', os.environ.get('PS3_API_KEY'))\n"
                "print('x360 key set', bool(os.environ.get('X360_API_KEY')))\n")
            (folder / "builder_config.json").write_text(json.dumps(
                {"ps3_ip": "127.0.0.1", "port": str(port), "api_key": fake_key, "x360_ip": "", "x360_key": ""}))
            off = config.Settings(oracle_dir=str(Path(d) / "nowhere"))
            with mock.patch.object(config, "BUNDLED_ORACLE", "no-such-folder"):
                self.assertIn("not found", consoles.oracle_problem(config.Settings()))
            self.assertIn("oracle_dir doesn't point", consoles.oracle_problem(config.Settings(oracle_dir=d)))
            s = config.Settings(oracle_dir="oracle", base_dir=d,             # relative to the settings file
                                data_dir=str(Path(d) / "data"))
            self.assertIsNone(consoles.oracle_problem(s))
            found = consoles.consoles(s, environ={})
            self.assertEqual(list(found), ["ps3"])
            self.assertEqual(found["ps3"]["url"], f"http://127.0.0.1:{port}")
            self.assertEqual(found["ps3"]["key_from"], "the oracle builder")
            self.assertNotIn(fake_key, json.dumps(found))
            # The builder's key is wrong for this console; the environment's is right.
            self.assertIn("the key is wrong", consoles.status_lines(s, environ={})[0])
            self.assertIn("ready", consoles.status_lines(s, environ={"PS3_API_KEY": env_key})[0])
            self.assertIn("Falcon", consoles.status_lines(s, environ={"PS3_API_KEY": env_key})[0])
            self.assertIn("isn't a private-network address",
                          consoles.status_lines(replace(s, ps3_url="http://8.8.8.8:8080"), environ={})[0])
            # The window's online lights: the same answers as one word each, and a key fingerprint, never the key.
            self.assertEqual(consoles.console_status(s, "ps3", environ={})["state"], "wrong-key")
            online = consoles.console_status(s, "ps3", environ={"PS3_API_KEY": env_key})
            self.assertEqual((online["state"], online["model"]), ("online", "Falcon"))  # no table here: not judged
            self.assertEqual(consoles.console_status(s, "x360", environ={})["state"], "unset")
            self.assertIsNone(consoles.console_ident(s, "x360", environ={}))
            ident = consoles.console_ident(s, "ps3", environ={})
            self.assertNotIn(fake_key, json.dumps(ident))
            self.assertNotEqual(ident, consoles.console_ident(s, "ps3", environ={"PS3_API_KEY": env_key}))
            self.assertEqual(consoles.light("online"), ("ok", "online"))
            self.assertEqual(consoles.light("offline")[0], "bad")
            self.assertEqual(consoles.light("http-500")[0], "warn")
            closed = replace(s, ps3_url="http://127.0.0.1:9")                  # nothing listens there
            self.assertEqual(consoles.console_status(closed, "ps3", environ={})["state"], "offline")
            (folder / "oracle").mkdir()
            (folder / "oracle" / "ops_table.py").write_text(
                "def table(which):\n    return [which]\ndef table_hash(ops):\n    return 'expected-hash'\n")
            consoles._TABLE_MODULES.clear()
            self.assertEqual(consoles.console_status(s, "ps3", environ={"PS3_API_KEY": env_key})["state"],
                             "rebuild")                                     # answers, but not with this table
            self.assertFalse(list((folder / "oracle").glob("__pycache__")))   # no cache files left in its folder
            argv, env = consoles.client_command(s, "selftest", environ={})
            self.assertNotIn(fake_key, " ".join(argv))                     # keys never on the command line
            self.assertEqual(env["PS3_API_KEY"], fake_key)
            code, output = consoles.run_client(s, "selftest", environ={})
            self.assertEqual(code, 0)
            self.assertIn(f"--ps3 http://127.0.0.1:{port}", output)
            self.assertIn("ps3 key ***", output)                            # wiped even if the client prints it
            self.assertNotIn(fake_key, output)
            from garlic_queue import console_use
            used = console_use.load(s.data_path)
            self.assertEqual((used["ps3"]["calls"], used["ps3"]["instructions"], used["x360"]["calls"]), (1, 0, 0))
            with self.assertRaises(ValueError):
                consoles.client_command(s, "compare", environ={})          # needs both consoles
            with self.assertRaises(ValueError):
                consoles.client_command(s, "exec", on="x360", environ={})
            self.assertEqual(consoles.client_command(s, "rust", ["--in", "a", "--out", "b"], environ={})[0][-5:],
                             ["rust", "--in", "a", "--out", "b"])
            # MCP: the console tools appear only with the oracle set up, and their output is masked too.
            server = McpServer(replace(s, data_dir=str(Path(d) / "data")), run_queue=False, log=lambda m: None)
            names = {t["name"] for t in server.tools()}
            self.assertTrue({"oracle_status", "oracle_exec", "oracle_compare", "oracle_sweep"} <= names)
            reply = server.call_tool("oracle_exec", {"console": "ps3", "op": "fres", "imm": [1, 2],
                                                     "operands": {"fb": "0x3ff8000000000000"}})
            text = reply["content"][0]["text"]
            self.assertFalse(reply["isError"])
            self.assertIn("exec --op fres --operands", text)
            self.assertIn("--imm 1,2", text)
            self.assertNotIn(fake_key, text)
            self.assertEqual((console_use.load(s.data_path)["ps3"]["calls"],
                              console_use.load(s.data_path)["ps3"]["instructions"]), (2, 1))
            saved = (Path(s.data_path) / console_use.FILE).read_text(encoding="utf-8")
            self.assertNotIn("127.0.0.1", saved)                             # counts and dates only
            self.assertNotIn(fake_key, saved)
            self.assertIn("helped 2 times (2 calls), 1 instructions run", console_use.summary(s.data_path, "ps3"))
            self.assertEqual(console_use.totals(s.data_path)[:2], (2, 1))
            self.assertEqual(console_use.total_line(s.data_path), "The consoles have helped 2 times: 1 instructions run")
            ask = next(t for t in server.tools() if t["name"] == "ask_model")
            self.assertIn("consoles", ask["inputSchema"]["properties"])          # offered: a console is set up
            plain = McpServer(replace(off, data_dir=str(Path(d) / "data")), run_queue=False, log=lambda m: None)
            self.assertNotIn("oracle_exec", {t["name"] for t in plain.tools()})
            # Nothing set up: no helper options, and the whole list stays small for agents on small models.
            ask = next(t for t in plain.tools() if t["name"] == "ask_model")
            self.assertFalse({"consoles", "wiki"} & set(ask["inputSchema"]["properties"]))
            self.assertLess(len(json.dumps(plain.tools())), 12000)                 # every console's helper tools
            small = McpServer(replace(off, data_dir=str(Path(d) / "data"), tool_profile="none"), run_queue=False,
                              log=lambda m: None)
            self.assertLess(len(json.dumps(small.tools())), 6500)                  # the small-model setup
            self.assertTrue(plain.call_tool("oracle_exec", {"op": "fres"})["isError"])
            self.assertEqual(gui.CONSOLES_TAB, "Consoles")

    def test_oracle_builder_link(self):
        """The in-window build steps load the oracle's own engine without leaving files in its folder."""
        from garlic_queue import consoles
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "tools").mkdir()
            (folder / "tools" / "oracle_client.py").write_text("")
            s = config.Settings(oracle_dir=str(folder))
            if sys.platform.startswith("linux"):
                self.assertIn("ps3_oracle_core.py", consoles.builder_problem(s))
            (folder / "helper_mod.py").write_text("VALUE = 7\n")
            (folder / "ps3_oracle_core.py").write_text(
                "import sys\nsys.path.insert(0, %r)\nimport helper_mod\n"
                "class BuilderBackend:\n    def __init__(self):\n        self.cfg = {'api_key': 'k' * 24, "
                "'x360_key': 'x' * 24, 'ftp_pass': 'pw', 'ps3_ip': ''}\n" % str(folder))
            if not sys.platform.startswith("linux"):
                self.assertIn("Linux", consoles.builder_problem(s))
                return
            self.assertIsNone(consoles.builder_problem(s))
            engine = consoles.builder(s)
            self.assertIs(engine, consoles.builder(s))                    # one engine per folder
            self.assertEqual(consoles.secrets_in(engine.cfg), ["k" * 24, "x" * 24])   # short ones aren't wiped
            self.assertEqual(list(folder.rglob("__pycache__")), [])
            self.assertFalse(consoles.builder_saved(s))
            self.assertFalse(consoles.runtime_ready(s))
            env = folder / ".runtime" / "env" / "bin"
            env.mkdir(parents=True)
            for name in ("make", "python"):
                (env / name).write_text("")
            said = []
            self.assertTrue(consoles.prepare_runtime(s, said.append))    # ready: nothing is run or downloaded
            self.assertEqual(said, [])

    def test_everything_builds(self):
        """tools/check_build.py: all Python compiles, scripts parse, every oracle C file is in a console build and
        the shared C compiles (when this PC has a C compiler)."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("check_build", ROOT_DIR / "tools" / "check_build.py")
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main()
        self.assertEqual(code, 0, out.getvalue())

    def test_logs_kept_and_masked(self):
        """Every command logs to data/logs, keys never reach a log, crashes keep their traceback in the log, and a
        debug report can be made."""
        from garlic_queue import logs
        with tempfile.TemporaryDirectory() as d:
            fake_key = "fake-key-for-tests-0123456789"
            settings_file = Path(d) / "settings.toml"
            settings_file.write_text(f'base_url = "http://127.0.0.1:9"\napi_key_env = "MY_TEST_KEY"\n'
                                     f'data_dir = "{Path(d).as_posix()}/data"\n')
            with mock.patch.dict(os.environ, {"MY_TEST_KEY": fake_key}):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(cli.main(["--config", str(settings_file), "config"]), 0)
                log_file = Path(d) / "data" / "logs" / logs.MAIN_LOG
                self.assertTrue(log_file.is_file())
                text = log_file.read_text()
                self.assertIn("command: config", text)
                self.assertIn("config finished: exit code 0", text)
                logs.get("test").info(f"the key is {fake_key} here")
                self.assertIn("the key is [hidden] here", log_file.read_text())
                self.assertNotIn(fake_key, log_file.read_text())
                # An unexpected error: a short message for the user, the traceback in the log.
                with mock.patch.object(cli, "cmd_config", side_effect=RuntimeError(f"boom {fake_key}")):
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        self.assertEqual(cli.main(["--config", str(settings_file), "config"]), 1)
                self.assertIn("unexpected problem: RuntimeError: boom [hidden]", err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())
                text = log_file.read_text()
                self.assertIn("Traceback", text)
                self.assertNotIn(fake_key, text)
                # logs and the debug report
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(["--config", str(settings_file), "logs", "--lines", "5"]), 0)
                self.assertIn("logs folder:", out.getvalue())
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(["--config", str(settings_file), "logs", "--report"]), 0)
                report = Path(out.getvalue().split("debug report written: ")[1].splitlines()[0])
                body = report.read_text()
                self.assertIn("garlic-queue doctor", body)
                self.assertIn("last lines of garlic-queue.log", body)
                self.assertNotIn(fake_key, body)
                # debug: questions and answers are only logged with it on
                self.assertFalse(logs.debug_on(config.Settings()))
                self.assertTrue(logs.debug_on(config.Settings(log_level="debug")))
                with self.assertRaises(ValueError):
                    config.validate(config.Settings(log_level="loud"))
            logs.setup(config.Settings(data_dir=str(Path(_TEST_HOME) / "data")))   # don't keep the temp folder open

    def test_window_tabs_logic(self):
        """The Jobs tab and your own tabs, without opening a window."""
        import urllib.error
        from garlic_queue import gui
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "good.py").write_text("TITLE = 'Mine'\ndef build(parent, colors):\n    pass\n")
            (folder / "broken.py").write_text("this is not python\n")
            (folder / "_helper.py").write_text("raise SystemExit('never loaded')\n")
            loaded = gui.load_panels(folder)
            self.assertEqual([t for t, _, _ in loaded], ["broken", "Mine"])
            self.assertIsNone(loaded[0][1])
            self.assertIn("didn't load", loaded[0][2])
            self.assertIsNotNone(loaded[1][1])
            self.assertEqual(gui.load_panels(folder / "missing"), [])

            def health(status):
                def opener(req, timeout=None):
                    if status != 200:
                        raise urllib.error.HTTPError(req.full_url, status, "x", None, None)
                    return io.BytesIO(json.dumps({"status": "ok", "busy": True, "waiting": 2}).encode())
                return opener
            s = config.Settings(base_url="http://127.0.0.1:9/v1", data_dir=str(folder / "data"))
            self.assertEqual(gui.server_status(s, health(200)), "Model: connected, busy answering, 2 waiting")
            self.assertEqual("Model: connected", gui.server_status(s, health(404)))
            self.assertIn("can't be reached", gui.server_status(s, health(500)))
            JobStore(s.data_path).add("qa", {"prompt": "hello?"})
            snap = gui.jobs_snapshot(s, health(404))
            self.assertEqual(len(snap["jobs"]), 1)
            self.assertEqual(snap["jobs"][0][2], "queued")
            self.assertIn("1 queued", snap["counts"])
            self.assertIn("Nobody is answering", snap["runner"])

    def test_setup_window_logic(self):
        from garlic_queue import gui
        srv = FakeServer(lambda m: "ready")
        try:
            form = {"base_url": " " + srv.url + "/v1 ", "model": "fake", "context_tokens": "8192",
                    "api_key_env": "MY_KEY_VAR"}
            s = gui.form_to_settings(form)
            self.assertEqual((s.base_url, s.context_tokens), (srv.url + "/v1", 8192))
            self.assertEqual(gui.model_ids(s), ["fake"])
            self.assertTrue(gui.test_connection(s).startswith("It works"))
            path = self.tmp / "sub" / "config.toml"
            gui.save_form(path, s)
            again = config.load(str(path), environ={})
            self.assertEqual((again.base_url, again.model, again.context_tokens, again.api_key_env),
                             (srv.url + "/v1", "fake", 8192, "MY_KEY_VAR"))
            self.assertIn("context_tokens = 8192", path.read_text())      # a number, not text
            gui.save_form(path, s)                                         # saving twice adds no duplicates
            config.load(str(path), environ={})
        finally:
            srv.close()
        self.assertIn("not set", gui.key_status(s, environ={}))
        self.assertNotIn("abc123secret", gui.key_status(s, environ={"MY_KEY_VAR": "abc123secret"}))
        self.assertEqual(gui.env_overrides({"GARLIC_QUEUE_MODEL": "x"}), ["GARLIC_QUEUE_MODEL"])
        for bad in ({"base_url": "localhost:1234"}, {"base_url": "http://h", "context_tokens": "8k"},
                    {"base_url": "http://h", "api_key_env": "sk-abcdefghijklmnopqrstuvwxyz123456"}):
            with self.assertRaises(ValueError):
                gui.form_to_settings(bad)
        # A save that would leave a broken file changes nothing.
        broken = self.tmp / "broken.toml"
        broken.write_text('wiki_zim = "a"\n[wiki]\nwiki_zim = "b"\n')
        before = broken.read_text()
        with self.assertRaises(ValueError):
            gui.save_form(broken, s)
        self.assertEqual(broken.read_text(), before)
        self.assertFalse((self.tmp / "broken.toml.saving").exists())
        with self.assertRaises(ValueError):
            gui.form_to_settings({"base_url": "http://"})
        import urllib.error
        self.assertIn("key", gui.models_problem(urllib.error.HTTPError("u", 401, "no", None, None)))
        dead = gui.form_to_settings({"base_url": "http://127.0.0.1:9", "context_tokens": "4096"})
        self.assertTrue(gui.test_connection(dead).startswith("Not working yet"))
        for name, (address, _) in gui.PRESETS.items():
            if address != "http://":
                gui.form_to_settings({"base_url": address})

    def test_server_outage_never_fails_jobs(self):
        # Nothing listens on port 9 (connection refused): the jobs must keep their place and their failure count,
        # the runner must wait longer each time, and `--once` must give up instead of hanging.
        s = settings_for("http://127.0.0.1:9", self.tmp, context_tokens=4096, max_failures=1)
        store = JobStore(s.data_path)
        job = store.add("qa", {"prompt": "hi"})
        waits = []
        runner = Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None)
        runner._wait = waits.append          # record the waits instead of sleeping through them
        runner.run(once=True)
        self.assertEqual(waits, [15, 30, 60, 120, 240, 480, 600])
        after = store.load(job["id"])
        self.assertEqual((after["status"], after["fails"]), ("queued", 0))
        self.assertIn("waiting for the server", after["error"])
        self.assertEqual(runner.unavailable, Runner.MAX_UNAVAILABLE_ONCE)
        self.assertEqual(Tally(s.data_path).rows(), [])              # no model call, nothing tallied
        # The server comes back: the same job now finishes.
        srv = FakeServer(lambda m: "hello")
        try:
            s2 = settings_for(srv.url, self.tmp)
            Runner(s2, Client(s2), log=lambda m: None, sleep=lambda x: None).run(once=True)
            self.assertEqual(store.load(job["id"])["status"], "done")
        finally:
            srv.close()

    def test_retry_removes_the_old_report(self):
        srv = FakeServer(lambda m: "hello")
        try:
            s = settings_for(srv.url, self.tmp)
            store = JobStore(s.data_path)
            job = store.add("qa", {"prompt": "hi"})
            store = self.run_queue(srv)
            report = store.reports / f"{job['id']}.md"
            self.assertTrue(report.is_file())
            store.retry(job["id"])
            self.assertFalse(report.exists())
            self.assertEqual(store.load(job["id"])["status"], "queued")
        finally:
            srv.close()

    def test_review_loop_converges_and_resumes(self):
        srv = FakeServer(scripted_reviewer)
        try:
            s = settings_for(srv.url, self.tmp)
            store = JobStore(s.data_path)
            job = store.add("review", {"goal": "use a comprehension", "original": "def f(v): ...",
                                       "forbidden_patterns": [r"range\(len\("]})
            # Stop after two calls, as if the computer restarted, then resume.
            Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None).run(once=True, max_steps=2)
            self.assertEqual(store.load(job["id"])["status"], "working")
            store = self.run_queue(srv)
            done = store.load(job["id"])
            self.assertEqual(done["status"], "done")
            self.assertEqual(done["state"]["note"], "converged")
            self.assertEqual(len(done["calls"]), 5)  # draft + 2 passes x (review, compare)
            self.assertTrue((store.reports / f"{job['id']}.md").is_file())
            self.assertEqual(len(Tally(s.data_path).rows()), 5)
        finally:
            srv.close()

    def test_mechanical_check_blocks_convergence(self):
        def stubborn(messages):
            if "Rewrite the original" in messages[-1]["content"] or "Fix them" in messages[-1]["content"]:
                return "```\nfor i in range(len(v)): pass\n```"
            return "VERDICT: CLEAN"
        srv = FakeServer(stubborn)
        try:
            store = JobStore(self.tmp)
            job = store.add("review", {"goal": "g", "original": "o", "forbidden_patterns": [r"range\(len\("],
                                       "max_passes": 2})
            store = self.run_queue(srv)
            self.assertEqual(store.load(job["id"])["status"], "unsure")
        finally:
            srv.close()

    def test_too_large_is_skipped_not_sent(self):
        srv = FakeServer(lambda m: "x", n_ctx=600)
        try:
            store = JobStore(self.tmp)
            big = store.add("qa", {"prompt": "word " * 3000})
            small = store.add("qa", {"prompt": "hi"})
            store = self.run_queue(srv, max_reply_tokens=100)
            self.assertEqual(store.load(big["id"])["status"], "too large")
            self.assertEqual(store.load(small["id"])["status"], "done")
            self.assertEqual(len(srv.requests), 1)
        finally:
            srv.close()

    def test_triage_job_keeps_script_verdict(self):
        srv = FakeServer(lambda m: "All fine, PASS!")  # the model's opinion must not matter
        try:
            store = JobStore(self.tmp)
            job = store.add("triage", {"log_text": "ok\nFATAL thing\n", "fail_patterns": ["FATAL"]})
            store = self.run_queue(srv)
            report = (store.reports / f"{job['id']}.md").read_text()
            self.assertTrue(report.startswith("# Job"))
            self.assertIn("# FAIL", report)
        finally:
            srv.close()

    def test_round_robin(self):
        jobs = [{"id": "1", "track": "a", "created": "1", "priority": 0},
                {"id": "2", "track": "a", "created": "2", "priority": 0},
                {"id": "3", "track": "b", "created": "3", "priority": 0}]
        self.assertEqual(pick_next(jobs)["id"], "1")
        self.assertEqual(pick_next(jobs, "a")["id"], "3")
        self.assertEqual(pick_next(jobs, "b")["id"], "1")

    def test_stop_file(self):
        store = JobStore(self.tmp)
        store.add("qa", {"prompt": "hi"})
        s = settings_for("http://localhost:1", self.tmp)
        r = Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None)
        orig = r.run_one_step

        def step_then_stop(job):
            store.stop_file.write_text("stop")
            return orig(job)
        r.run_one_step = step_then_stop
        self.assertEqual(r.run(), 1)

    def test_retry_gives_unsure_review_more_passes(self):
        store = JobStore(self.tmp)
        job = store.add("review", {"goal": "g", "original": "o", "max_passes": 1})
        self.assertEqual(job["state"]["clean_passes_needed"], 1)
        job["status"], job["state"]["status"], job["state"]["passes"] = "unsure", "unsure", 1
        store.save(job)
        again = store.retry(job["id"])
        self.assertEqual(again["status"], "queued")
        self.assertEqual(again["state"]["max_passes"], 3)

    def test_bad_spec_rejected_at_add(self):
        with self.assertRaises(ValueError):
            JobStore(self.tmp).add("review", {"original": "x"})
        with self.assertRaises(ValueError):
            JobStore(self.tmp).add("nope", {})


class WikiTests(unittest.TestCase):
    def test_lookup_loop(self):
        class FakeWiki:
            def excerpt_for_model(self, title):
                return f"WIKI_RESULT for {title!r}: Paris is the capital."
        calls = []

        def chat(messages, max_tokens):
            calls.append(messages)
            return ("WIKI_LOOKUP: France" if len(calls) == 1 else "Paris."), 0.1
        answer, _, lookups = ask_with_wiki(chat, "Capital of France?", FakeWiki(), rounds=2)
        self.assertEqual((answer, lookups), ("Paris.", 1))
        self.assertIn("Paris is the capital", calls[1][-1]["content"])

    def test_lookups_never_outgrow_the_budget(self):
        class BigWiki:
            def excerpt_for_model(self, title):
                return "x" * 50_000
        sizes = []

        def chat(messages, max_tokens):
            # Content plus the size check's per-message overhead (8 tokens, at most 8 characters each).
            sizes.append(sum(len(m["content"]) for m in messages) + 64 * len(messages))
            return "WIKI_LOOKUP: Anything", 0.0
        ask_with_wiki(chat, "q?", BigWiki(), rounds=3, budget_chars=5000)
        self.assertTrue(all(n <= 5000 for n in sizes), sizes)

    def test_helpers(self):
        self.assertTrue(LOOKUP_LINE.fullmatch("WIKI_LOOKUP: Moon"))
        self.assertEqual(html_to_text("<p>a &amp; b</p><script>x</script>"), "a & b")


class LimitTests(TempDirCase):
    def test_settings_out_of_range_are_named(self):
        p = self.tmp / "c.toml"
        for bad, word in (("timeout_seconds = 1", "timeout_seconds"), ("temperature = 9", "temperature"),
                          ('base_url = "localhost:8080"', "http://"), ('api_key_env = "sk-12 34"', "NAME"),
                          ("max_reply_tokens = 4000", "no room"), ("context_tokens = 100", "at least 512"),
                          ('timeout_seconds = "soon"', "right kind")):
            p.write_text(bad + "\n")
            with self.assertRaises(ValueError) as cm:
                config.load(str(p), environ={})
            self.assertIn(word, str(cm.exception))

    def test_env_value_checked(self):
        with self.assertRaises(ValueError):
            config.load(None, environ={"GARLIC_QUEUE_TIMEOUT": "lots"})

    def test_job_limits(self):
        store = JobStore(self.tmp)
        for spec in ({"goal": "g", "original": "o", "max_passes": 0},
                     {"goal": "g", "original": "o", "max_passes": 99},
                     {"goal": "g", "original": "o", "forbidden_patterns": ["("]},
                     {"goal": "g", "original": "o", "forbidden_patterns": ["x"] * 51}):
            with self.assertRaises(ValueError):
                store.add("review", spec)
        with self.assertRaises(ValueError):
            store.add("qa", {"prompt": "p", "max_tokens": 5})
        with self.assertRaises(ValueError):
            store.add("triage", {"log_text": "x", "fail_patterns": ["["]})

    def test_cli_ranges(self):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit):
            cli.main(["run", "--idle", "0"])
        self.assertIn("1..3600", err.getvalue())
        err = io.StringIO()
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp)
        try:
            with redirect_stderr(err):
                rc = cli.main(["--config", str(self._cfg()), "add", "qa", "--prompt", "x", "--track", "bad name!"])
        finally:
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
        self.assertEqual(rc, 2)
        self.assertIn("track name", err.getvalue())

    def _cfg(self):
        p = self.tmp / "e.toml"
        p.write_text("")
        return p


class RobustnessTests(TempDirCase):
    """Each test here pins down a defect found in review, so it can't come back."""

    def _runner(self, url="http://127.0.0.1:1", **extra):
        s = settings_for(url, self.tmp, **extra)
        return Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None)

    def test_one_runner_only_and_release_keeps_other_lock(self):
        from garlic_queue.queue import RunnerLock
        a = RunnerLock(self.tmp / "runner.lock", stale_seconds=600)
        a.acquire()
        b = RunnerLock(self.tmp / "runner.lock", stale_seconds=600)
        with self.assertRaises(RuntimeError):
            b.acquire()
        b.release()                       # not b's lock: must not delete it
        self.assertTrue(a.owned())
        a.release()
        self.assertFalse((self.tmp / "runner.lock").exists())

    def test_refused_second_runner_keeps_stop_request(self):
        store = JobStore(self.tmp)
        first = self._runner()
        from garlic_queue.queue import RunnerLock
        first.lock = RunnerLock(store.lock_file, 600)
        first.lock.acquire()
        store.stop_file.write_text("stop")
        with self.assertRaises(RuntimeError):
            self._runner().run(once=True)
        self.assertTrue(store.stop_file.exists())
        first.lock.release()

    def test_cancel_during_a_call_wins(self):
        store = JobStore(self.tmp)
        job = store.add("review", {"goal": "g", "original": "o"})

        def reply(messages):
            store.cancel(job["id"])       # the user cancels while the model is writing the draft
            return "```\nx\n```"
        srv = FakeServer(reply)
        try:
            self._runner(srv.url).run(once=True)
        finally:
            srv.close()
        self.assertEqual(store.load(job["id"])["status"], "cancelled")

    def test_failures_must_be_in_a_row(self):
        calls = {"n": 0}

        def flaky(messages):
            # Every other draft answer is unusable (no code block): 3 failures in total, never 3 in a row.
            calls["n"] += 1
            return "not a code block" if calls["n"] % 2 else "```\nok\n```"
        srv = FakeServer(flaky)
        try:
            store = JobStore(self.tmp)
            job = store.add("review", {"goal": "g", "original": "o", "max_passes": 2})
            # Failures land on the draft (call 1) and the revise (call 5), with successes between:
            # 2 failures in total, never 2 in a row, so max_failures = 2 must not fail the job.
            self._runner(srv.url, max_failures=2).run(once=True, max_steps=6)
            done = store.load(job["id"])
            self.assertNotEqual(done["status"], "failed")
            self.assertGreaterEqual(len(done["calls"]), 6)
        finally:
            srv.close()

    def test_retry_of_unsure_review_revises_next(self):
        srv = FakeServer(lambda m: "```\nx\n```" if "Rewrite" in m[-1]["content"] else "VERDICT: ISSUES")
        try:
            store = JobStore(self.tmp)
            job = store.add("review", {"goal": "g", "original": "o", "max_passes": 1})
            self._runner(srv.url).run(once=True)
            self.assertEqual(store.load(job["id"])["status"], "unsure")
            again = store.retry(job["id"])
            self.assertEqual(again["state"]["pending"], "revise")
        finally:
            srv.close()

    def test_retry_refuses_unfinished_job(self):
        store = JobStore(self.tmp)
        job = store.add("qa", {"prompt": "hi"})
        with self.assertRaises(ValueError):
            store.retry(job["id"])

    def test_save_failure_does_not_stop_the_runner(self):
        srv = FakeServer(lambda m: "fine")
        try:
            store = JobStore(self.tmp)
            store.add("qa", {"prompt": "one"})
            store.add("qa", {"prompt": "two"})
            runner = self._runner(srv.url)
            real_save, hits = runner.store.save, {"n": 0}

            def flaky_save(job):
                hits["n"] += 1
                if hits["n"] == 1:
                    raise PermissionError("held by another program")
                real_save(job)
            runner.store.save = flaky_save
            runner.run(once=True, max_steps=5)
            self.assertEqual(store.summary().get("done"), 2)
        finally:
            srv.close()

    def test_broken_tally_line_is_skipped(self):
        t = Tally(self.tmp)
        t.add("ask", "a", "answered", 1)
        with open(t.path, "a", encoding="utf-8") as f:
            f.write('{"call": 2, "ti')       # a power cut mid-write
        self.assertEqual(t.add("ask", "b", "answered", 1), 2)
        self.assertEqual([r["call"] for r in t.rows()], [1, 2])

    def test_key_pasted_as_variable_name_is_never_echoed(self):
        fake = "sk9xPlaceholderNotARealKey123abc"
        p = self.tmp / "c.toml"
        p.write_text(f'api_key_env = "{fake}"\n')
        with self.assertRaises(ValueError) as cm:
            config.load(str(p), environ={})
        self.assertNotIn(fake, str(cm.exception))
        self.assertIn("NAME", str(cm.exception))
        self.assertIs(config.load(None, environ={}).api_key_env, "GARLIC_QUEUE_API_KEY")

    def test_settings_file_quirks(self):
        p = self.tmp / "c.toml"
        p.write_bytes("\ufeffbase_url = 'http://localhost:9'\ntimout_seconds = 5\n".encode("utf-8"))
        s = config.load(str(p), environ={})
        self.assertEqual(s.base_url, "http://localhost:9")
        self.assertTrue(any("timout_seconds" in w for w in s.warnings))
        p.write_text("base_url = http://localhost:9\n")
        with self.assertRaises(ValueError) as cm:
            config.load(str(p), environ={})
        self.assertIn("quotes", str(cm.exception))

    def test_doctor_still_runs_with_broken_settings(self):
        p = self.tmp / "c.toml"
        p.write_text("base_url = http://localhost:9\n")
        out = io.StringIO()
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp)
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = cli.main(["--config", str(p), "doctor", "--no-chat"])
        finally:
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
        self.assertEqual(rc, 1)
        self.assertIn("settings:", out.getvalue())

    def test_text_files_from_any_editor(self):
        q16 = self.tmp / "q16.txt"
        q16.write_bytes("hello?".encode("utf-16"))
        self.assertEqual(cli.read_text_arg("@" + str(q16)), "hello?")
        spec = self.tmp / "job.json"
        spec.write_bytes('\ufeff{"kind": "qa", "prompt": "hi"}'.encode("utf-8"))
        out = io.StringIO()
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp)
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = cli.main(["--config", str(self._empty()), "add", "--spec", str(spec)])
                rc_missing = cli.main(["--config", str(self._empty()), "ask", "@" + str(self.tmp / "nope.txt")])
        finally:
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
        self.assertEqual((rc, rc_missing), (0, 2))

    def test_training_size_is_not_used_as_context(self):
        class Models(FakeServer):
            pass
        srv = FakeServer(lambda m: "x")
        try:
            c = Client(settings_for(srv.url, self.tmp))
            c._get_json = lambda url, timeout=10: ({} if url.endswith("/props") else
                                                    {"data": [{"meta": {"n_ctx_train": 131072}}]})
            self.assertEqual(c.context_tokens(), c.s.fallback_context_tokens)
        finally:
            srv.close()

    def test_wiki_keeps_the_system_prompt(self):
        seen = []

        def chat(messages, max_tokens):
            seen.append(messages[0]["content"])
            return "done", 0.0
        ask_with_wiki(chat, "q", None, system="Answer in French.")
        self.assertIn("Answer in French.", seen[0])

    def _empty(self):
        p = self.tmp / "empty.toml"
        p.write_text("")
        return p


def tiny_server(handler_body):
    """A one-off server on this computer whose every request runs handler_body(handler)."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            handler_body(self)

        def do_POST(self):
            handler_body(self)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


class SecondReviewTests(TempDirCase):
    """Defects found in the second review; each test fails on the code before its fix."""

    def test_utf16_log_still_fails(self):
        log = self.tmp / "build.log"
        log.write_bytes("compiling\nFAILED test_x\n".encode("utf-16"))
        job = JobStore(self.tmp).add("triage", {"log": str(log), "fail_patterns": ["FAILED"]})
        self.assertEqual(job["state"]["verdict"], "FAIL")
        log.write_bytes("FAILED test_x\n".encode("utf-16-le"))    # no marker at all
        self.assertEqual(JobStore(self.tmp).add("triage", {"log": str(log), "fail_patterns": ["FAILED"]})
                         ["state"]["verdict"], "FAIL")

    def test_code_blocks_and_fences(self):
        from garlic_queue.textio import code_block_of, fence_for
        self.assertEqual(code_block_of("Wrap code in ``` like this:\n```py\nx = 1\n```"), "x = 1")
        self.assertIsNone(code_block_of("```\n   \n```"))
        nested = "````md\n# Title\n```py\nx = 1\n```\nend\n````"
        self.assertEqual(code_block_of(nested), "# Title\n```py\nx = 1\n```\nend")
        self.assertEqual(fence_for("has ``` inside"), "````")
        prompts = []
        srv = FakeServer(lambda m: prompts.append(m[-1]["content"]) or "```\ny\n```")
        try:
            store = JobStore(self.tmp)
            store.add("review", {"goal": "g", "original": "doc with ``` fence"})
            s = settings_for(srv.url, self.tmp)
            Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None).run(once=True, max_steps=1)
        finally:
            srv.close()
        self.assertIn("````\ndoc with ``` fence\n````", prompts[0])

    def test_fail_line_always_reaches_the_model(self):
        lines = ["WARNING slow"] * 200 + ["FAILED here", "end"]
        verdict, _, picked = judge(lines, 0, ["FAILED"], ["WARNING"])
        self.assertEqual(verdict, "FAIL")
        self.assertIn("FAILED here", picked)
        self.assertLessEqual(len([p for p in picked if p != "..."]), 120)
        judge(lines, 0, ["FAILED"], [], tail=500, limit=10)     # odd numbers must not break it

    def test_scrub_more_cases(self):
        cases = {"C:\\Users\\Jane Doe\\Docs\\a.log": "Jane",
                 "/srv/some folder/x": "some folder", "~/private/x": "private",
                 "Authorization: Bearer abc123": "abc123", "fe80::1ff:fe23:4567:890a": "fe80",
                 "AKIAABCDEFGHIJ1234XY": "AKIA", "https://intranet.example/x": "intranet",
                 "api_key=xyz": "xyz"}
        for text, secret in cases.items():
            self.assertNotIn(secret, scrub(text), text)
        self.assertEqual(scrub("done at 12:30:45, 3/4 passed"), "done at 12:30:45, 3/4 passed")

    def test_redirect_is_not_followed_and_key_stays(self):
        seen = []
        other, other_url = tiny_server(lambda h: (seen.append(h.headers.get("Authorization")),
                                                  h.send_response(200), h.end_headers()))

        def redirect(h):
            h.send_response(302)
            h.send_header("Location", other_url + "/v1/chat/completions")
            h.end_headers()
        first, first_url = tiny_server(redirect)
        try:
            os.environ["GQ_TEST_KEY"] = "placeholder-key-1234"
            c = Client(settings_for(first_url, self.tmp, api_key_env="GQ_TEST_KEY", context_tokens=4096))
            with self.assertRaises(LLMError) as cm:
                c.chat("hi")
            self.assertIn("redirected", str(cm.exception))
            self.assertEqual(seen, [])
        finally:
            os.environ.pop("GQ_TEST_KEY", None)
            for s in (first, other):
                s.shutdown()
                s.server_close()

    def test_server_errors_are_explained(self):
        def bad_request(h):
            body = json.dumps({"error": {"message": "model is required"}}).encode()
            h.send_response(400)
            h.send_header("Content-Length", str(len(body)))
            h.end_headers()
            h.wfile.write(body)
        srv, url = tiny_server(bad_request)
        try:
            with self.assertRaises(LLMError) as cm:
                Client(settings_for(url, self.tmp, context_tokens=4096)).chat("hi")
            self.assertIn("model is required", str(cm.exception))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_not_an_http_server(self):
        import socket as sock
        listener = sock.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def garbage():
            conn, _ = listener.accept()
            conn.recv(65536)
            conn.sendall(b"HELLO THIS IS NOT HTTP\r\n\r\n")
            conn.close()
        threading.Thread(target=garbage, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            with self.assertRaises(LLMError):
                Client(settings_for(url, self.tmp, context_tokens=4096)).chat("hi")
        finally:
            listener.close()

    def test_retry_after_failed_compare_redoes_compare(self):
        from garlic_queue.tasks.review_loop import ReviewLoopTask
        task = ReviewLoopTask()
        state = task.start({"goal": "g", "original": "o", "max_passes": 3})
        state.update(draft="d", pending="compare", passes=1,
                     steps=[{"kind": "review", "verdict": "ISSUES", "answer": "r"}])
        task.on_retry(state)
        self.assertEqual(state["pending"], "compare")

    def test_wrongly_typed_job_fields_are_clear(self):
        store = JobStore(self.tmp)
        for kind, spec in (("triage", {"log_text": "x", "fail_patterns": [5]}),
                           ("review", {"goal": "g", "original": 123}),
                           ("qa", {"prompt": "p", "system": 7}),
                           ("triage", {"log_text": "x", "exit_code": True}),
                           ("triage", {"log_text": "x", "summarize": "false"}),
                           ("review", {"goal": "g", "original": "o", "redact_patterns": ["x*"]})):
            with self.assertRaises(ValueError, msg=spec):
                store.add(kind, spec)

    def test_answer_printed_even_if_tally_fails(self):
        srv = FakeServer(lambda m: "the answer")
        out = io.StringIO()
        os.environ["GARLIC_QUEUE_BASE_URL"], os.environ["GARLIC_QUEUE_DATA_DIR"] = srv.url, str(self.tmp)
        real_add = Tally.add
        Tally.add = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("lock busy"))
        try:
            empty = self.tmp / "e.toml"
            empty.write_text("")
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = cli.main(["--config", str(empty), "ask", "q?"])
        finally:
            Tally.add = real_add
            os.environ.pop("GARLIC_QUEUE_BASE_URL")
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
            srv.close()
        self.assertEqual(rc, 0)
        self.assertIn("the answer", out.getvalue())

    def test_lookup_requests_as_models_write_them(self):
        from garlic_queue.wiki import find_lookup
        for text in ("WIKI_LOOKUP: Moon", "`WIKI_LOOKUP: Moon`", "**WIKI_LOOKUP:** Moon",
                     "Let me check.\nwiki_lookup: Moon"):
            self.assertEqual(find_lookup(text), "Moon", text)
        self.assertIsNone(find_lookup("You could use WIKI_LOOKUP: here, but no."))
        seen = []
        ask_with_wiki(lambda m, t: (seen.append(m), ("answer", 0.0))[1], "q", None, rounds=0)
        self.assertNotIn("WIKI_LOOKUP", json.dumps(seen))

    def test_short_placeholder_key_is_not_masked(self):
        from garlic_queue.client import mask_secret
        self.assertEqual(mask_secret("ollama is great", "ollama"), "ollama is great")
        self.assertEqual(mask_secret("k=placeholder-key-1234", "placeholder-key-1234"), "k=[key hidden]")


class FakeLibzim:
    """Installs a stand-in `libzim` module (no real .zim file or package needed) for the duration of a test."""

    PAGES = {"Moon": "<p>The Moon is Earth's only natural satellite.</p>", "Luna": None}  # None = redirect

    class Entry:
        def __init__(self, path):
            self.path, self.title = path, path.replace("_", " ")
            self.is_redirect = FakeLibzim.PAGES.get(path, "") is None

        def get_redirect_entry(self):
            return FakeLibzim.Entry("Moon")

        def get_item(self):
            return type("Item", (), {"content": FakeLibzim.PAGES[self.path].encode()})()

    class Archive:
        article_count, all_entry_count, has_title_index, has_fulltext_index = 2, 2, True, False

        def __init__(self, path):
            if not str(path).endswith(".zim"):
                raise RuntimeError("bad file")

        def get_entry_by_path(self, path):
            if path not in FakeLibzim.PAGES:
                raise KeyError(path)
            return FakeLibzim.Entry(path)

        def get_entry_by_title(self, title):
            return self.get_entry_by_path(title)

        main_entry = property(lambda self: FakeLibzim.Entry("Moon"))

        def get_metadata(self, name):
            if name != "Title":
                raise KeyError(name)
            return b"Test Encyclopedia"

    class SuggestionSearcher:
        def __init__(self, archive):
            pass

        def suggest(self, text):
            hits = [p for p in FakeLibzim.PAGES if text.lower() in p.lower()]
            return type("S", (), {"get_results": lambda self, a, b: hits[a:b]})()

    def __enter__(self):
        import types
        self.saved = {k: sys.modules.get(k) for k in ("libzim", "libzim.reader", "libzim.suggestion")}
        root, reader, sugg = (types.ModuleType(n) for n in ("libzim", "libzim.reader", "libzim.suggestion"))
        reader.Archive, sugg.SuggestionSearcher = FakeLibzim.Archive, FakeLibzim.SuggestionSearcher
        sys.modules.update({"libzim": root, "libzim.reader": reader, "libzim.suggestion": sugg})
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v



def make_zim(path, entries, minor=1, compression="xz", main=None, parts=0):
    """Writes a small but complete .zim file the way the openZIM specification lays one out, so the built-in
    reader is tested on a real file. entries: dicts with ns, path, title (optional), and either mime + content
    or redirect (a path in the same namespace). parts > 0 splits it into name.zimaa, name.zimab, ..."""
    import hashlib
    import lzma
    mimes = sorted({e["mime"] for e in entries if "mime" in e})
    ents = sorted(entries, key=lambda e: (e["ns"].encode(), e["path"].encode()))
    where = {(e["ns"], e["path"]): i for i, e in enumerate(ents)}
    blobs, blob_of = [], {}
    for i, e in enumerate(ents):
        if "content" in e:
            blob_of[i] = len(blobs)
            blobs.append(e["content"])
    offsets, pos = [], 4 * (len(blobs) + 1)
    for b in blobs:
        offsets.append(pos)
        pos += len(b)
    offsets.append(pos)
    data = b"".join(struct.pack("<I", o) for o in offsets) + b"".join(blobs)
    if compression == "xz":
        cluster = bytes([4]) + lzma.compress(data, format=lzma.FORMAT_XZ)
    elif compression == "zstd":
        cluster = bytes([5]) + subprocess.run(["zstd", "-q", "-c"], input=data, capture_output=True,
                                              check=True).stdout
    else:
        cluster = bytes([1]) + data
    dirents = []
    for i, e in enumerate(ents):
        if "redirect" in e:
            d = struct.pack("<HBcII", 0xFFFF, 0, e["ns"].encode(), 0, where[(e["ns"], e["redirect"])])
        else:
            d = struct.pack("<HBcIII", mimes.index(e["mime"]), 0, e["ns"].encode(), 0, 0, blob_of[i])
        dirents.append(d + e["path"].encode() + b"\0" + e.get("title", "").encode() + b"\0")
    by_title = sorted(range(len(ents)), key=lambda i: (ents[i]["ns"].encode(),
                                                       (ents[i].get("title") or ents[i]["path"]).encode()))
    mime_list = b"".join(m.encode() + b"\0" for m in mimes) + b"\0"
    path_ptr = 80 + len(mime_list)
    title_ptr = path_ptr + 8 * len(ents)
    dirent_at, p = [], title_ptr + 4 * len(ents)
    for d in dirents:
        dirent_at.append(p)
        p += len(d)
    cluster_ptr = p
    cluster_at = cluster_ptr + 8
    checksum_at = cluster_at + len(cluster)
    main_index = where[main] if main else 0xFFFFFFFF
    header = struct.pack("<IHH16sIIQQQQIIQ", 72173914, 6, minor, b"\x01" * 16, len(ents), 1, path_ptr, title_ptr,
                         cluster_ptr, 80, main_index, 0xFFFFFFFF, checksum_at)
    body = (header + mime_list + b"".join(struct.pack("<Q", o) for o in dirent_at)
            + b"".join(struct.pack("<I", i) for i in by_title) + b"".join(dirents)
            + struct.pack("<Q", cluster_at) + cluster)
    body += hashlib.md5(body).digest()
    path = Path(path)
    if not parts:
        path.write_bytes(body)
        return path
    size = -(-len(body) // parts)
    for n in range(parts):
        Path(str(path) + "a" + "abcdefghijklmnopqrstuvwxyz"[n]).write_bytes(body[n * size:(n + 1) * size])
    return path


GERMAN = [
    {"ns": "C", "path": "Mond", "title": "Mond", "mime": "text/html",
     "content": "<html><body><h1>Mond</h1><p>Der Mond ist der einzige natürliche Satellit der Erde.</p>"
                "<script>alert(1)</script></body></html>".encode()},
    {"ns": "C", "path": "Erdmond", "redirect": "Mond"},
    {"ns": "C", "path": "Hauptseite", "title": "Hauptseite", "mime": "text/html",
     "content": b"<p>Willkommen</p>"},
    {"ns": "C", "path": "Bild.png", "mime": "image/png", "content": b"\x89PNG"},
    {"ns": "M", "path": "Title", "mime": "text/plain", "content": "Wikipedia (Deutsch)".encode()},
    {"ns": "M", "path": "Language", "mime": "text/plain", "content": b"deu"},
    {"ns": "M", "path": "Counter", "mime": "text/plain", "content": b"text/html=2;image/png=1"},
]
OLD_ENGLISH = [
    {"ns": "A", "path": "Moon", "title": "Moon", "mime": "text/html",
     "content": b"<p>The Moon is Earth's only natural satellite.</p>"},
    {"ns": "A", "path": "Luna", "redirect": "Moon"},
    {"ns": "M", "path": "Language", "mime": "text/plain", "content": b"eng"},
]


class ZimReaderTests(TempDirCase):
    """The built-in .zim reader (zimfile.py) and the wiki around it, on real files, with no libzim: any language,
    old and new layouts, split files, odd file names, and every way a file can be missing or broken."""

    def setUp(self):
        super().setUp()
        self.no_libzim = mock.patch("garlic_queue.wiki._import_libzim", return_value=None)
        self.no_libzim.start()

    def tearDown(self):
        self.no_libzim.stop()
        super().tearDown()

    def test_any_language_and_odd_paths(self):
        from garlic_queue.wiki import WikiHelper, ZimWiki
        folder = self.tmp / "Meine Bücher" / "wiki ü 百科"
        folder.mkdir(parents=True)
        zim = make_zim(folder / "wikipedia_de_all_nopic_2026-06.zim", GERMAN, main=("C", "Hauptseite"))
        w = ZimWiki(str(zim))
        self.assertIn("einzige natürliche Satellit", w.get("Mond"))
        self.assertIn("einzige natürliche Satellit", w.get("Erdmond"))        # redirect followed
        self.assertIn("einzige natürliche Satellit", w.get("mond"))           # capitalization fixed
        self.assertNotIn("alert", w.get("Mond"))                              # scripts never reach the model
        self.assertEqual(w.suggest("Mo"), [("Mond", "Mond")])
        facts = w.info()
        self.assertEqual((facts["title"], facts["language"], facts["article_count"], facts["reader"]),
                         ("Wikipedia (Deutsch)", "German", 2, "built-in reader"))
        self.assertIn("Willkommen", w.get_any())
        self.assertIn("unavailable (that entry is a image/png", w.excerpt_for_model("Bild.png"))
        self.assertIn("unavailable (not found)", w.excerpt_for_model("Moon"))
        helper = WikiHelper(w, 2)
        self.assertIn("in German: use article titles in German", helper.prompt())

    def test_old_layout_and_split_files(self):
        from garlic_queue.wiki import WikiHelper, ZimWiki, wiki_ready
        zim = make_zim(self.tmp / "old.zim", OLD_ENGLISH, minor=0, compression="none", parts=3)
        self.assertFalse(zim.exists())                                        # only old.zimaa, .zimab, .zimac
        w = ZimWiki(str(zim))
        self.assertIn("only natural satellite", w.get("Luna"))
        self.assertIn("only natural satellite", ZimWiki(str(zim) + "aa").get("moon"))
        self.assertTrue(wiki_ready(config.Settings(wiki_zim=str(zim))))
        self.assertNotIn("encyclopedia is in", WikiHelper(w, 1).prompt())     # English: no note

    def test_zstd_files(self):
        from garlic_queue import zimfile
        from garlic_queue.wiki import ZimWiki
        if not shutil.which("zstd"):
            self.skipTest("no zstd program to make the test file")
        zim = make_zim(self.tmp / "new.zim", GERMAN, compression="zstd")
        self.assertIn("Satellit", ZimWiki(str(zim)).get("Mond"))
        from garlic_queue import wiki
        wiki._ARTICLE_CACHE.clear()                                          # read it again, not from memory
        with mock.patch.object(zimfile, "_zstd_decoder", return_value=None):  # nothing here can read zstd
            w = ZimWiki(str(zim))
            text = w.excerpt_for_model("Mond")
            self.assertIn("unavailable", text)
            self.assertIn("garlic-queue wiki get-reader", text)
            self.assertEqual(w.info()["language"], "")                       # facts still come back

    def test_missing_damaged_and_wrong_files(self):
        from garlic_queue.wiki import ZimWiki
        good = make_zim(self.tmp / "good.zim", GERMAN)
        cases = {
            "missing": (self.tmp / "gone.zim", "isn't at"),
            "not a zim": (self.tmp / "photo.zim", "not a .zim file"),
            "empty": (self.tmp / "empty.zim", "too small"),
            "cut short": (self.tmp / "half.zim", "past"),
        }
        (self.tmp / "photo.zim").write_bytes(os.urandom(5000))
        (self.tmp / "empty.zim").write_bytes(b"")
        (self.tmp / "half.zim").write_bytes(good.read_bytes()[:300])
        for name, (path, expected) in cases.items():
            w = ZimWiki(str(path))
            with self.assertRaises(LookupError, msg=name) as caught:
                w.get("Mond")
            self.assertIn(expected, str(caught.exception), name)
            text = w.excerpt_for_model("Mond")
            self.assertIn("unavailable", text)
            self.assertNotIn(str(self.tmp), text)                            # the model never sees where it is
            self.assertEqual(w.suggest("Mo"), [])                            # never an error
            self.assertEqual(w.language(), "")
        # Damage inside the content (a corrupt compressed block): an answer without it, never a crash.
        broken = bytearray(good.read_bytes())
        start = broken.index(b"\xfd7zXZ")                                   # the xz block
        broken[start + 40:start + 80] = b"\0" * 40
        (self.tmp / "broken.zim").write_bytes(bytes(broken))
        self.assertIn("unavailable", ZimWiki(str(self.tmp / "broken.zim")).excerpt_for_model("Mond"))

    def test_libzim_that_cant_open_falls_back(self):
        from garlic_queue import wiki
        zim = make_zim(self.tmp / "w.zim", GERMAN)

        class Refuses:
            def __init__(self, path):
                raise RuntimeError("cannot open")
        with mock.patch.object(wiki, "_import_libzim", return_value=Refuses):
            self.assertIn("Satellit", wiki.ZimWiki(str(zim)).get("Mond"))

    def test_cli_without_libzim(self):
        folder = self.tmp / "my wiki ü"
        folder.mkdir()
        zim = make_zim(folder / "w.zim", GERMAN, main=("C", "Hauptseite"))
        cfg = self.tmp / "settings.toml"
        cfg.write_text('base_url = "http://localhost:8080"\n')
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "use", f'"{zim}"']), 0)
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "check"]), 0)
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "get", "Erdmond"]), 0)
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "search", "Mo"]), 0)
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "get", "Sonne"]), 1)
        text = out.getvalue()
        self.assertIn("in German", text)
        self.assertIn("read with built-in reader", text)
        self.assertIn("einzige natürliche Satellit", text)
        (folder / "w.zim").rename(folder / "moved.zim")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "check"]), 1)
        self.assertIn("moved or deleted", out.getvalue())

    def test_streamlined_lookups(self):
        """One request can name several articles and what's needed from each; the matching part comes back even
        when it's deep in a long article; a typo gets close titles; repeats and re-reads cost nothing."""
        from garlic_queue import wiki
        filler = "Astronomers have studied it for centuries and mapped its surface in detail. " * 6
        moon = ("<h1>Moon</h1><p>The Moon is Earth's only natural satellite. " + filler * 4 + "</p>"
                + "".join(f"<h2>Part {i}</h2><p>{filler}</p>" for i in range(8))
                + "<h2>Orbit</h2><p>" + filler + "Its average distance from Earth is 384,399 km.</p>")
        earth = "<p>Earth is the third planet.</p><h2>Size</h2><p>Earth's mean radius is 6,371 km.</p>"
        zim = make_zim(self.tmp / "w.zim", [
            {"ns": "C", "path": "Moon", "title": "Moon", "mime": "text/html", "content": moon.encode()},
            {"ns": "C", "path": "Earth", "title": "Earth", "mime": "text/html", "content": earth.encode()}])
        self.assertEqual(wiki.find_lookup("WIKI_LOOKUP: Moon | distance; Earth | radius; Sun; Mars; Venus"),
                         "Moon | distance; Earth | radius; Sun")                 # at most three at once
        w = wiki.ZimWiki(str(zim), max_chars=1200)
        self.assertGreater(wiki.html_to_text(moon).find("384,399"), 1200)      # far past a plain cut
        helper = wiki.WikiHelper(w, 3)
        text = helper.run("Moon | distance from Earth; Earth | radius", 2000)
        self.assertIn("384,399 km", text)
        self.assertIn("6,371 km", text)
        self.assertIn("Earth's only natural satellite", text)                  # the opening is kept
        self.assertLessEqual(len(text), 2000)
        self.assertIn("already given above", helper.run("Earth | radius", 2000))
        self.assertIn("Close titles: Moon", helper.run("Moom", 2000))
        # No focus named: the question's words pick the part instead.
        helper = wiki.WikiHelper(w, 3)
        helper.question = "How far away is the Moon? What is its distance?"
        self.assertIn("384,399 km", helper.run("Moon", 1500))
        # Read once: the cache answers again even if the file can't be opened any more.
        with mock.patch.object(wiki.ZimWiki, "_open", side_effect=AssertionError("read again")):
            self.assertIn("384,399", wiki.ZimWiki(str(zim)).get("Moon", "distance"))
        # The loop gives the helper its room, and the result fits it.
        sizes = []

        def chat(messages, max_tokens):
            sizes.append(sum(len(m["content"]) for m in messages) + 64 * len(messages))
            return ("WIKI_LOOKUP: Moon | distance; Earth | radius" if len(sizes) == 1 else "It's 384,399 km."), 0.0
        answer, _, uses = wiki.ask_with_wiki(chat, "Moon distance and Earth radius?", wiki.ZimWiki(str(zim)),
                                             budget_chars=5000)
        self.assertEqual((answer, uses, len(sizes)), ("It's 384,399 km.", 1, 2))
        self.assertTrue(all(n <= 5000 for n in sizes), sizes)

    def test_reader_folder_moves_with_the_portable_folder(self):
        from garlic_queue.wiki import reader_folder
        with mock.patch.dict(os.environ, {"GARLIC_QUEUE_HOME": str(self.tmp)}):
            folder = reader_folder()
        self.assertEqual(folder.parent, self.tmp / "libs")
        self.assertIn(sys.platform, folder.name)


class WikiSetupTests(TempDirCase):
    def test_toml_string_round_trip(self):
        import tomllib
        for text in ("C:\\Users\\someone\\wiki\\file.zim", "/data/my wiki/file.zim", "it's here\\x.zim"):
            self.assertEqual(tomllib.loads("v = " + config.toml_string(text))["v"], text)

    def test_set_value_keeps_the_rest(self):
        p = self.tmp / "c.toml"
        p.write_text('[server]\nbase_url = "http://localhost:8080"\n\n[wiki]\nwiki_zim = ""\n')
        config.set_value_in_file(p, "wiki_zim", "D:\\wiki\\a.zim")
        s = config.load(str(p), environ={})
        self.assertEqual((s.base_url, s.wiki_zim), ("http://localhost:8080", "D:\\wiki\\a.zim"))
        q = self.tmp / "flat.toml"
        q.write_text('base_url = "http://localhost:1"\n')
        config.set_value_in_file(q, "wiki_zim", "/w/b.zim")
        self.assertEqual(config.load(str(q), environ={}).wiki_zim, "/w/b.zim")

    def test_lookup_redirect_and_suggestion(self):
        from garlic_queue.wiki import ZimWiki
        zim = self.tmp / "test.zim"
        zim.write_bytes(b"x")
        with FakeLibzim():
            w = ZimWiki(str(zim))
            self.assertIn("natural satellite", w.get("Moon"))
            self.assertIn("natural satellite", w.get("Luna"))       # redirect followed
            self.assertIn("natural satellite", w.get("moo"))        # found through suggestions
            self.assertEqual(w.info()["title"], "Test Encyclopedia")
            self.assertIn("unavailable", w.excerpt_for_model("Nothing Like It"))

    def test_wiki_use_saves_setting(self):
        zim = self.tmp / "my wiki.zim"
        zim.write_bytes(b"x")
        cfg = self.tmp / "settings.toml"
        cfg.write_text('base_url = "http://localhost:8080"\n')
        out = io.StringIO()
        with FakeLibzim(), redirect_stdout(out):
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "use", f'"{zim}"']), 0)
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "get", "Moon"]), 0)
            self.assertEqual(cli.main(["--config", str(cfg), "wiki", "check"]), 0)
        self.assertEqual(config.load(str(cfg), environ={}).wiki_path, str(zim.resolve()))
        self.assertIn("natural satellite", out.getvalue())

    def test_wiki_use_rejects_wrong_files(self):
        part = self.tmp / "x.zim.part"
        part.write_bytes(b"x")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["wiki", "use", str(self.tmp / "missing.zim")]), 1)
            self.assertEqual(cli.main(["wiki", "use", str(part)]), 1)
        self.assertIn("unfinished download", out.getvalue())


class CliTests(TempDirCase):
    def test_doctor_reports_unreachable(self):
        out = io.StringIO()
        os.environ["GARLIC_QUEUE_BASE_URL"] = "http://localhost:1"
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp)
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = cli.main(["--config", str(self._empty_config()), "doctor"])
        finally:
            os.environ.pop("GARLIC_QUEUE_BASE_URL")
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
        self.assertEqual(rc, 1)
        self.assertIn("cannot reach", out.getvalue())

    def test_ask_end_to_end(self):
        srv = FakeServer(lambda m: "forty-two")
        out = io.StringIO()
        os.environ["GARLIC_QUEUE_BASE_URL"] = srv.url
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp)
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = cli.main(["--config", str(self._empty_config()), "ask", "what is six times seven?"])
        finally:
            os.environ.pop("GARLIC_QUEUE_BASE_URL")
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
            srv.close()
        self.assertEqual(rc, 0)
        self.assertIn("forty-two", out.getvalue())
        self.assertEqual(len(Tally(self.tmp).rows()), 1)

    def test_unknown_job_is_a_clear_message(self):
        err = io.StringIO()
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp)
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = cli.main(["--config", str(self._empty_config()), "show", "no-such-job"])
                rc2 = cli.main(["--config", str(self._empty_config()), "verdict", "99", "right"])
        finally:
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
        self.assertEqual((rc, rc2), (2, 2))
        self.assertIn("not found", err.getvalue())

    def test_default_data_folder_when_installed_is_per_user(self):
        from unittest import mock
        saved = os.environ.pop("GARLIC_QUEUE_HOME")
        try:
            with mock.patch.object(config, "app_home", return_value=None):    # a pip-installed copy
                self.assertTrue(str(config.Settings().data_path).endswith("garlic-queue"))
        finally:
            os.environ["GARLIC_QUEUE_HOME"] = saved

    def _empty_config(self):
        p = self.tmp / "empty.toml"
        p.write_text("")
        return p


class PortableTests(TempDirCase):
    def test_everything_stays_in_the_folder(self):
        root = Path(__file__).resolve().parent.parent
        saved = os.environ.pop("GARLIC_QUEUE_HOME")
        try:
            self.assertEqual(config.app_home(), root)           # run from the unzipped folder: portable
            self.assertEqual(config.user_config_path(), root / "settings.toml")
            self.assertEqual(config.default_data_path(), root / "data")
        finally:
            os.environ["GARLIC_QUEUE_HOME"] = saved
        # Relative paths in a settings file count from that file's folder, so a moved folder keeps working.
        folder = self.tmp / "moved here"
        folder.mkdir()
        (folder / "settings.toml").write_text('data_dir = "data"\nwiki_zim = "wiki/w.zim"\n')
        s = config.load(str(folder / "settings.toml"), environ={})
        self.assertEqual(s.data_path, folder.resolve() / "data")
        self.assertEqual(Path(s.wiki_path), folder.resolve() / "wiki" / "w.zim")
        absolute = (self.tmp / "abs").resolve()
        (folder / "settings.toml").write_text(f'data_dir = {config.toml_string(str(absolute))}\n')
        self.assertEqual(config.load(str(folder / "settings.toml"), environ={}).data_path, absolute)


class McpTests(TempDirCase):
    """garlic-queue as an MCP server: the messages an agent such as Cline sends, and what comes back."""

    def talk(self, server, *messages):
        import io as _io
        server.stdin = _io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
        server.stdout = _io.BytesIO()
        server.serve()
        return [json.loads(line) for line in server.stdout.getvalue().splitlines()]

    def test_handshake_tools_and_jobs(self):
        from garlic_queue.mcp_server import McpServer
        srv = FakeServer(lambda m: "```c\nint f(void) { return 1; }\n```" if "Rewrite" in m[-1]["content"]
                         else "an answer")
        try:
            s = settings_for(srv.url, self.tmp)
            server = McpServer(s, run_queue=False, log=lambda m: None)
            replies = self.talk(
                server,
                {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "ask_model", "arguments": {"question": "hi", "think": "none"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "add_question", "arguments": {"question": "q", "name": "first"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "get_result", "arguments": {"job_id": "../../etc/passwd"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                 "params": {"name": "add_review", "arguments": {"goal": "g"}}},
                {"jsonrpc": "2.0", "id": 7, "method": "no/such"},
                {"jsonrpc": "2.0", "id": 8, "method": "ping"})
            by_id = {r["id"]: r for r in replies}
            self.assertEqual(len(replies), 8)                       # the notification got no reply
            self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-06-18")
            self.assertIn("ask_model", [t["name"] for t in by_id[2]["result"]["tools"]])
            self.assertTrue(by_id[3]["result"]["content"][0]["text"].startswith("an answer"))
            self.assertEqual(srv.requests[-1]["reasoning_effort"], "none")
            self.assertIn("added job", by_id[4]["result"]["content"][0]["text"])
            self.assertTrue(by_id[5]["result"]["isError"])
            self.assertTrue(by_id[6]["result"]["isError"])
            self.assertEqual(by_id[7]["error"]["code"], -32601)
            self.assertEqual(by_id[8]["result"], {})
            job_id = by_id[4]["result"]["content"][0]["text"].split()[2]
            Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None).run(once=True)
            replies = self.talk(server, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                         "params": {"name": "get_result", "arguments": {"job_id": job_id}}},
                                {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                                 "params": {"name": "list_jobs", "arguments": {"all": True}}})
            by_id = {r["id"]: r for r in replies}                   # tool calls may answer in any order
            self.assertEqual(by_id[9]["result"]["content"][0]["text"], "an answer")
            self.assertIn("first", by_id[10]["result"]["content"][0]["text"])
        finally:
            srv.close()

    def test_every_message_gets_its_answer_back(self):
        """Owner 2026-12-08: "do a pass on if the messages will be sent back". A slow answer comes back as a job
        whose answer is kept; strange requests still get a reply with their own id; a batch gets one array."""
        import io as _io
        from garlic_queue.mcp_server import McpServer
        release = threading.Event()

        def slow(messages):
            release.wait(10)
            return "the slow answer"
        srv = FakeServer(slow)
        try:
            s = settings_for(srv.url, self.tmp)
            server = McpServer(s, run_queue=False, log=lambda m: None)
            server.ask_wait_seconds = 0.5
            replies = self.talk(server, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                         "params": {"name": "ask_model", "arguments": {"question": "slow one"}}},
                                {"jsonrpc": "2.0", "id": 2, "method": "ping"})
            by_id = {r["id"]: r for r in replies}
            self.assertEqual(by_id[2]["result"], {})                # a ping is answered while the model works
            text = by_id[1]["result"]["content"][0]["text"]
            self.assertIn("still answering", text)
            job_id = re.search(r"\d{8}-\d{6}-[0-9a-f]{6}", text).group(0)
            store = JobStore(s.data_path)
            self.assertEqual(store.load(job_id)["status"], "answering")
            self.assertEqual(store.open_jobs(), [])                 # the runner leaves it to its own request
            release.set()
            for _ in range(100):
                if store.load(job_id)["status"] == "done":
                    break
                time.sleep(0.05)
            replies = self.talk(server, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                         "params": {"name": "get_result", "arguments": {"job_id": job_id}}})
            self.assertEqual(replies[0]["result"]["content"][0]["text"], "the slow answer")
            # A held job whose holder died goes back in the queue once its hold runs out.
            stuck = store.add_answering({"prompt": "q"}, hold_seconds=-1)
            self.assertEqual([j["id"] for j in store.open_jobs()], [stuck["id"]])
            # Odd requests: params that aren't an object, a batch, an empty batch, a parse error.
            server.stdin, server.stdout = _io.BytesIO(
                b'{"jsonrpc":"2.0","id":7,"method":"tools/list","params":[1]}\n'
                b'[{"jsonrpc":"2.0","id":8,"method":"ping"},{"jsonrpc":"2.0","method":"notifications/x"}]\n'
                b'[]\n{nope\n'), _io.BytesIO()
            server.serve()
            lines = [json.loads(x) for x in server.stdout.getvalue().splitlines()]
            self.assertEqual(lines[0]["id"], 7)
            self.assertEqual(lines[0]["error"]["code"], -32602)
            self.assertEqual(lines[1], [{"jsonrpc": "2.0", "id": 8, "result": {}}])
            self.assertEqual(lines[2]["error"]["code"], -32600)
            self.assertEqual(lines[3]["error"]["code"], -32700)
        finally:
            release.set()
            srv.close()

    def test_add_wait_prints_the_result(self):
        srv = FakeServer(lambda m: "waited answer")
        try:
            s = settings_for(srv.url, self.tmp)
            store = JobStore(s.data_path)
            job = store.add("qa", {"prompt": "q"})
            runs = []

            def run_queue(_seconds):             # the "other terminal": a runner works through the queue
                runs.append(1)
                Runner(s, Client(s), log=lambda m: None, sleep=lambda x: None).run(once=True)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.wait_for_job(store, job["id"], s, sleep=run_queue)
            self.assertEqual(code, 0)
            self.assertIn("waited answer", out.getvalue())
            self.assertIn("nothing is working on the queue", err.getvalue())
        finally:
            srv.close()

    def test_stdout_carries_only_messages(self):
        import subprocess
        root = Path(__file__).resolve().parent.parent
        cfg = self.tmp / "c.toml"
        cfg.write_text(f'base_url = "http://127.0.0.1:9"\ndata_dir = "{(self.tmp / "d").as_posix()}"\n')
        msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2024-11-05"}}) + "\n"
        out = subprocess.run([sys.executable, "-m", "garlic_queue", "--config", str(cfg), "mcp", "--no-runner"],
                             input=msg, capture_output=True, text=True, cwd=root, timeout=60)
        lines = out.stdout.splitlines()
        self.assertEqual(len(lines), 1, out.stdout + out.stderr)
        self.assertEqual(json.loads(lines[0])["result"]["serverInfo"]["name"], "garlic-queue")


FAKE_ORACLE_CLIENT = r"""
import json, os, sys
args = sys.argv[1:]
op = args[args.index("--op") + 1]
operands = json.loads(args[args.index("--operands") + 1])
if os.environ.get("PS3_API_KEY") != "console-key-0123456789abcdef":
    print("ps3: HTTP 401 on /exec")
    sys.exit(1)
if operands.get("fa") == "0x7ff0000000000000":          # fa=inf: pretend the console went away
    print("ps3: cannot reach " + args[args.index("--ps3") + 1] + " (timed out)")
    sys.exit(1)
print(json.dumps({"target": "ps3", "op": op, "imm": [], "vd": "3f800000" * 4, "vd_f32": ["1", "1", "1", "1"],
                  "fd": operands.get("fa", "0x0"), "fd_value": "1.5", "rd": "0xffffffffffffffff",
                  "cr": "0x00000000", "xer": "0x0000000000000000", "fpscr": "0x00004000", "vscr": "0x00010000"},
                 indent=2))
"""


class ConsoleAskTests(TempDirCase):
    """The model running instructions on the user's consoles while it answers (console_ask.py, askloop.py)."""
    KEY = "console-key-0123456789abcdef"

    def oracle(self):
        """A fake oracle folder: the real instruction table, a client that answers like a console, a saved address
        and key. Returns its settings."""
        from garlic_queue import consoles
        table = config.Settings().oracle_path
        if not table or not (table / "oracle" / "ops_table.py").is_file():
            self.skipTest("the bundled console-oracle folder isn't here")
        folder = self.tmp / "oracle"
        (folder / "tools").mkdir(parents=True)
        (folder / "oracle").mkdir()
        shutil.copy(table / "oracle" / "ops_table.py", folder / "oracle" / "ops_table.py")
        (folder / "tools" / "oracle_client.py").write_text(FAKE_ORACLE_CLIENT)
        (folder / "builder_config.json").write_text(json.dumps(
            {"ps3_ip": "127.0.0.1", "port": "9", "api_key": self.KEY, "x360_ip": "", "x360_key": ""}))
        consoles._TABLE_MODULES.clear()
        return config.Settings(oracle_dir=str(folder), data_dir=str(self.tmp / "data"))

    def test_values(self):
        from garlic_queue import console_ask as ca
        self.assertEqual(ca.float_bits("1.5"), 0x3FF8000000000000)
        self.assertEqual(ca.float_bits("-0"), 0x8000000000000000)
        self.assertEqual(ca.float_bits("0x7ff0000000000001"), 0x7FF0000000000001)
        self.assertEqual(ca.float_bits("0x7f800001"), 0x7FF0000020000000)       # a signaling NaN stays signaling
        self.assertEqual(ca.float_bits("0x00000001"), 0x36A0000000000000)       # single denormal, widened exactly
        self.assertEqual(ca.vector_bits("1, 2, 3, 4"), 0x3F800000400000004040000040800000)
        self.assertEqual(ca.vector_bits("0x7f800001"), 0x7F800001 * 0x00000001000000010000000100000001)
        self.assertEqual(ca.vector_bits("00112233445566778899aabbccddeeff"), 0x00112233445566778899AABBCCDDEEFF)
        self.assertEqual(ca.int_bits("-1"), (1 << 64) - 1)
        for bad in ("1,2,3", "1e300,0,0,0", "0x123456789", "pear"):
            with self.assertRaises(ca.RequestError):
                ca.vector_bits(bad)
        r = ca.parse_request("`vrlimi128 vd = 0 vb=1,2,3,4 imm=8, 0 on=Xbox 360`".replace("Xbox 360", "xbox360"))
        self.assertEqual((r["op"], r["imm"], r["on"]), ("vrlimi128", [8, 0], "x360"))
        for bad in ("", "fadd fq=1", "fadd fa", "fadd fa=1 fa=2", "fadd on=wii", "fadd imm=1,2,3"):
            with self.assertRaises(ca.RequestError, msg=bad):
                ca.parse_request(bad)
        # "xbox" is the Original Xbox (x86, x87 math), never quietly the Xbox 360.
        for word in ("xbox", "OriginalXbox", "og-xbox", "x87"):
            with self.assertRaises(ca.RequestError) as caught:
                ca.parse_request(f"fadd fa=1 fb=2 on={word}")
            self.assertIn("Original Xbox is x86", str(caught.exception))
        self.assertIn("Not for Original Xbox", ca.PROMPT_LINE)
        self.assertEqual(ca.ConsoleHelper.find("Let me check.\n**ORACLE_EXEC:** fadd fa=1"), "fadd fa=1")
        self.assertIsNone(ca.ConsoleHelper.find("I could use ORACLE_EXEC: here, but no."))
        self.assertEqual(ca.tidy_error("cannot reach http://192.168.1.60:8080/exec (timed out)"),
                         "cannot reach the console (timed out)")

    def test_cli_ask_runs_instructions_on_the_console(self):
        s = self.oracle()
        replies = iter(["Let me check.\nORACLE_EXEC: fmadds fa=1.5 fc=2 fb=0.25",
                        "ORACLE_EXEC: fmads fa=1",                     # a typo: told what's close, nothing runs
                        "ORACLE_EXEC: fadds fa=inf fb=1",              # the console doesn't answer
                        "The PS3 gives 1.5."])
        srv = FakeServer(lambda m: next(replies))
        cfg = self.tmp / "c.toml"
        cfg.write_text(f"[oracle]\noracle_dir = {json.dumps(s.oracle_dir)}\n")
        out, err = io.StringIO(), io.StringIO()
        os.environ["GARLIC_QUEUE_BASE_URL"] = srv.url
        os.environ["GARLIC_QUEUE_DATA_DIR"] = str(self.tmp / "data")
        try:
            with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, {"PS3_API_KEY": ""}):
                rc = cli.main(["--config", str(cfg), "ask", "--consoles", "what does fmadds give?"])
        finally:
            os.environ.pop("GARLIC_QUEUE_BASE_URL")
            os.environ.pop("GARLIC_QUEUE_DATA_DIR")
            srv.close()
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("The PS3 gives 1.5.", out.getvalue())
        self.assertIn("(running on the console: fmadds fa=1.5 fc=2 fb=0.25)", err.getvalue())
        system = srv.requests[0]["messages"][0]["content"]
        self.assertIn("ORACLE_EXEC", system)
        self.assertIn("PlayStation 3", system)
        first, second, third = (r["messages"][-1]["content"] for r in srv.requests[1:4])
        self.assertIn("fD = 0x3ff8000000000000", first)                   # fa=1.5 reached the console as bits
        self.assertIn("fD = fA*fC + fB", first)                            # the table's formula, so order is clear
        self.assertIn("close names: fmadds", second)
        self.assertIn("couldn't run it", third)
        everything = json.dumps(srv.requests) + out.getvalue() + err.getvalue()
        self.assertNotIn(self.KEY, everything)                             # the key never reaches the model
        self.assertNotIn("127.0.0.1:9", everything)                        # nor the console's address
        self.assertIn("[console x3]", Tally(self.tmp / "data").rows()[-1]["topic"])

    def test_cli_ask_consoles_needs_a_console(self):
        cfg = self.tmp / "c.toml"
        cfg.write_text(f"[oracle]\noracle_dir = {json.dumps(str(self.tmp / 'nowhere'))}\n")
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = cli.main(["--config", str(cfg), "ask", "--consoles", "q"])
        self.assertEqual(rc, 2)
        self.assertIn("Consoles tab", err.getvalue())

    def test_loop_limits_and_two_helpers(self):
        from garlic_queue import console_ask as ca
        from garlic_queue.askloop import ALL_USED, ask_with_helpers
        from garlic_queue.wiki import WikiHelper
        s = self.oracle()
        ran = []

        def runner(settings, command, args, on=None, **kw):
            ran.append((command, on, args))
            return 0, json.dumps({"fd": "0x3ff0000000000000", "fd_value": "1"})
        console = ca.ConsoleHelper(s, rounds=1, runner=runner)

        class FakeWiki:
            def excerpt_for_model(self, title):
                return f"WIKI_RESULT for {title!r}: text."
        calls = []

        def greedy(messages, max_tokens):                 # never stops asking
            calls.append(list(messages))                  # a copy: the loop keeps adding to the same list
            return ("ORACLE_EXEC: fadd fa=1 fb=0" if len(calls) <= 2 else "WIKI_LOOKUP: Moon"), 0.0
        answer, _, uses = ask_with_helpers(greedy, "q", [console, WikiHelper(FakeWiki(), 1)])
        self.assertEqual(uses, {"ORACLE_EXEC": 1, "WIKI_LOOKUP": 1})
        self.assertEqual(len(ran), 1)
        self.assertEqual((ran[0][0], ran[0][1]), ("exec", "ps3"))
        self.assertIn("WIKI_LOOKUP", calls[0][0]["content"])
        self.assertIn("ORACLE_EXEC", calls[0][0]["content"])
        self.assertIn("or use another helper", calls[2][-1]["content"])    # the console runs are used up
        self.assertEqual(calls[-1][-1]["content"], ALL_USED)
        self.assertEqual(len(calls), 5)
        # Not set up: nothing is offered, and the question goes as it is.
        none = ca.ConsoleHelper(config.Settings(oracle_dir=str(self.tmp / "nowhere")), runner=runner)
        seen = []
        ask_with_helpers(lambda m, t: (seen.append(m), ("a", 0.0))[1], "q", [none])
        self.assertEqual(seen[0], [{"role": "user", "content": "q"}])

    def test_queued_question_uses_the_console(self):
        s = self.oracle()
        replies = iter(["ORACLE_EXEC: fadd fa=1.5 fb=0", "It is 1.5."])
        srv = FakeServer(lambda m: next(replies))
        try:
            settings = replace(s, base_url=srv.url, pause_seconds=0, timeout_seconds=10)
            store = JobStore(settings.data_path)
            job = store.add("qa", {"prompt": "what is 1.5 + 0?", "consoles": True})
            with self.assertRaises(ValueError):
                store.add("qa", {"prompt": "p", "consoles": "yes"})
            with mock.patch.dict(os.environ, {"PS3_API_KEY": ""}):
                Runner(settings, Client(settings), log=lambda m: None, sleep=lambda x: None).run(once=True)
        finally:
            srv.close()
        done = store.load(job["id"])
        self.assertEqual(done["state"]["answer"], "It is 1.5.")
        self.assertEqual(done["state"]["console_runs"], 1)
        self.assertIn("fD = 0x3ff8000000000000", srv.requests[1]["messages"][-1]["content"])


    def test_helpers_never_outgrow_the_budget(self):
        """Whatever the helpers return and however long the model's requests are, no request is ever bigger than
        the budget: results are cut, refusals stop when there's no room, and the loop can always end."""
        from garlic_queue.askloop import ask_with_helpers

        class Greedy:                                     # a helper with the longest requests and huge results
            def __init__(self, word, rounds):
                self.word, self.rounds = word, rounds
                self.none_left = "No uses are left. Answer the question now."

            def prompt(self):
                return "p" * 900

            def describe(self):
                return "d" * 400

            def find(self, answer):
                return answer[len(self.word) + 2:] if answer.startswith(self.word + ":") else None

            def line(self, request):
                return f"{self.word}: {request}"

            def label(self, request):
                return request

            def run(self, request):
                return "r" * 30_000
        for budget in range(1500, 14_000, 250):
            for question in ("q?", "Q" * 3000):
                sizes, n = [], [0]

                def chat(messages, max_tokens):
                    sizes.append(sum(len(m["content"]) for m in messages) + 64 * len(messages))
                    n[0] += 1
                    word = "WIKI_LOOKUP" if n[0] % 3 else "ORACLE_EXEC"
                    return f"{word}: " + "t" * 600, 0.0          # longer than any request line that's kept
                ask_with_helpers(chat, question, [Greedy("WIKI_LOOKUP", 3), Greedy("ORACLE_EXEC", 2)],
                                 budget_chars=budget)
                plain = len(question) + 64                        # asked without helpers: only the question
                self.assertTrue(all(size <= max(budget, plain) for size in sizes), (budget, len(question), sizes))
                self.assertLessEqual(len(sizes), 3 + 2 + 2 + 1)

    def test_wiki_and_consoles_fit_a_small_model(self):
        """A queued question with both helpers on a 4096-token model: big wiki articles and console runs are cut
        to fit, nothing is ever too large for the server, and the answer still comes back."""
        from garlic_queue.client import estimate_tokens
        s = self.oracle()
        zim = self.tmp / "encyclopedia.zim"
        zim.write_bytes(b"not read: the wiki is faked below")

        class BigWiki:
            def __init__(self, path, max_chars):
                self.max_chars = max_chars

            def excerpt_for_model(self, title, focus="", limit=None, fallback_focus=""):
                return f"WIKI_RESULT for {title!r}:\n\n" + "Long article text. " * 2000

        script = iter(["WIKI_LOOKUP: Floating-point arithmetic", "ORACLE_EXEC: fadd fa=1.5 fb=0",
                       "WIKI_LOOKUP: IEEE 754", "ORACLE_EXEC: fmuls fa=3 fc=0.5", "WIKI_LOOKUP: Rounding",
                       "ORACLE_EXEC: fdivs fa=1 fb=3", "It is 1.5."])
        # The model keeps asking until it is told to answer now.
        srv = FakeServer(lambda m: "It is 1.5." if "Answer the question now" in m[-1]["content"]
                         else next(script, "It is 1.5."), n_ctx=4096)
        try:
            settings = replace(s, base_url=srv.url, pause_seconds=0, timeout_seconds=10, wiki_zim=str(zim),
                               wiki_max_chars=100_000)
            store = JobStore(settings.data_path)
            job = store.add("qa", {"prompt": "What is 1.5 + 0 in single precision? " + "Context. " * 300,
                                   "wiki": True, "consoles": True})
            with mock.patch.dict(os.environ, {"PS3_API_KEY": ""}), \
                    mock.patch("garlic_queue.tasks.qa.ZimWiki", BigWiki):
                Runner(settings, Client(settings), log=lambda m: None, sleep=lambda x: None).run(once=True)
            budget = Client(settings).prompt_budget()
        finally:
            srv.close()
        done = store.load(job["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["state"]["answer"], "It is 1.5.")
        self.assertGreaterEqual(done["state"]["wiki_lookups"], 1)
        from garlic_queue.tasks.qa import QATask
        self.assertIn("Wiki lookups while answering", QATask().report(done["state"]))
        print(f"\n  4096-token model: {len(srv.requests)} requests, largest "
              f"{max(len(''.join(m['content'] for m in r['messages'])) for r in srv.requests)} characters, "
              f"budget {budget} tokens, lookups {done['state']['wiki_lookups']}, "
              f"console runs {done['state'].get('console_runs')}", file=sys.stderr)
        for request in srv.requests:
            messages = request["messages"]
            tokens = estimate_tokens("".join(m["content"] for m in messages), settings.chars_per_token) + \
                8 * len(messages)
            self.assertLessEqual(tokens, budget)
        self.assertTrue(any("[cut to fit" in m["content"] for r in srv.requests for m in r["messages"]))


class LocalToolsTests(TempDirCase):
    """x87_eval, mem32_to_64 and vmx128_eval (localtools.py) and their MCP tools."""

    def test_extended_conversion(self):
        from garlic_queue.localtools import f64_to_x80, x87_input
        self.assertEqual(f64_to_x80(0x3FF0000000000000), (0x3FFF, 0x8000000000000000))
        self.assertEqual(f64_to_x80(0x3FEFFFFFFFFFFFFF), (0x3FFE, 0xFFFFFFFFFFFFF800))
        self.assertEqual(f64_to_x80(0x8000000000000000), (0x8000, 0))
        self.assertEqual(f64_to_x80(0x0000000000000001), (16383 - 1074, 1 << 63))     # smallest denormal
        self.assertEqual(f64_to_x80(0x7FF0000000000001), (0x7FFF, (1 << 63) | (1 << 11)))  # signaling NaN kept
        self.assertEqual(x87_input("0x3fff8000000000000000"), (0x3FFF, 1 << 63))       # 80-bit as it is
        self.assertEqual(x87_input("0x3f800000"), (0x3FFF, 1 << 63))                   # a single's bits
        from garlic_queue.localtools import x87_operand
        self.assertEqual(x87_operand("0x3f800000"), (32, "3f800000"))                   # flds, like a game
        self.assertEqual(x87_operand("0x3ff0000000000000"), (64, "3ff0000000000000"))   # fldl
        self.assertEqual(x87_operand("0x3fff8000000000000000"), (80, "3fff8000000000000000"))
        self.assertEqual(x87_operand("1.5"), (64, "3ff8000000000000"))                  # a decimal is a double

    def test_addresses_and_structs(self):
        from garlic_queue.localtools import compare_structs, translate_address
        self.assertEqual(translate_address("0xFFFFFFF0", 0x20, "0x100000000", "0x1FFFFFFF"),
                         {"wrapped_guest32": "0x00000010", "masked_guest32": "0x00000010",
                          "host64": "0x0000000100000010"})
        self.assertEqual(translate_address(0x80001234, -0x1234, 0, 0x1FFFFFFF)["masked_guest32"], "0x00000000")
        table = compare_structs([["id", "u32"], ["next", "ptr"], ["x", "f32"]])
        self.assertIn("size: 12 (align 4) on 32-bit, 24 (align 8) on 64-bit; 2 fields moved", table)
        self.assertRegex(table, r"next\s+ptr\s+4\s+8\s+\+4 size 4->8")
        packed = compare_structs("a:u8, p:ptr, d:f64, name:u8[16]", pack=4)
        self.assertIn("size: 32 (align 4) on 32-bit, 36 (align 4) on 64-bit", packed)
        for bad in ([["x", "long"]], "x", [], [["x", "u8"]] * 201):
            with self.assertRaises(ValueError):
                compare_structs(bad)
        with self.assertRaises(ValueError):
            compare_structs([["x", "u8"]], pack=3)

    def test_vmx128_model(self):
        from garlic_queue.localtools import vmx128_eval
        self.assertEqual(vmx128_eval("vmsum3fp", "1,2,3,4", "5,6,7,8")["f32"], ["38"] * 4)
        self.assertEqual(vmx128_eval("vmsum4fp128", "1,2,3,4", "5,6,7,8")["f32"], ["70"] * 4)
        self.assertEqual(vmx128_eval("vmsum4fp", "1e30,1e30,0,0", "1e30,1e30,0,0")["hex"], ["0x7f800000"] * 4)
        self.assertEqual(vmx128_eval("vmsum3fp", "inf,0,0,0", "0,0,0,0")["hex"], ["0x7fc00000"] * 4)
        self.assertEqual(vmx128_eval("vmsum3fp", "1e-40,0,0,0", "1e30,0,0,0")["f32"], ["0"] * 4)  # denormal in: 0
        words = "0x10,0x11,0x12,0x13"
        self.assertEqual(vmx128_eval("vpermwi128", words, imm=0x1B)["hex"],
                         ["0x00000010", "0x00000011", "0x00000012", "0x00000013"])        # x = bits 7-6
        self.assertEqual(vmx128_eval("vpermwi128", words, imm=0xE4)["hex"],
                         ["0x00000013", "0x00000012", "0x00000011", "0x00000010"])        # reversed
        self.assertEqual(vmx128_eval("vrlimi128", "0,0,0,0", words, imm=[9, 1])["hex"],
                         ["0x00000011", "0x00000000", "0x00000000", "0x00000010"])        # x = 8, rotate left 1
        self.assertEqual(vmx128_eval("vrlimi128", "0,0,0,0", words, imm=9 * 16 + 1)["hex"][3], "0x00000010")
        self.assertEqual(vmx128_eval("vpkd3d_d3dcolor", "0x404000FF,0x40400080,0x40400040,0x40400000")["packed"],
                         "0x00ff8040")                                                    # lanes R, G, B, A
        self.assertEqual(vmx128_eval("vpkd3d_d3dcolor", "0x40400155,0x403FFFFF,0x4040007F,0x7fc00000")["packed"],
                         "0x00ff007f")                                                    # clamped; NaN is 0
        self.assertEqual(vmx128_eval("vupkd3d_d3dcolor", "0x00FF8040")["hex"],
                         ["0x3f8000ff", "0x3f800080", "0x3f800040", "0x3f800000"])        # 1.0-biased
        self.assertIn("not hardware", vmx128_eval("vmsum3fp", "1", "1")["model"])
        for args in (("vaddfp", "1"), ("vpermwi128", "1", "", 256), ("vrlimi128", "1", "1", [16, 0]),
                     ("vmsum3fp", "1"), ("vmsum3fp", "1,2", "1")):
            with self.assertRaises(ValueError, msg=args):
                vmx128_eval(*args)

    def test_x87_on_this_pc(self):
        from garlic_queue import localtools
        if not localtools.x87_supported() or not localtools._compiler():
            self.skipTest("needs an x86 PC with gcc or clang")
        s = config.Settings(data_dir=str(self.tmp))
        xbox = localtools.x87_eval(s, "div", "0x3ff0000000000000", "0x3fefffffffffffff", "0x027F")
        linux = localtools.x87_eval(s, "div", "0x3ff0000000000000", "0x3fefffffffffffff", "0x037F")
        self.assertEqual((xbox["hex"], linux["hex"]), ("0x3ff0000000000001", "0x3ff0000000000000"))
        self.assertEqual(localtools.x87_eval(s, "sub", "1", "3")["result"], "-2.0")      # operand order
        self.assertEqual(localtools.x87_eval(s, "fistp", "2.5")["result"], "2")          # ties to even
        self.assertEqual(localtools.x87_eval(s, "fistp", "3e10")["hex"], "0x80000000")   # integer indefinite
        self.assertIn("invalid", localtools.x87_eval(s, "fistp", "3e10")["flags"])
        self.assertEqual(localtools.x87_eval(s, "fstps", "0.1")["hex"], "0x3dcccccd")
        self.assertIn("exception mask", localtools.x87_eval(s, "add", "1", "1", "0x0200")["cw_note"])
        # Inputs are loaded at their own width, as a game loads them: a denormal float or double signals on the load.
        self.assertEqual(localtools.x87_eval(s, "add", "0x00000001", "0")["flags"], "denormal")
        self.assertEqual(localtools.x87_eval(s, "mul", "0x0000000000000001", "1")["flags"], "denormal")
        self.assertIn("invalid", localtools.x87_eval(s, "add", "0x7f800001", "1")["flags"])          # sNaN float
        self.assertEqual(localtools.x87_eval(s, "div", "1", "3", "0x007F")["hex"], "0x3fd5555560000000")  # 24-bit
        self.assertEqual(localtools.x87_eval(s, "fistp", "-2.7", "0", "0x0E7F")["result"], "-2")   # chop: (int)
        self.assertIn("Pentium III", localtools.x87_eval(s, "sin", "1")["note"])          # whose answer it is
        with self.assertRaises(ValueError):
            localtools.x87_eval(s, "add", "1", "1", "0x017F")                            # reserved precision
        self.assertEqual(len(list((self.tmp / "native").iterdir())), 1)                  # built once, no leftovers
        with self.assertRaises(ValueError):
            localtools.x87_eval(s, "fmadd", "1")
        with self.assertRaises(ValueError):
            localtools.x87_eval(s, "add", "1", "2", "0x10000")

    def test_mcp_tools(self):
        from garlic_queue.mcp_server import McpServer
        server = McpServer(config.Settings(data_dir=str(self.tmp)), run_queue=False, log=lambda m: None)
        names = {t["name"] for t in server.tools()}
        self.assertTrue({"mem32_to_64", "vmx128_eval"} <= names)
        reply = server.call_tool("mem32_to_64", {"mode": "addr", "guest_addr": "0x80000010", "mask": "0x1FFFFFFF"})
        self.assertEqual(json.loads(reply["content"][0]["text"])["masked_guest32"], "0x00000010")
        reply = server.call_tool("vmx128_eval", {"op": "vupkd3d_d3dcolor", "a": "0xff000000"})
        self.assertEqual(json.loads(reply["content"][0]["text"])["hex"][3], "0x3f8000ff")
        self.assertTrue(server.call_tool("mem32_to_64", {"mode": "nope"})["isError"])
        self.assertTrue(server.call_tool("vmx128_eval", {"op": "vmsum3fp", "a": "pear", "b": "1"})["isError"])

    def test_modules_reach_agents_and_queue(self):
        """The built-in modules' tools are listed for agents whatever the profile, run, and the question tools offer
        the modules option; a queued question takes "modules": true."""
        from garlic_queue.mcp_server import McpServer
        from garlic_queue.tasks import qa
        s = config.validate(config.Settings(data_dir=str(self.tmp), tool_profile="none"))
        server = McpServer(s, run_queue=False, log=lambda m: None)
        listed = {t["name"]: t for t in server.tools()}
        self.assertTrue({"calc", "logic"} <= set(listed))
        self.assertIn("modules", listed["ask_model"]["inputSchema"]["properties"])
        reply = server.call_tool("calc", {"expression": "0.1 + 0.2"})
        self.assertFalse(reply["isError"], reply)
        self.assertIn("3/10", reply["content"][0]["text"])
        self.assertTrue(server.call_tool("calc", {"expression": "2**10**10"})["isError"])
        self.assertTrue(qa.QATask().start({"prompt": "What is 6 * 7?", "modules": True})["modules"])
        with self.assertRaises(ValueError):
            qa.QATask().start({"prompt": "?", "modules": "yes"})

    def test_console_use_counts(self):
        """What each kind of oracle call adds to a console's counts (the client's own op choice and defaults)."""
        from types import SimpleNamespace
        from garlic_queue import console_use as cu
        ops = [SimpleNamespace(name=n, imm=i) for n, i in (("fres", ()), ("fadds", ()), ("vrlimi128", (1, 2)),
                                                             ("vrlimi128", (3, 0)))]
        table = SimpleNamespace(table=lambda which: ops if which == "x360" else ops[:2])
        both = ["--ps3", "http://a", "--x360", "http://b"]
        self.assertEqual(cu.work_of("exec", ["--ps3", "u", "--op", "fres"], table), {"ps3": (1, 0)})
        self.assertEqual(cu.work_of("record", ["--x360", "u", "--op", "v*", "--cases", "50"], table),
                         {"x360": (100, 0)})
        self.assertEqual(cu.work_of("record", ["--x360", "u", "--op", "v*", "--imm", "1,2"], table),
                         {"x360": (200, 0)})                                  # default 200 cases, one op
        self.assertEqual(cu.work_of("compare", both + ["--op", "f*", "--cases", "10"], table),
                         {"ps3": (20, 0), "x360": (20, 0)})                   # the PS3's table when mixed
        self.assertEqual(cu.work_of("compare-all", both, table), {"ps3": (400, 0), "x360": (400, 0)})
        self.assertEqual(cu.work_of("sweep", ["--x360", "u", "--op", "fres", "--count", "0x100"], table),
                         {"x360": (0, 256)})
        self.assertEqual(cu.work_of("selftest", both, table), {"ps3": (0, 0), "x360": (0, 0)})
        self.assertEqual(cu.work_of("record", ["--ps3", "u", "--op", "f*"], None), {"ps3": (200, 0)})  # no table
        cu.record(self.tmp, "sweep", ["--ps3", "u", "--count", "1000", "--op", "fres"], ok=True, table=table,
                  today="2026-12-08")
        cu.record(self.tmp, "exec", ["--ps3", "u"], ok=False, today="2026-12-09")
        cu.record(self.tmp, "rust", ["--in", "a"], ok=True)                   # no console: not counted
        self.assertEqual(cu.load(self.tmp)["ps3"], {"calls": 2, "failed_calls": 1, "instructions": 0,
                                                    "sweep_cases": 1000, "first_used": "2026-12-08",
                                                    "last_used": "2026-12-09"})
        self.assertEqual(cu.short(self.tmp, "ps3"), "2 calls")
        self.assertEqual(cu.short(self.tmp, "x360"), "")
        self.assertIn("not used through garlic-queue yet", cu.summary(self.tmp, "x360"))
        (self.tmp / cu.FILE).write_text("{not json", encoding="utf-8")
        self.assertEqual(cu.load(self.tmp)["ps3"]["calls"], 0)                # damaged file: starts again
        cu.record(self.tmp, "exec", ["--ps3", "u"], ok=True)
        self.assertEqual(cu.load(self.tmp)["ps3"]["instructions"], 1)

    def test_tool_profiles(self):
        """tool_profile lists only the helper tools for the consoles it names; the question tools always stay."""
        from garlic_queue.mcp_server import McpServer

        def names(profile):
            s = config.validate(config.Settings(data_dir=str(self.tmp), tool_profile=profile))
            server = McpServer(s, run_queue=False, log=lambda m: None)
            listed = server.tools()
            self.assertFalse(any("targets" in t for t in listed))          # our own key never reaches the agent
            return server, {t["name"] for t in listed}

        server, everything = names("all")
        self.assertTrue({"ask_model", "mem32_to_64", "vmx128_eval"} <= everything)
        _, x360 = names("x360")
        self.assertIn("vmx128_eval", x360)
        self.assertNotIn("x87_eval", x360)
        _, xbox = names(" Xbox ")
        self.assertTrue({"ask_model", "mem32_to_64"} <= xbox)
        self.assertNotIn("vmx128_eval", xbox)
        server, nothing = names("none")
        self.assertIn("ask_model", nothing)
        self.assertNotIn("mem32_to_64", nothing)
        self.assertTrue(server.call_tool("mem32_to_64", {"mode": "addr", "guest_addr": "1"})["isError"])  # unlisted
        self.assertEqual(config.profile_targets("x360, ps3"), {"x360", "ps3"})
        with self.assertRaises(ValueError) as caught:
            config.validate(config.Settings(tool_profile="xbox,wii"))
        self.assertIn("wii", str(caught.exception))

    def test_original_xbox_profile_gets_original_xbox_answers(self):
        """With tool_profile = xbox, nothing PowerPC-specific answers an Original Xbox question: no PS3/360 consoles,
        and the shared helpers default to little-endian x86."""
        from garlic_queue.mcp_server import McpServer

        def server(profile):
            s = config.validate(config.Settings(data_dir=str(self.tmp), tool_profile=profile))
            return McpServer(s, run_queue=False, log=lambda m: None)

        xbox, everything = server("xbox"), server("all")
        reply = xbox.call_tool("ask_model", {"question": "1/3 on the x87?", "consoles": True})
        self.assertTrue(reply["isError"])
        self.assertIn("x87_eval", reply["content"][0]["text"])
        self.assertTrue(xbox.call_tool("add_question", {"question": "q", "consoles": True})["isError"])
        table = {"mode": "jumptable", "bytes": "10000100 20000100"}
        little = json.loads(xbox.call_tool("compiler_idiom", table)["content"][0]["text"])
        self.assertEqual([t["target"] for t in little["targets"]], ["0x00010010", "0x00010020"])
        big = json.loads(everything.call_tool("compiler_idiom", table)["content"][0]["text"])
        self.assertIn("pass endian=little", big["bytes_read_as"])                       # says what it assumed
        div = json.loads(xbox.call_tool("compiler_idiom", {"mode": "magic_div", "divisor": "10"})["content"][0]["text"])
        self.assertIn("mul", json.dumps(div).lower())                                    # x86 sequence, not mulhwu
        self.assertNotIn("mulhw", json.dumps(div))


if __name__ == "__main__":
    unittest.main()
