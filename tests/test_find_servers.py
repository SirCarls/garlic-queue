"""Find my model servers (garlic_queue/find_servers.py): what counts as a model server, following a set-up server
to its new address by its own key (and only then sending a key), saving the new address, and the report.

Fake servers run on this computer only (127.0.0.1); the search is pointed at 127.0.0.1 alone.
Run from the project folder:  python -m unittest discover -s tests
"""
import ipaddress
import json
import os
import secrets
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import test_pool as tp
from garlic_queue import config, find_servers

LOOPBACK = [ipaddress.IPv4Network("127.0.0.1/32")]


class ModelServer:
    """/health like llama-server, /v1/models (needing `key` when given), and a record of the keys it was sent."""

    def __init__(self, models=("bonsai-2-9b",), key=None, kind="llama"):
        outer = self
        self.models, self.key, self.kind, self.keys_seen = list(models), key, kind, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body):
                data = json.dumps(body).encode() if not isinstance(body, bytes) else body
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                sent = self.headers.get("Authorization")
                if sent:
                    outer.keys_seen.append(sent)
                if outer.kind == "oracle":      # like the real PS3/360 oracle: every other page is a key error
                    return self.send(200, b"<html><title>Instruction oracle</title></html>") if self.path == "/" \
                        else self.send(401, {"error": "Invalid or missing X-API-Key"})
                if self.path == "/health" and outer.kind == "llama":
                    return self.send(200, {"status": "ok"})
                if self.path == "/v1/models":
                    if outer.key and sent != "Bearer " + outer.key:
                        return self.send(401, {"error": {"message": "Invalid API Key"}})
                    return self.send(200, {"data": [{"id": m} for m in outer.models]})
                self.send(404, {})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.address = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FindTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.servers = []
        self._home = find_servers.is_home_address
        find_servers.is_home_address = lambda host: True       # the tests' servers are on 127.0.0.1

    def tearDown(self):
        find_servers.is_home_address = self._home
        for s in self.servers:
            s.close()
        self._tmp.cleanup()

    def server(self, **k):
        s = ModelServer(**k)
        self.servers.append(s)
        return s

    def scan(self, *servers):
        return find_servers.scan(nets=LOOPBACK, ports=[s.port for s in servers])

    def test_what_counts_as_a_model_server(self):
        llama, keyed, oracle = self.server(), self.server(key="k" * 64, kind="openai"), self.server(kind="oracle")
        found = {h["address"]: h for h in self.scan(llama, keyed, oracle)}
        self.assertEqual(found[llama.address]["state"], "ready")
        self.assertEqual(found[llama.address]["models"], ["bonsai-2-9b"])
        self.assertEqual(found[keyed.address]["state"], "needs a key")
        self.assertNotIn(oracle.address, found, "an instruction oracle isn't a model server")
        self.assertEqual(llama.keys_seen + keyed.keys_seen + oracle.keys_seen, [], "the search sends no key")

    def settings_file(self, main, laptop_url, key):
        key_file = self.tmp / "laptop.key"
        key_file.write_text(key + "\n")
        path = self.tmp / "settings.toml"
        path.write_text(f'base_url = "{main.address}"\ndata_dir = "{(self.tmp / "d").as_posix()}"\n\n'
                        f'[servers.laptop]\nbase_url = "{laptop_url}/v1"\nmodel = "bonsai-2-9b"\n'
                        f'api_key_file = "{key_file.as_posix()}"\nhealth_path = "/health"\n')
        return path, config.load(str(path), environ={})

    def test_a_moved_server_is_followed_by_its_own_key_and_saved(self):
        key = secrets.token_hex(32)
        main = self.server(models=("Qwen3.5-9B",))
        stranger = self.server(key=secrets.token_hex(32))      # another model server that needs its own key
        laptop = self.server(key=key)                           # the laptop, at a new address
        path, s = self.settings_file(main, tp.closed_port_url(), key)
        results, new = find_servers.match(s, self.scan(main, stranger, laptop))
        self.assertEqual(results["main"], ("here", main.address))
        self.assertEqual(results["laptop"], ("moved", laptop.address + "/v1"))
        self.assertEqual([h["address"] for h in new], [stranger.address])
        self.assertEqual(main.keys_seen, [], "a server at its own address is never sent a key")
        self.assertEqual(find_servers.save_moved(s, results, path), ["laptop"])
        again = config.load(str(path), environ={})
        self.assertEqual(again.servers["laptop"]["base_url"], laptop.address + "/v1")
        self.assertEqual(again.base_url, main.address, "the rest of the file is kept")
        lines = "\n".join(find_servers.report_lines(results, new))
        self.assertIn("new address", lines)
        self.assertNotIn(key, lines + json.dumps(results))

    def test_no_key_means_no_guessing(self):
        main, laptop = self.server(), self.server(key=secrets.token_hex(32))
        _, s = self.settings_file(main, tp.closed_port_url(), "")
        os.environ.pop("GARLIC_QUEUE_LAPTOP_KEY", None)
        results, new = find_servers.match(s, self.scan(main, laptop))
        self.assertEqual(results["laptop"], ("off", None))
        self.assertEqual(laptop.keys_seen, [])
        self.assertEqual([h["address"] for h in new], [laptop.address])

    def test_moved_address_keeps_the_path(self):
        self.assertEqual(find_servers.moved_address("http://192.168.1.50:8080/v1", "http://192.168.1.60:8080"),
                         "http://192.168.1.60:8080/v1")
        self.assertEqual(find_servers.host_port("https://example.org/v1"), ("example.org", 443))

    def test_server_table_setter_keeps_other_tables(self):
        path = self.tmp / "s.toml"
        path.write_text('base_url = "a"\n\n[servers.laptop]\nbase_url = "old"\nmodel = "m"\n\n[servers.desk]\n'
                        'base_url = "keep"\n')
        config.set_server_value_in_file(path, "laptop", "base_url", "new")
        config.set_server_value_in_file(path, "legion", "base_url", "added")
        text = path.read_text()
        self.assertIn("[servers.laptop]\nbase_url = 'new'\nmodel = \"m\"", text)
        self.assertIn('[servers.desk]\nbase_url = "keep"', text)
        self.assertTrue(text.rstrip().endswith("[servers.legion]\nbase_url = 'added'"))


if __name__ == "__main__":
    unittest.main()
