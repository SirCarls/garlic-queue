"""Super-Minimal Portable Network PC Oracle (<= 8 GB DDR4, Win 11/10/lower + Linux, Zero-PATH).

Features:
- Pure Python standard library (zero pip dependencies), ~20-28 MB RAM (pair with pc_oracle_tiny.c for ~2-4 MB RAM).
- Loopback-only by default (127.0.0.1:8083); optional private-LAN mode with X-API-Key + non-LAN rejection.
- Hard bounds: <= 16 KB JSON body, <= 256 batch items, isolated 256-byte scratch buffer (/exec-mem).
- Integrated ThermalGovernor + MasterKillSwitch (POST /master-off halts cleanly and scrubs API key from RAM).
"""
from __future__ import annotations

import argparse
import hmac
import json
import secrets
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch, scrub_bytes
from garlic_suite.core.queue_engine import is_private_or_loopback
from garlic_suite.core.thermals import ThermalGovernor
from garlic_suite.hardware.cpu_rounding import CpuRoundingEngine
from garlic_suite.hardware.memory_helpers import MemoryConverter
from garlic_suite.hardware.native_cpu_bridge import NativeCpuBridge


MAX_BODY_BYTES = 16 * 1024
MAX_BATCH_ITEMS = 256


class PcOracleServer:
    """Modular, testable, network-safe PC hardware/reference oracle."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8083,
        *,
        api_key: str | None = None,
        suite_root: str | Path | None = None,
    ) -> None:
        if not is_private_or_loopback(host):
            raise ValueError(f"Refusing to bind PC oracle on non-private address: {host!r}")
        self.host = host
        self.port = port
        self._key_buf = bytearray((api_key or secrets.token_hex(24)).encode("utf-8"))
        self.killswitch = MasterKillSwitch(suite_root)
        self.governor = ThermalGovernor()
        self.rounding = CpuRoundingEngine()
        self.mem = MemoryConverter(256)
        self.native = NativeCpuBridge(suite_root)
        self._lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None

    def get_api_key(self) -> str:
        return self._key_buf.decode("utf-8")

    def _authorized(self, header_key: str) -> bool:
        if not self._key_buf:
            return False
        return hmac.compare_digest(header_key.encode("utf-8"), bytes(self._key_buf))

    def _exec_op(self, item: dict[str, Any]) -> dict[str, Any]:
        op = str(item.get("op", "")).strip().lower()
        # Reject booleans masquerading as ints
        for k in ("a", "b", "c", "offset", "value"):
            if isinstance(item.get(k), bool):
                raise ValueError(f"Boolean rejected for numeric field {k!r}")
        if op == "f2i_compare":
            return self.rounding.compare_f2i_saturation(float(item["a"]))
        if op == "spu_fma_sw":
            return self.rounding.spu_ftz_rtz_mul_add(float(item["a"]), float(item["b"]), float(item["c"]))
        if op == "add32":
            a, b = int(item["a"]) & 0xFFFFFFFF, int(item["b"]) & 0xFFFFFFFF
            s = a + b
            return {"res_u32": f"0x{s & 0xFFFFFFFF:08X}", "carry": int(s > 0xFFFFFFFF)}
        if op == "bswap32":
            return {"res_u32": f"0x{self.mem.bswap32(int(item['a'])):08X}"}
        if op == "hendec3n":
            return {"xyz": list(self.mem.decode_hendec3n(int(item["a"])))}
        if op == "x87_eval":
            return self.native.x87_eval(str(item.get("x87_op", "div")), float(item["a"]), float(item.get("b", 0.0)), int(str(item.get("cw_hex", "0x027F")), 0))
        if op == "sse_cvttss2si":
            return self.native.sse_cvttss2si(float(item["a"]), int(str(item.get("mxcsr", "0x1F80")), 0))
        if op == "sse_rcpss":
            return self.native.sse_approx(float(item["a"]), rsqrt=False)
        if op == "sse_rsqrtss":
            return self.native.sse_approx(float(item["a"]), rsqrt=True)
        if op in ("adc32", "sbb32"):
            return self.native.eflags_adc_sbb(op, int(item["a"]), int(item["b"]), int(item.get("cin", 0)))
        if op == "cpuid_info":
            return self.native.cpu_vendor()
        raise ValueError(f"Op {op!r} is not on the strict allowlist.")

    def start(self, *, background: bool = False) -> tuple[str, int]:
        self.governor.apply_low_heat_process_priority()
        self.killswitch.install_signal_handlers()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _reply(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _check_client_and_state(self) -> bool:
                if not is_private_or_loopback(self.client_address[0]):
                    self._reply(403, {"ok": False, "error": "private_lan_only"})
                    return False
                if outer.killswitch.is_off():
                    self._reply(503, {"ok": False, "status": "OFF", "error": "master_off_engaged"})
                    return False
                return True

            def do_GET(self) -> None:
                if not self._check_client_and_state():
                    return
                if self.path == "/health":
                    snap = outer.governor.sample(master_off=outer.killswitch.is_off())
                    return self._reply(200, {
                        "ok": snap.state in ("ready", "warm"),
                        "arch": outer.rounding.detect_host_cpu()["suggested_profile"],
                        "thermal_state": snap.state,
                        "cpu_temp_c": snap.cpu_temp_c,
                        "ram_avail_mb": snap.ram_avail_mb,
                    })
                if self.path == "/ops-list":
                    return self._reply(200, {
                        "allowlist": ["adc32", "add32", "bswap32", "cpuid_info", "f2i_compare", "hendec3n", "sbb32", "spu_fma_sw", "sse_cvttss2si", "sse_rcpss", "sse_rsqrtss", "x87_eval"], "native_silicon_loaded": outer.native.is_native_hardware,
                        "mem_scratch_bytes": len(outer.mem.scratch),
                    })
                self._reply(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                if not self._check_client_and_state():
                    return
                if not outer._authorized(self.headers.get("X-API-Key", "")):
                    return self._reply(401, {"ok": False, "error": "unauthorized"})
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "bad_content_length"})
                if length < 0 or length > MAX_BODY_BYTES:
                    return self._reply(413, {"ok": False, "error": f"body_exceeds_{MAX_BODY_BYTES}_bytes"})
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    return self._reply(400, {"ok": False, "error": "invalid_json"})

                if self.path == "/master-off":
                    outer.killswitch.engage(reason="http_master_off", write_sentinel=False)
                    self._reply(200, {"ok": True, "status": "OFF"})
                    threading.Thread(target=outer.stop, daemon=True).start()
                    return

                if self.path == "/exec":
                    try:
                        with outer._lock:
                            res = outer._exec_op(body)
                        return self._reply(200, {"ok": True, "result": res})
                    except Exception as exc:  # noqa: BLE001
                        return self._reply(400, {"ok": False, "error": str(exc)})

                if self.path == "/exec-mem":
                    try:
                        off = int(body.get("offset", 0))
                        val = int(body.get("write_be32", 0))
                        with outer._lock:
                            outer.mem.write_be32(off, val)
                            be = outer.mem.read_be32(off)
                            le = outer.mem.read_le32(off)
                        return self._reply(200, {"ok": True, "be32": f"0x{be:08X}", "le32": f"0x{le:08X}"})
                    except Exception as exc:  # noqa: BLE001
                        return self._reply(400, {"ok": False, "error": str(exc)})

                if self.path == "/batch":
                    items = body.get("items")
                    if not isinstance(items, list) or len(items) > MAX_BATCH_ITEMS:
                        return self._reply(400, {"ok": False, "error": f"items must be list <= {MAX_BATCH_ITEMS}"})
                    out = []
                    with outer._lock:
                        for it in items:
                            out.append(outer._exec_op(it))
                    return self._reply(200, {"ok": True, "results": out})

                self._reply(404, {"ok": False, "error": "not_found"})

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        actual_host, actual_port = self._httpd.server_address
        self.killswitch.register_shutdown_hook(self.stop)
        if background:
            t = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            t.start()
            return actual_host, actual_port
        try:
            self._httpd.serve_forever()
        finally:
            self.stop()
        return actual_host, actual_port

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
            self._httpd = None
        scrub_bytes(self._key_buf)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Portable, low-RAM, thermal-safe PC Network Oracle.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8083)
    args = parser.parse_args(argv)
    srv = PcOracleServer(host=args.host, port=args.port)
    print(json.dumps({"listening": f"http://{args.host}:{args.port}", "ephemeral_key_len": len(srv.get_api_key())}))
    srv.start(background=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
