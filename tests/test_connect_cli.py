"""The terminal's connect command and saving a key before there's a settings file (a fresh copy, GUIDE section 2)."""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from garlic_queue import cli

KEY = "c" * 64


class KeyedServer:
    """A model server on 127.0.0.1 that answers only with KEY."""

    def __init__(self):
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

            def _keyed(self):
                return self.headers.get("Authorization") == "Bearer " + KEY

            def do_GET(self):
                if not self._keyed():
                    return self._send(401, {"error": "key"})
                if self.path.endswith("/models"):
                    return self._send(200, {"data": [{"id": "demo-model"}]})
                self._send(404, {})

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                if not self._keyed():
                    return self._send(401, {"error": "key"})
                self._send(200, {"choices": [{"message": {"role": "assistant", "content": "ready"},
                                              "finish_reason": "stop"}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FreshCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.server = KeyedServer()
        self.settings = self.tmp / "settings.toml"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GARLIC_QUEUE")}
        clean.update(XDG_CONFIG_HOME=str(self.tmp / "config"), APPDATA=str(self.tmp / "config"))
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.server.close()

    def run_cli(self, *argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("sys.stdin", io.StringIO(stdin)):
            code = cli.main(["--config", str(self.settings), *argv])
        return code, out.getvalue() + err.getvalue()

    def test_key_first_then_connect(self):
        code, said = self.run_cli("connect", self.server.address)
        self.assertEqual(code, 1)
        self.assertIn("garlic.sh key", said)                    # the terminal way, not the window's Key box
        self.assertFalse(self.settings.exists())
        code, said = self.run_cli("key", stdin=KEY + "\n")      # no settings file yet: key makes one
        self.assertEqual(code, 0, said)
        self.assertTrue(self.settings.is_file())
        self.assertNotIn(KEY, self.settings.read_text(encoding="utf-8"))
        code, said = self.run_cli("connect", self.server.address)
        self.assertEqual(code, 0, said)
        self.assertIn("Connected", said)
        self.assertNotIn(KEY, said)
        self.assertNotIn(KEY, self.settings.read_text(encoding="utf-8"))
        from garlic_queue import config
        s = config.load(str(self.settings), environ={})
        self.assertEqual((s.base_url, s.model), (f"http://{self.server.address}", "demo-model"))
        self.assertTrue(s.api_key_file.endswith("main.key"))

    def test_first_server_key_never_changes_a_server_table(self):
        # A first server without a key file, then a laptop with one: saving the first server's key must not
        # replace the laptop's line (it did before 2026-12-08), and must land above the server tables.
        self.settings.write_text('base_url = "http://127.0.0.1:9"\n\n[servers.laptop]\nbase_url = '
                                 '"http://127.0.0.1:8"\napi_key_file = "laptop.key"\n', encoding="utf-8")
        code, said = self.run_cli("key", stdin=KEY + "\n")
        self.assertEqual(code, 0, said)
        from garlic_queue import config
        s = config.load(str(self.settings), environ={})
        self.assertEqual(s.servers["laptop"]["api_key_file"], "laptop.key")
        self.assertTrue(s.api_key_file.endswith("main.key"))

    def test_a_named_settings_file_that_is_missing_is_never_swapped_for_another(self):
        from garlic_queue import config
        with self.assertRaises(FileNotFoundError):
            config.find_config(str(self.tmp / "missing.toml"))

    def test_nothing_there(self):
        self.server.close()
        code, said = self.run_cli("connect", self.server.address)
        self.assertEqual(code, 1)
        self.assertIn("Nothing answered", said)


if __name__ == "__main__":
    unittest.main()
