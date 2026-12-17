"""Several servers as one (garlic_queue/pool.py): routing to a free server, skipping one that is off or too small,
the [servers.NAME] settings tables, the thinking switch, and the runner working one job per free slot.

Fake servers run on this computer only (127.0.0.1). Run from the project folder:  python -m unittest discover -s tests
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
_TEST_HOME = tempfile.mkdtemp(prefix="garlic-queue-test-home-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["GARLIC_QUEUE_HOME"] = _TEST_HOME
os.environ.pop("GARLIC_QUEUE_CONFIG", None)

from garlic_queue import config  # noqa: E402
from garlic_queue.client import Client, PromptTooLarge, ServerUnavailable  # noqa: E402
from garlic_queue.pool import ServerPool, make_client  # noqa: E402
from garlic_queue.queue import JobStore, Runner  # noqa: E402


def tearDownModule():
    shutil.rmtree(_TEST_HOME, ignore_errors=True)


class Fake:
    """An OpenAI-style server answering with its own name. health: None = no /health page (404), else that HTTP
    code. delay: seconds each answer takes. too_large: answer every chat with llama.cpp's context error."""

    def __init__(self, name, health=None, delay=0.0, too_large=False, key=None):
        outer = self
        self.name, self.health, self.delay, self.too_large, self.key = name, health, delay, too_large, key
        self.bodies, self.health_headers = [], []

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

            def do_GET(self):
                if self.path == "/health":
                    outer.health_headers.append(self.headers.get("Authorization"))
                    if outer.health is None:
                        return self._send(404, {})
                    return self._send(outer.health, {"status": "ok" if outer.health == 200 else "loading"})
                self._send(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if outer.key and self.headers.get("Authorization") != "Bearer " + outer.key:
                    return self._send(401, {"error": "bad key"})
                outer.bodies.append(body)
                if outer.too_large:
                    return self._send(400, {"error": {"type": "exceed_context_size_error", "message": "too big"}})
                time.sleep(outer.delay)
                self._send(200, {"choices": [{"message": {"role": "assistant", "content": outer.name},
                                              "finish_reason": "stop"}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def closed_port_url():
    """An address where nothing listens (connection refused)."""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


class PoolCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.close()
        self._tmp.cleanup()

    def fake(self, *a, **k):
        f = Fake(*a, **k)
        self.servers.append(f)
        return f

    def settings(self, main_url, extra=None, **kw):
        s = config.Settings(base_url=main_url, data_dir=str(self.tmp / "data"), context_tokens=8192,
                            timeout_seconds=10, slot_wait_seconds=2, pause_seconds=0)
        s.servers = extra or {}
        for k, v in kw.items():
            setattr(s, k, v)
        return config.validate(s)


class RoutingTests(PoolCase):
    def test_main_first_when_free(self):
        main, laptop = self.fake("main"), self.fake("laptop", health=200)
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health"}}))
        self.assertEqual(pool.chat("hi")[0], "main")
        self.assertEqual(pool.last_server.name, "main")
        self.assertEqual(laptop.bodies, [])

    def test_taken_main_sends_to_the_free_server(self):
        main, laptop = self.fake("main"), self.fake("laptop", health=200)
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health"}}))
        held = pool.members[0].take_slot()          # another program is using the main server
        try:
            self.assertEqual(pool.chat("hi")[0], "laptop")
        finally:
            held.release()
        self.assertEqual(main.bodies, [])
        self.assertEqual(laptop.health_headers, [None], "health is asked without the key")

    def test_server_that_is_off_is_skipped_and_the_wait_ends_busy(self):
        main, laptop = self.fake("main"), self.fake("laptop", health=503)   # 503 = still loading = off for now
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health"}},
                                        slot_wait_seconds=1))
        held = pool.members[0].take_slot()
        try:
            started = time.monotonic()
            with self.assertRaises(ServerUnavailable) as caught:
                pool.chat("hi")
            self.assertIn("busy", str(caught.exception))
            self.assertLess(time.monotonic() - started, 5)
        finally:
            held.release()
        self.assertEqual(laptop.bodies, [])
        self.assertEqual(pool.chat("hi")[0], "main", "the main server is used again once it's free")

    def test_refused_extra_falls_back_to_main_not_a_failure(self):
        main = self.fake("main")
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": closed_port_url()}}),
                          order=["laptop", "main"])
        self.assertEqual(pool.chat("hi")[0], "main")

    def test_main_off_uses_the_extra(self):
        laptop = self.fake("laptop", health=200)
        pool = ServerPool(self.settings(closed_port_url(), {"laptop": {"base_url": laptop.url,
                                                                       "health_path": "/health"}}))
        self.assertEqual(pool.chat("hi")[0], "laptop")

    def test_every_server_off_raises_unavailable(self):
        pool = ServerPool(self.settings(closed_port_url(), {"laptop": {"base_url": closed_port_url(),
                                                                       "health_path": "/health"}}))
        with self.assertRaises(ServerUnavailable):
            pool.chat("hi")

    def test_question_too_big_for_the_small_server_goes_to_the_big_one(self):
        main, laptop = self.fake("main"), self.fake("laptop", health=200)
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health",
                                                              "context_tokens": 2048}}),
                          order=["laptop", "main"])
        self.assertEqual(pool.chat("word " * 2000)[0], "main")       # about 2900 tokens: only main fits
        self.assertEqual(pool.chat("hi")[0], "laptop")
        self.assertEqual(laptop.bodies[0]["messages"][0]["content"], "hi")

    def test_server_saying_too_big_falls_back(self):
        main, laptop = self.fake("main"), self.fake("laptop", too_large=True)
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url}}), order=["laptop", "main"])
        self.assertEqual(pool.chat("hi")[0], "main")

    def test_too_big_everywhere_is_prompt_too_large(self):
        main, laptop = self.fake("main"), self.fake("laptop")
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url, "context_tokens": 2048}}))
        with self.assertRaises(PromptTooLarge):
            pool.chat("word " * 20000)
        self.assertEqual(main.bodies + laptop.bodies, [])

    def test_wrong_key_is_not_hidden_by_asking_elsewhere(self):
        """A key that's there but wrong (401) is the question's failure. (A key that isn't there at all makes the
        server "not paired", which is skipped: tests/test_server_states.py.)"""
        main, laptop = self.fake("main"), self.fake("laptop", key="right")
        os.environ["GARLIC_QUEUE_TEST_WRONG_KEY"] = "wrong-key-value"
        self.addCleanup(os.environ.pop, "GARLIC_QUEUE_TEST_WRONG_KEY", None)
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url,
                                                              "api_key_env": "GARLIC_QUEUE_TEST_WRONG_KEY"}}),
                          order=["laptop", "main"])
        with self.assertRaises(Exception) as caught:
            pool.chat("hi")
        self.assertNotIsInstance(caught.exception, ServerUnavailable)
        self.assertEqual(main.bodies, [])

    def test_two_programs_share_slots_through_the_folder(self):
        main = self.fake("main", delay=0.6)
        laptop = self.fake("laptop", health=200, delay=0.6)
        s = self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health"}})
        answers = []

        def one():
            answers.append(ServerPool(s).chat("hi")[0])  # a separate pool each: like separate programs
        threads = [threading.Thread(target=one) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(answers), ["laptop", "main"])

    def test_make_client_is_a_plain_client_for_one_server(self):
        main = self.fake("main")
        self.assertIsInstance(make_client(self.settings(main.url)), Client)
        self.assertIsInstance(make_client(self.settings(main.url, {"laptop": {"base_url": main.url}})), ServerPool)


class ThinkingAndKeyTests(PoolCase):
    def test_thinking_switch_and_tokens(self):
        laptop = self.fake("laptop")
        s = self.settings(laptop.url, enable_thinking="on", thinking_tokens=2500, max_reply_tokens=1500)
        Client(s).chat("hi")
        body = laptop.bodies[-1]
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": True})
        self.assertEqual(body["max_tokens"], 4000)
        Client(s).chat("hi", enable_thinking="off")
        self.assertEqual(laptop.bodies[-1]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(laptop.bodies[-1]["max_tokens"], 1500)
        Client(self.settings(laptop.url)).chat("hi")
        self.assertNotIn("chat_template_kwargs", laptop.bodies[-1])
        # "Think harder" on a server whose thinking is off by default turns it on for that call only
        off = self.settings(laptop.url, enable_thinking="off", thinking_tokens=2500, max_reply_tokens=1500)
        Client(off).chat("hi", reasoning_effort="high")
        self.assertEqual((laptop.bodies[-1]["chat_template_kwargs"], laptop.bodies[-1]["max_tokens"]),
                         ({"enable_thinking": True}, 4000))
        Client(off).chat("hi")
        self.assertEqual((laptop.bodies[-1]["chat_template_kwargs"], laptop.bodies[-1]["max_tokens"]),
                         ({"enable_thinking": False}, 1500))

    def test_key_file_is_used_when_the_variable_is_unset(self):
        laptop = self.fake("laptop", key="a" * 64)
        key_file = self.tmp / "server.key"
        key_file.write_text("a" * 64 + "\n", encoding="utf-8")
        s = self.settings(laptop.url, api_key_env="NO_SUCH_VAR_Y", api_key_file=str(key_file))
        self.assertEqual(Client(s).chat("hi")[0], "laptop")
        self.assertNotIn("a" * 64, repr(s))


class SettingsFileTests(PoolCase):
    def write(self, text):
        path = self.tmp / "settings.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_servers_tables(self):
        path = self.write('[server]\nbase_url = "http://127.0.0.1:1"\n\n[servers.laptop]\n'
                          'base_url = "http://127.0.0.1:2"\nmodel = "small"\ncontext_tokens = 32768\n'
                          'enable_thinking = true\nthinking_tokens = 2500\nhealth_path = "/health"\n')
        s = config.load(str(path), environ={})
        self.assertEqual(list(s.servers), ["laptop"])
        laptop = config.server_settings(s, "laptop")
        self.assertEqual((laptop.base_url, laptop.model, laptop.enable_thinking), ("http://127.0.0.1:2", "small", "on"))
        self.assertEqual(laptop.servers, {})
        self.assertEqual(s.base_url, "http://127.0.0.1:1")

    def test_bad_server_tables(self):
        for text in ('[servers.laptop]\nmodel = "x"\n', '[servers.laptop]\nbase_url = "http://a"\ndata_dir = "x"\n',
                     '[servers.main]\nbase_url = "http://a"\n', '[servers.laptop]\nbase_url = "http://a"\n'
                     'enable_thinking = "maybe"\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                s = config.load(str(self.write(text)), environ={})
                config.server_settings(s, next(iter(s.servers)))

    def test_planned_server_is_listed_but_never_asked(self):
        main, legion = self.fake("main"), self.fake("legion", health=200)
        path = self.write(f'[server]\nbase_url = "{main.url}"\nslot_wait_seconds = 1\n\n[servers.legion]\nenabled = false\n'
                          'model = "qwen3.5-9b"\n\n'
                          f'[servers.later]\nenabled = false\nbase_url = "{legion.url}"\nhealth_path = "/health"\n')
        s = config.load(str(path), environ={})
        self.assertEqual(s.servers, {})
        self.assertEqual(sorted(s.planned_servers), ["later", "legion"])
        self.assertNotIn("enabled", s.planned_servers["later"])
        pool = ServerPool(s)
        self.assertEqual([m.name for m in pool.members], ["main"])
        self.assertIn(("legion", "qwen3.5-9b", "not set up"), pool.status())
        held = pool.members[0].take_slot()          # main busy: a planned server still isn't asked
        try:
            with self.assertRaises(ServerUnavailable):
                pool.chat("hi")
        finally:
            held.release()
        self.assertEqual(legion.bodies, [])

    def test_enabled_true_is_an_ordinary_server(self):
        path = self.write('[server]\nbase_url = "http://127.0.0.1:1"\n\n[servers.legion]\nenabled = "yes"\n'
                          'base_url = "http://127.0.0.1:2"\n')
        s = config.load(str(path), environ={})
        self.assertEqual(list(s.servers), ["legion"])
        self.assertEqual(s.planned_servers, {})
        self.assertEqual(config.server_settings(s, "legion").base_url, "http://127.0.0.1:2")


class ParallelRunnerTests(PoolCase):
    def test_one_job_per_free_slot(self):
        main = self.fake("main", delay=0.4)
        laptop = self.fake("laptop", health=200, delay=0.4)
        s = self.settings(main.url, {"laptop": {"base_url": laptop.url, "health_path": "/health"}})
        store = JobStore(s.data_path)
        for i in range(4):
            store.add("qa", {"prompt": f"question {i}"})
        runner = Runner(s, make_client(s), store=store, log=lambda m: None)
        self.assertEqual(runner.workers(), 2)
        started = time.monotonic()
        runner.run(once=True)
        took = time.monotonic() - started
        statuses = [j["status"] for j in store.all()]
        self.assertEqual(statuses, ["done"] * 4, statuses)
        self.assertTrue(main.bodies and laptop.bodies, "both servers worked")
        self.assertLess(took, 4 * 0.4 + 1.5)


if __name__ == "__main__":
    unittest.main()
