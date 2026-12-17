"""What each server is doing (garlic_queue/server_activity.py, the window's Models tab), sending a request again
after an HTTP 503 or a dropped connection (`retries`), and Find pairing a planned server by its key.

Fake servers run on this computer only (127.0.0.1). Run from the project folder:  python -m unittest discover -s tests
"""
import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

import test_pool as tp
from garlic_queue import config, find_servers, models_tab, server_activity
from garlic_queue.client import Client, ServerUnavailable
from garlic_queue.pool import ServerPool, make_client


class Flaky:
    """Answers the first `fail` chats with `how` ("503" or "drop": closes the connection without answering)."""

    def __init__(self, fail=1, how="503"):
        outer = self
        self.fail, self.how, self.calls = fail, how, 0

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                outer.calls += 1
                if outer.calls <= outer.fail:
                    if outer.how == "drop":
                        self.close_connection = True
                        self.connection.close()
                        return
                    data = b'{"error": "loading"}'
                    self.send_response(503)
                    self.send_header("Retry-After", "1")
                else:
                    data = json.dumps({"choices": [{"message": {"role": "assistant", "content": "fine"},
                                                    "finish_reason": "stop"}]}).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ActivityTests(tp.PoolCase):
    def test_each_request_is_noted_per_server_without_the_key(self):
        main, laptop = self.fake("main"), self.fake("laptop", key="k" * 64)
        key_file = self.tmp / "laptop.key"
        key_file.write_text("k" * 64 + "\n")
        pool = ServerPool(self.settings(main.url, {"laptop": {"base_url": laptop.url,
                                                              "api_key_file": str(key_file)}}),
                          order=["laptop", "main"])
        server_activity.PROGRAM = "a test"
        try:
            pool.chat("what is 2+2? (the key " + "k" * 64 + " must never be kept)")
        finally:
            server_activity.PROGRAM = ""
        record = server_activity.load(pool.folder, "laptop")
        self.assertEqual(record["working"], [])
        self.assertEqual(len(record["recent"]), 1)
        entry = record["recent"][0]
        self.assertEqual(entry["by"], "a test")
        self.assertEqual(entry["answer"], "laptop")
        self.assertIn("what is 2+2?", entry["question"])
        self.assertNotIn("k" * 64, json.dumps(record))
        self.assertEqual(server_activity.load(pool.folder, "main")["recent"], [])

    def test_a_failure_is_noted_and_the_list_stays_short(self):
        folder = self.tmp / "slots"
        for i in range(server_activity.RECENT + 3):
            rid = server_activity.started(folder, "main", [{"role": "user", "content": f"q{i}"}])
            self.assertEqual(len(server_activity.load(folder, "main")["working"]), 1)
            server_activity.finished(folder, "main", rid, error="ServerTimedOut: too slow" if i == 0 else None,
                                     answer=None if i == 0 else f"a{i}")
        record = server_activity.load(folder, "main")
        self.assertEqual(len(record["recent"]), server_activity.RECENT)
        self.assertEqual(record["recent"][0]["answer"], f"a{server_activity.RECENT + 2}")
        self.assertIn("Idle", models_tab.now_line(record))
        self.assertIn("Q: q", models_tab.history_text(record))

    def test_plain_client_notes_as_main(self):
        main = self.fake("only")
        client = make_client(self.settings(main.url))
        client.chat("hello")
        folder = self.tmp / "data" / "slots"
        self.assertEqual(server_activity.load(folder, "main")["recent"][0]["answer"], "only")


class RetryTests(tp.PoolCase):
    def flaky(self, **k):
        f = Flaky(**k)
        self.servers.append(f)
        return f

    def test_503_is_sent_again_once(self):
        f = self.flaky(fail=1, how="503")
        client = Client(self.settings(f.url, retries=1), sleep=lambda s: None)
        self.assertEqual(client.chat("hi")[0], "fine")
        self.assertEqual(f.calls, 2)

    def test_dropped_connection_is_sent_again_once(self):
        f = self.flaky(fail=1, how="drop")
        client = Client(self.settings(f.url, retries=1), sleep=lambda s: None)
        self.assertEqual(client.chat("hi")[0], "fine")

    def test_without_retries_or_after_them_it_fails(self):
        f = self.flaky(fail=2, how="503")
        with self.assertRaises(ServerUnavailable):
            Client(self.settings(f.url, retries=1), sleep=lambda s: None).chat("hi")
        self.assertEqual(f.calls, 2)
        g = self.flaky(fail=1, how="503")
        with self.assertRaises(ServerUnavailable):
            Client(self.settings(g.url), sleep=lambda s: None).chat("hi")
        self.assertEqual(g.calls, 1)

    def test_retries_is_a_per_server_setting(self):
        self.assertIn("retries", config.SERVER_KEYS)
        with self.assertRaises(ValueError):
            self.settings("http://127.0.0.1:9", retries=9)


class Hot:
    """A laptop server that reports its heat at /thermal.json (with its key) and answers chats with its name."""

    def __init__(self, name, state="full-speed", pause=0, key="h" * 64, updated="now", governor=None):
        outer = self
        self.name, self.state, self.pause, self.key, self.chats, self.thermal_auth = name, state, pause, key, 0, []
        self.updated, self.governor = updated, governor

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
                if self.path == "/thermal.json":
                    outer.thermal_auth.append(self.headers.get("Authorization"))
                    if self.headers.get("Authorization") != "Bearer " + outer.key:
                        return self._send(401, {"error": "key"})
                    report = {"temp_c": 70.5, "pause_pct": outer.pause, "state": outer.state,
                              "target_c": 76, "stop_c": 82, "updated": outer.updated}
                    if outer.governor:
                        report["governor"] = outer.governor
                    return self._send(200, report)
                self._send(404, {})

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                outer.chats += 1
                self._send(200, {"choices": [{"message": {"role": "assistant", "content": outer.name},
                                              "finish_reason": "stop"}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ThermalTests(tp.PoolCase):
    def hot(self, *a, **k):
        h = Hot(*a, **k)
        self.servers.append(h)
        return h

    def pool(self, *laptops):
        tables = {}
        for h in laptops:
            key = self.tmp / f"{h.name}.key"
            key.write_text(h.key + "\n")
            tables[h.name] = {"base_url": h.url, "api_key_file": str(key), "thermal_path": "/thermal.json"}
        return ServerPool(self.settings(laptops[0].url, tables), order=[h.name for h in laptops])

    def test_cooler_laptop_first_and_stopped_one_skipped(self):
        a, b = self.hot("a", state="slowing", pause=40), self.hot("b", state="slowing", pause=10)
        self.assertEqual(self.pool(a, b).chat("hi")[0], "b")                 # lower pause_pct first
        c, d = self.hot("c", state="stopped"), self.hot("d")
        self.assertEqual(self.pool(c, d).chat("hi")[0], "d")                 # stopped: skipped, never held
        self.assertEqual(c.chats, 0)
        self.assertEqual(set(c.thermal_auth), {"Bearer " + "h" * 64})        # asked with its own key only

    def test_a_stale_stop_is_ignored(self):
        # A hard stop writes "stopped" once; when the server comes back without its governor that report stays.
        import datetime
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=13)).isoformat()
        fresh = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "1Z")   # 7 digits, Z
        stale, other = self.hot("stale", state="stopped", updated=old), self.hot("other")
        self.assertEqual(self.pool(stale, other).chat("hi")[0], "stale")      # old report: treated as no report
        still, other2 = self.hot("still", state="stopped", updated=fresh), self.hot("other2")
        self.assertEqual(self.pool(still, other2).chat("hi")[0], "other2")    # a fresh stop is still believed

    def test_a_report_that_stops_changing_goes_stale_after_30_s(self):
        import datetime, json as _json
        minute = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=60)).isoformat()
        stuck, other = self.hot("stuck", state="stopped", updated=minute), self.hot("other")
        pool = self.pool(stuck, other)
        self.assertTrue(pool.members[0].cooling())     # 60 s by the clocks only: could be clock skew, believed
        saved = pool.members[0]._thermal_file
        data = _json.loads(saved.read_text())
        data["_asked"], data["_seen"] = 0, data["_seen"] - 40                # the same time, seen 40 s ago
        saved.write_text(_json.dumps(data))
        self.assertFalse(pool.members[0].cooling())    # unchanged for 30 s: a leftover

    def test_governor_off_is_asked_last(self):
        from garlic_queue.pool import thermal_words
        a, b = self.hot("a", state="unthrottled", governor="off"), self.hot("b", state="slowing", pause=30)
        self.assertEqual(self.pool(a, b).chat("hi")[0], "b")                 # the guarded laptop first
        self.assertIn("governor off", thermal_words({"state": "unthrottled", "governor": "off", "temp_c": 80.0}))

    def test_words_and_a_server_without_thermal(self):
        from garlic_queue.pool import thermal_words
        self.assertIn("stopped to cool down (71 °C)", thermal_words({"state": "stopped", "temp_c": 70.6}))
        self.assertEqual(thermal_words(None), "")
        self.assertNotIn("-1", thermal_words({"state": "stopped", "temp_c": -1.0, "pause_pct": 100.0}))
        self.assertIn("fans", thermal_words({"state": "fan-grace", "temp_c": 76.0}))
        main = self.fake("main")
        pool = ServerPool(self.settings(main.url))
        self.assertIsNone(pool.members[0].thermal())
        self.assertEqual(pool.chat("hi")[0], "main")


class PairTests(unittest.TestCase):
    def test_planned_server_with_its_key_is_paired_by_find(self):
        import tempfile
        from pathlib import Path
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        tmp = Path(holder.name)
        key = tmp / "legion.key"
        key.write_text("a" * 64 + "\n")
        settings_file = tmp / "settings.toml"
        settings_file.write_text('base_url = "http://192.168.1.50:8080"\n\n[servers.legion]\nenabled = false\n'
                                 f'model = "qwen3.5-9b"\napi_key_file = "{key.as_posix()}"\n', encoding="utf-8")
        s = config.load(str(settings_file), environ={})
        self.assertIn("legion", s.planned_servers)
        found = [{"address": "http://192.168.1.60:8080", "state": "needs a key", "models": []}]
        asked = []

        def opener(request, timeout=None):
            import io
            import urllib.error
            asked.append((request.full_url, request.headers.get("Authorization")))
            if request.headers.get("Authorization") == "Bearer " + "a" * 64:
                return _Reply(200, {"data": [{"id": "qwen3.5-9b"}]})
            raise urllib.error.HTTPError(request.full_url, 401, "no", {}, io.BytesIO(b'{"error": "key"}'))

        orig = find_servers.ask_host
        find_servers.ask_host = lambda ip, port, opener=None: None      # the main server is off in this test
        try:
            results, new = find_servers.match(s, found, opener=opener)
        finally:
            find_servers.ask_host = orig
        self.assertEqual(results["legion"], ("paired", "http://192.168.1.60:8080"))
        self.assertEqual(new, [])
        self.assertTrue(all(url.startswith("http://192.168.1.60:8080") for url, _ in asked))
        self.assertEqual(find_servers.save_moved(s, results, settings_file), ["legion"])
        again = config.load(str(settings_file), environ={})
        self.assertEqual(again.servers["legion"]["base_url"], "http://192.168.1.60:8080")
        self.assertNotIn("legion", again.planned_servers)
        lines = find_servers.report_lines(results, new)
        self.assertTrue(any("Saved and switched on" in line for line in lines))
        self.assertFalse(any("a" * 64 in line for line in lines))


class _Reply:
    def __init__(self, status, body):
        self.status, self._data = status, json.dumps(body).encode()

    def read(self, n=-1):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


if __name__ == "__main__":
    unittest.main()
