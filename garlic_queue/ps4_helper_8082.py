"""Priority-aware, mutually-authenticated PS4 (:8082 / GLK1 :8083) helper server & check.

Security hardening:
- Enforces bounded, thread-safe HTTP nonce anti-replay cache inside the ±60s HMAC window
  so captured signed requests cannot be replayed.
- Enforces private RFC 1918 / loopback peers and dual Master Killswitch (HTTP 503 when engaged).
- Yields cleanly as "Not assessed" whenever PS4 Garlic-LLM (:8080) is busy or queued.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import asdict, dataclass
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import secrets
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

from . import lan_auth_transport

DEFAULT_HELPER_PORT = 8082
DEFAULT_SECURE_HELPER_PORT = 8083
MAX_BODY_BYTES = 16384
AUTH_SKEW_SECONDS = 60
PRIORITY_WEIGHTS = {
    "critical": 4,
    "high": 3,
    "primary": 3,
    "normal": 2,
    "standard": 2,
    "low": 1,
    "background": 1,
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


class NonceReplayCache:
    """Thread-safe bounded anti-replay cache for `X-Garlic-Nonce` headers."""

    def __init__(self, max_entries: int = 4096, ttl_seconds: float = AUTH_SKEW_SECONDS * 2.0) -> None:
        self._lock = threading.Lock()
        self._seen: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._max_entries = max(64, int(max_entries))
        self._ttl = float(ttl_seconds)

    def check_and_record(self, key_id: str, nonce: str, now: float | None = None) -> bool:
        ts_now = time.time() if now is None else float(now)
        token = (key_id, nonce)
        with self._lock:
            cutoff = ts_now - self._ttl
            while self._seen:
                oldest_k, oldest_t = next(iter(self._seen.items()))
                if oldest_t < cutoff:
                    self._seen.pop(oldest_k, None)
                else:
                    break
            if token in self._seen:
                return False
            self._seen[token] = ts_now
            while len(self._seen) > self._max_entries:
                self._seen.popitem(last=False)
            return True


_DEFAULT_HTTP_NONCE_CACHE = NonceReplayCache()


@dataclass(frozen=True)
class HelperCheckOutcome:
    ok: bool
    status: str
    reason: str
    arch: str = "x86_64"
    llm_busy: bool = False
    llm_priority: str = "normal"
    llm_queued: int = 0
    authenticated: bool = False
    details: dict[str, Any] | None = None


def _parse_u64(val: Any) -> int:
    if isinstance(val, bool):
        raise ValueError("Boolean is not a valid u64 operand.")
    if isinstance(val, int):
        n = val
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            raise ValueError("Empty operand.")
        n = int(s, 0)
    else:
        raise ValueError(f"Unsupported operand type: {type(val).__name__}")
    if n < 0 or n > 0xFFFFFFFFFFFFFFFF:
        raise ValueError(f"u64 value out of range (0..0xFFFFFFFFFFFFFFFF): {n:#x}")
    return n


def normalize_priority(label: Any) -> str:
    norm = str(label or "normal").strip().lower()
    return norm if norm in PRIORITY_WEIGHTS else "normal"


def _priority_rank(label: Any) -> int:
    return PRIORITY_WEIGHTS.get(normalize_priority(label), 2)


def sign_http_request(secret: bytes, method: str, path: str, body: bytes = b"") -> dict[str, str]:
    ts = str(int(time.time()))
    nonce = secrets.token_hex(12)
    kid = lan_auth_transport.key_fingerprint(secret)
    bhash = hashlib.sha256(body).hexdigest()
    msg = f"{kid}:{ts}:{nonce}:{method.upper()}:{path}:{bhash}".encode("utf-8")
    sig = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return {
        "X-Garlic-KeyId": kid,
        "X-Garlic-Ts": ts,
        "X-Garlic-Nonce": nonce,
        "X-Garlic-Auth": sig,
    }


def verify_http_request(
    secret: bytes,
    headers: Any,
    method: str,
    path: str,
    body: bytes = b"",
    *,
    replay_cache: NonceReplayCache | None = None,
    enforce_replay_cache: bool = True,
) -> bool:
    kid = str(headers.get("X-Garlic-KeyId") or "").strip()
    ts_raw = str(headers.get("X-Garlic-Ts") or "").strip()
    nonce = str(headers.get("X-Garlic-Nonce") or "").strip()
    sig = str(headers.get("X-Garlic-Auth") or "").strip()
    if not (kid and ts_raw and nonce and sig) or len(nonce) < 12 or len(nonce) > 128:
        return False
    if not hmac.compare_digest(kid, lan_auth_transport.key_fingerprint(secret)):
        return False
    try:
        ts = int(ts_raw)
    except ValueError:
        return False
    now_s = int(time.time())
    if abs(now_s - ts) > AUTH_SKEW_SECONDS:
        return False
    bhash = hashlib.sha256(body).hexdigest()
    msg = f"{kid}:{ts}:{nonce}:{method.upper()}:{path}:{bhash}".encode("utf-8")
    expected = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    if enforce_replay_cache:
        cache = replay_cache if replay_cache is not None else _DEFAULT_HTTP_NONCE_CACHE
        if not cache.check_and_record(kid, nonce, now=float(now_s)):
            return False
    return True


def eval_x86_check(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object.")
    op = str(payload.get("op") or "").strip().lower()
    a = _parse_u64(payload.get("a"))
    b = _parse_u64(payload.get("b", 0))

    if op == "add_u64":
        raw = a + b
        carry = 1 if raw > 0xFFFFFFFFFFFFFFFF else 0
        res = raw & 0xFFFFFFFFFFFFFFFF
    elif op == "sub_u64":
        borrow = 1 if a < b else 0
        res = (a - b) & 0xFFFFFFFFFFFFFFFF
        carry = borrow
    elif op == "and_u64":
        res, carry = a & b, 0
    elif op == "or_u64":
        res, carry = a | b, 0
    elif op == "xor_u64":
        res, carry = a ^ b, 0
    else:
        raise ValueError(
            f"Unsupported x86-64 op {op!r}; expected add_u64, sub_u64, and_u64, or_u64, or xor_u64."
        )

    return {
        "ok": True,
        "arch": "x86_64",
        "op": op,
        "a_hex": f"0x{a:016X}",
        "b_hex": f"0x{b:016X}",
        "result_hex": f"0x{res:016X}",
        "carry_or_borrow": carry,
        "note": "x86-64 result only; use --on x360 for 32-bit PPC CR0/carry or --on ps3 for 64-bit PPU / Cell SPU.",
    }


def make_helper_handler(
    llm_busy_fn: Callable[[], bool] | None = None,
    llm_priority_fn: Callable[[], str] | None = None,
    llm_queued_fn: Callable[[], int] | None = None,
    *,
    auth_secret: bytes | None = None,
) -> type[BaseHTTPRequestHandler]:
    busy_cb = llm_busy_fn or (lambda: False)
    prio_cb = llm_priority_fn or (lambda: "normal")
    queued_cb = llm_queued_fn or (lambda: 0)
    local_nonce_cache = NonceReplayCache()

    class Ps4HelperHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def _check_gates(self) -> bool:
            ks = lan_auth_transport.check_dual_killswitch()
            if ks:
                self._send_json(503, {"ok": False, "status": "Not assessed", "error": ks})
                return False
            peer_ip = str(self.client_address[0] if self.client_address else "")
            if not _is_private_or_loopback_host(peer_ip):
                self._send_json(403, {"ok": False, "error": "Private LAN / loopback peers only."})
                return False
            return True

        def _authorize(self, method: str, path: str, body: bytes = b"") -> bool:
            if auth_secret is None:
                return True
            if not verify_http_request(
                auth_secret,
                self.headers,
                method,
                path,
                body,
                replay_cache=local_nonce_cache,
            ):
                self._send_json(401, {"ok": False, "error": "Unauthorized: fresh X-Garlic-Auth signature required."})
                return False
            return True

        def do_GET(self) -> None:
            if not self._check_gates():
                return
            path = self.path.split("?", 1)[0]
            if not self._authorize("GET", path, b""):
                return
            if path == "/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "arch": "x86_64",
                        "authenticated": auth_secret is not None,
                        "llm_busy": bool(busy_cb()),
                        "llm_priority": normalize_priority(prio_cb()),
                        "llm_queued": max(0, int(queued_cb())),
                    },
                )
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            if not self._check_gates():
                return
            path = self.path.split("?", 1)[0]
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length."})
                return
            if length < 0 or length > MAX_BODY_BYTES:
                self._send_json(413, {"ok": False, "error": "Payload too large."})
                return
            body = self.rfile.read(length) if length > 0 else b"{}"
            if not self._authorize("POST", path, body):
                return
            if path != "/x86-check":
                self._send_json(404, {"ok": False, "error": "Not found"})
                return
            try:
                parsed = json.loads(body.decode("utf-8"))
                out = eval_x86_check(parsed)
                self._send_json(200, out)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})

    return Ps4HelperHandler


def start_helper_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_HELPER_PORT,
    llm_busy_fn: Callable[[], bool] | None = None,
    llm_priority_fn: Callable[[], str] | None = None,
    llm_queued_fn: Callable[[], int] | None = None,
    *,
    auth_key: str | bytes | None = None,
    require_auth_on_lan: bool = True,
) -> ThreadingHTTPServer:
    secret: bytes | None = None
    if auth_key:
        secret = lan_auth_transport.resolve_app_secret(auth_key)
    elif require_auth_on_lan and host not in ("127.0.0.1", "localhost", "::1"):
        secret = lan_auth_transport.resolve_app_secret()

    server = ThreadingHTTPServer(
        (host, int(port)),
        make_helper_handler(llm_busy_fn, llm_priority_fn, llm_queued_fn, auth_secret=secret),
    )
    server.daemon_threads = True
    return server


def start_secure_helper_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_SECURE_HELPER_PORT,
    *,
    auth_key: str | bytes | None = None,
    llm_busy_fn: Callable[[], bool] | None = None,
    llm_priority_fn: Callable[[], str] | None = None,
    llm_queued_fn: Callable[[], int] | None = None,
    upload_dir: str | None = None,
) -> lan_auth_transport.AuthenticatedLanServer:
    secret = lan_auth_transport.resolve_app_secret(auth_key)
    busy_cb = llm_busy_fn or (lambda: False)
    prio_cb = llm_priority_fn or (lambda: "normal")
    queued_cb = llm_queued_fn or (lambda: 0)

    def _dispatch(req: dict[str, Any]) -> dict[str, Any]:
        ks = lan_auth_transport.check_dual_killswitch()
        if ks:
            return {"ok": False, "status": "Not assessed", "error": ks}
        op = str(req.get("op") or "health").strip().lower()
        if op == "health":
            return {
                "ok": True,
                "arch": "x86_64",
                "transport": "GLK1_MUTUAL_AUTH_AEAD",
                "llm_busy": bool(busy_cb()),
                "llm_priority": normalize_priority(prio_cb()),
                "llm_queued": max(0, int(queued_cb())),
            }
        if op == "x86_check":
            return eval_x86_check(req.get("payload") or req)
        return {"ok": False, "error": f"Unknown GLK1 helper op {op!r}"}

    srv = lan_auth_transport.AuthenticatedLanServer(
        host=host, port=port, secret=secret, handler_fn=_dispatch, upload_dir=upload_dir
    )
    srv.start()
    return srv


def run_helper_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_HELPER_PORT,
    llm_busy_fn: Callable[[], bool] | None = None,
    llm_priority_fn: Callable[[], str] | None = None,
    llm_queued_fn: Callable[[], int] | None = None,
) -> None:
    server = start_helper_server(
        host=host,
        port=port,
        llm_busy_fn=llm_busy_fn,
        llm_priority_fn=llm_priority_fn,
        llm_queued_fn=llm_queued_fn,
    )
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()


def _is_private_or_loopback_host(host: str) -> bool:
    cleaned = (host or "").strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(addr.is_private or addr.is_loopback)


def check_ps4_helper_or_not_assessed(
    helper_url: str,
    *,
    timeout_seconds: float = 2.0,
    yield_to_llm: bool = True,
    llm_yield_threshold: str = "normal",
    helper_priority: str = "low",
    auth_key: str | bytes | None = None,
    opener: Callable[..., Any] | None = None,
) -> HelperCheckOutcome:
    ks = lan_auth_transport.check_dual_killswitch()
    if ks:
        return HelperCheckOutcome(ok=False, status="Not assessed", reason=ks)
    raw_url = (helper_url or "").strip().rstrip("/")
    if not raw_url:
        return HelperCheckOutcome(ok=False, status="Not assessed", reason="PS4 helper URL not configured.")

    parsed = urllib.parse.urlsplit(raw_url if "://" in raw_url else f"http://{raw_url}")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return HelperCheckOutcome(ok=False, status="Not assessed", reason=f"Invalid PS4 helper URL: {helper_url!r}")
    if not _is_private_or_loopback_host(parsed.hostname):
        return HelperCheckOutcome(
            ok=False,
            status="Not assessed",
            reason=f"Refused non-LAN host {parsed.hostname!r} for PS4 helper.",
        )

    headers = {"Accept": "application/json"}
    signed = False
    try:
        secret = lan_auth_transport.resolve_app_secret(auth_key)
        headers.update(sign_http_request(secret, "GET", "/health", b""))
        signed = True
    except ValueError:
        pass

    health_url = f"{parsed.scheme}://{parsed.netloc}/health"
    req = urllib.request.Request(health_url, headers=headers, method="GET")
    open_fn = opener or _LAN_OPENER.open

    try:
        with open_fn(req, timeout=float(timeout_seconds)) as resp:
            payload = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return HelperCheckOutcome(
            ok=False,
            status="Not assessed",
            reason=f"PS4 helper unreachable ({type(exc).__name__}: {exc}).",
        )

    if not isinstance(payload, dict) or not payload.get("ok"):
        return HelperCheckOutcome(
            ok=False,
            status="Not assessed",
            reason="PS4 helper returned unhealthy/unexpected /health payload.",
            details=payload if isinstance(payload, dict) else None,
        )

    llm_busy = bool(payload.get("llm_busy", False))
    llm_prio = normalize_priority(payload.get("llm_priority", "normal"))
    llm_queued = max(0, int(payload.get("llm_queued", 0) or 0))
    arch = str(payload.get("arch") or "x86_64")

    if yield_to_llm:
        effective_llm_rank = _priority_rank(llm_prio) if (llm_busy or llm_queued > 0) else 0
        threshold_rank = _priority_rank(llm_yield_threshold)
        helper_rank = _priority_rank(helper_priority)

        if llm_busy and effective_llm_rank >= max(threshold_rank, helper_rank):
            return HelperCheckOutcome(
                ok=False,
                status="Not assessed",
                reason=f"PS4 Garlic LLM is busy with an active {llm_prio}-priority job; yielding helper check as Not assessed.",
                arch=arch,
                llm_busy=True,
                llm_priority=llm_prio,
                llm_queued=llm_queued,
                authenticated=signed,
                details=payload,
            )

        if llm_queued > 0 and _priority_rank(llm_prio) > helper_rank:
            return HelperCheckOutcome(
                ok=False,
                status="Not assessed",
                reason=f"PS4 Garlic LLM is busy with {llm_queued} queued {llm_prio}-priority job(s); yielding as Not assessed.",
                arch=arch,
                llm_busy=llm_busy,
                llm_priority=llm_prio,
                llm_queued=llm_queued,
                authenticated=signed,
                details=payload,
            )

    return HelperCheckOutcome(
        ok=True,
        status="ok",
        reason="PS4 helper reachable, authenticated, and clear of higher-priority LLM work.",
        arch=arch,
        llm_busy=llm_busy,
        llm_priority=llm_prio,
        llm_queued=llm_queued,
        authenticated=signed,
        details=payload,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Priority-aware, mutually-authenticated PS4 helper server.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    srv = sub.add_parser("serve")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=DEFAULT_HELPER_PORT)
    args = parser.parse_args(argv)
    run_helper_server(host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
