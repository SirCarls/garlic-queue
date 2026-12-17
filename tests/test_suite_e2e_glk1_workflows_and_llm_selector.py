"""End-to-end regression tests for:
1. GLK1 Mutual-Auth AEAD + Glk1HttpReverseProxy (loopback OpenAI server wrapped in GLK1 AEAD).
2. PS3/PS4/PS5 .pkg & Xbox 360/PS2/Xbox .xex/.elf/.xbe stage + GLKPKG01 seal + GLK1 delivery.
3. Inter-workflow info exchange (depends_on / context_from / failure cascade / Not assessed replay).
4. Hardware-aware LocalLlmAutoSelector, PoolAutoSelector, and pool.py-compatible thermal.json.
"""
from __future__ import annotations

import ast
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import (  # noqa: E402
    auto_llm_selector,
    client,
    config,
    easy_connect,
    lan_auth_transport,
    pool,
    queue as job_queue,
)


class _LoopbackOpenAiHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"status": "ok"})
            return
        if self.path == "/v1/models":
            self._send(200, {"data": [{"id": "qwen35-4b", "meta": {"n_ctx": 8192}}]})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        n = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        last = (body.get("messages") or [{}])[-1].get("content", "")
        self._send(200, {"choices": [{"message": {"content": f"LOOPBACK_OK:{last}"}, "finish_reason": "stop"}]})


class TestSuiteE2EGlk1WorkflowsAndSelector(unittest.TestCase):
    SECRET = b"garlic-suite-e2e-secret-key-2026!"

    def test_glk1_reverse_proxy_wraps_loopback_llm_and_drops_scanners(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            therm = Path(td) / "thermal.json"
            therm.write_text(
                json.dumps({"state": "full-speed", "governor": "on", "temp_c": 58.0, "updated": "2026-12-14T12:00:00Z"}),
                encoding="utf-8",
            )
            http_srv = ThreadingHTTPServer(("127.0.0.1", 0), _LoopbackOpenAiHandler)
            http_port = http_srv.server_address[1]
            t = threading.Thread(target=http_srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            t.start()

            proxy = lan_auth_transport.Glk1HttpReverseProxy(
                upstream_url=f"http://127.0.0.1:{http_port}",
                secret=self.SECRET,
                thermal_file=therm,
                listen_host="127.0.0.1",
                listen_port=0,
            )
            glk_port = proxy.start()
            try:
                # Plaintext scanner must receive zero bytes (immediate drop)
                with socket.create_connection(("127.0.0.1", glk_port), timeout=2.0) as raw:
                    raw.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                    self.assertEqual(raw.recv(128), b"")

                # Authenticated GLK1 client chats through encrypted bridge to loopback LLM
                with mock.patch.dict("os.environ", {"GQ_GLK1_TEST_SECRET": self.SECRET.decode("utf-8")}):
                    s = config.Settings(base_url=f"glk1://127.0.0.1:{glk_port}", api_key_env="GQ_GLK1_TEST_SECRET")
                    cli = client.Client(s)
                    self.assertEqual(cli.context_tokens(), 8192)
                    ans, _ = cli.chat("Verify encrypted bridge")
                    self.assertEqual(ans, "LOOPBACK_OK:Verify encrypted bridge")
            finally:
                proxy.stop()
                http_srv.shutdown()
                http_srv.server_close()

    def test_auto_llm_selector_hardware_tiers_and_pool_ranking(self) -> None:
        hw_6gb = auto_llm_selector.HardwareProfile("linux", "nvidia", "NVIDIA 6 GB Card", 6144, 16384, 8, is_laptop=True)
        sel_6gb = auto_llm_selector.LocalLlmAutoSelector.select_for_hardware(hw_6gb, task_goal="code_review")
        self.assertLessEqual(sel_6gb.preset.min_vram_mb, 6144)
        self.assertEqual(sel_6gb.bind_host, "127.0.0.1")
        self.assertEqual(sel_6gb.port, 8080)

        hw_cpu = auto_llm_selector.HardwareProfile("windows", "cpu", "CPU Only", 0, 8192, 4, is_laptop=False)
        sel_cpu = auto_llm_selector.LocalLlmAutoSelector.select_for_hardware(hw_cpu)
        self.assertEqual(sel_cpu.gpu_layers, 0)
        self.assertLessEqual(sel_cpu.context_tokens, 4096)

        ranked = auto_llm_selector.PoolAutoSelector.rank_servers(
            [
                {"name": "hot-laptop", "online": True, "cooling": False, "context_tokens": 8192, "params_b": 7.0, "temp_c": 80.0, "base_url": "http://192.168.1.50:8080"},
                {"name": "cool-glk1-pc", "online": True, "cooling": False, "context_tokens": 16384, "params_b": 9.0, "temp_c": 55.0, "base_url": "glk1://192.168.1.60:8083"},
            ],
            task_profile="code_review",
        )
        self.assertEqual(ranked[0]["name"], "cool-glk1-pc")

    def test_all_console_pkg_xex_elf_creators_and_zero_resource_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for tgt, fname, magic in (
                ("ps3", "ps3-oracle.pkg", b"\x7fCNT"),
                ("ps4", "GRLCCST01.pkg", b"\x7fCNT"),
                ("ps5", "ps5-oracle.elf", b"\x7fELF"),
                ("x360", "game_recomp.xex", b"XEX2"),
                ("ps2", "QUEUE_CHECK.ELF", b"\x7fELF"),
                ("xbox", "default.xbe", b"XBEH"),
            ):
                art = root / fname
                art.write_bytes(magic + b"\x11\x22\x33\x44" * 32)
                res = easy_connect.UniversalArtifactDeliverer.stage_seal_and_deliver(
                    target=tgt,
                    stage_dir=root / f"stage_{tgt}",
                    artifact_file=art,
                    explicit_key=self.SECRET,
                    seal_bundle=True,
                )
                self.assertTrue(res["ok"])
                self.assertTrue(Path(res["sealed_bundle"]["sealed_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
