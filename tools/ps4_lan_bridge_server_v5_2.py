#!/usr/bin/env python3
"""Host-Side Private-LAN Bridge Server (:8091) for Custom PS4 Garlic-LLM (GRLCCST01 — v5.2).

Provides three unified, zero-secret-on-PS4 services over RFC 1918 LAN:
1. **Oracle Parity Bridge (`GET /oracle/targets`, `POST /oracle/exec`):**
   - Exposes all configured hardware oracles (`x360`, `ps3`, `pc`, `ps4`, `ps2`, extended)
     so PS4 Garlic-LLM sees consoles identically to PC LLMs while keeping all console
     `X-API-Key` secrets strictly on the host PC.
   - Enforces 32-bit Xbox 360 carry/CR0 isolation (`addc`, `adde`, `subfc`, `subfe`,
     `addic`, `addic.`, `subfic`, `addme`, `addze`, `subfme`, `subfze`, and `.` record
     forms): NEVER silently substitutes 64-bit PS3 for `--on x360`; stamps offline/busy
     consoles honestly as `"Not assessed"`.
   - Preserves 100% raw-math `ORACLE_EXEC` passthrough when `rigor`, `keep`, `avoid`
     are omitted.
2. **Hardened Offline Wikipedia `.zim` Bridge (`GET /zim/catalog`, `POST /zim/lookup`):**
   - Directly backed by `zim_lookup_hardened.HardenedZimEngine` (thread-safe, bounded <=4
     split-part handles, OpenZIM 5/6.1 `titleOrdered/v1`+`v0`, zstd/lzma/zlib, level-aware
     HTML cleaner, SMB timeout guard, stale-handle recovery, Wikipedia-only for PS4).
   - Caps excerpts to <= 900 chars and scrubs every host/SMB filesystem path.
3. **Resumable LAN HTTP `Range:` Model Server (`GET /models`, `GET /models/<slug>/<file>`):**
   - Lets `--thin-shell` (`~0.65 GiB`) PS4 installs pull 4.5-6.1 GiB converted models
     at 1x disk space with `206 Partial Content` byte-range resume over private LAN.

Security & Safety:
- Dual Master Killswitch (`MASTER_OFF`, `SUITE_OFF.flag`, `GARLIC_MASTER_OFF`, `GARLIC_SUITE_OFF`)
  enforced on every request (HTTP 503 when engaged).
- RFC 1918 / loopback peer IP check (HTTP 403 otherwise).
- Constant-time scoped `Authorization: Bearer <bridge_token>` auth (required on LAN binds).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Callable, Mapping, Sequence
import urllib.parse

try:
    import zim_lookup_hardened as zlh
except ImportError:
    from garlic_queue import zim_lookup_hardened as zlh

DEFAULT_BRIDGE_PORT = 8091
MAX_JSON_BODY = 16 * 1024
MAX_ZIM_EXCERPT_CHARS = 900
MODEL_STREAM_CHUNK = 256 * 1024

MODE_DEPENDENT_CARRY_OPS = frozenset({
    "addc", "adde", "subfc", "subfe", "addic", "subfic",
    "addme", "addze", "subfme", "subfze",
})

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def check_dual_killswitch(extra_roots: tuple[Path, ...] = ()) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots = list(extra_roots) + [Path.cwd()]
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    for root in roots:
        for rel in (
            "MASTER_OFF",
            "SUITE_OFF.flag",
            "GARLIC_MASTER_OFF",
            "data/MASTER_OFF",
            ".garlic_portable/state/SUITE_OFF.flag",
        ):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


def is_private_lan_ip(host: str) -> bool:
    cleaned = (host or "").strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback)


def is_x360_mode_sensitive_op(op_name: str) -> bool:
    op = (op_name or "").strip().lower()
    if not op or op.startswith(("v", "f")):
        return False
    if op.endswith("."):
        return True
    base = op[:-1] if op.endswith("o") and op[:-1] in MODE_DEPENDENT_CARRY_OPS else op
    return base in MODE_DEPENDENT_CARRY_OPS


@dataclass(frozen=True)
class OracleTarget:
    target_id: str
    arch: str
    url: str = ""
    api_key_env: str = ""
    enabled: bool = True
    online: bool = False


class Ps4LanBridgeState:
    """Thread-safe coordinator for Oracle Parity, Hardened Wikipedia ZIMs, and Model Pulls."""

    def __init__(
        self,
        *,
        models_dir: Path | str | None = None,
        zim_paths: Sequence[str | Path] = (),
        bridge_token: str = "",
        oracles: Mapping[str, OracleTarget] | None = None,
        oracle_executor: Callable[[OracleTarget, dict[str, Any]], dict[str, Any]] | None = None,
        zim_lookup_fn: Callable[[str, str], dict[str, Any] | None] | None = None,
        extra_killswitch_roots: tuple[Path, ...] = (),
    ) -> None:
        self.models_dir = Path(models_dir).expanduser().resolve() if models_dir else None
        self.bridge_token = (bridge_token or "").strip()
        self.oracles: dict[str, OracleTarget] = dict(oracles or {})
        self.oracle_executor = oracle_executor
        self.zim_engine: zlh.HardenedZimEngine | None = None
        if zim_lookup_fn is not None:
            self.zim_lookup_fn = zim_lookup_fn
        elif zim_paths:
            self.zim_engine = zlh.HardenedZimEngine(
                zim_paths,
                max_excerpt_chars=MAX_ZIM_EXCERPT_CHARS,
                wikipedia_only=True,
            )
            self.zim_lookup_fn = lambda topic, lang: self.zim_engine.lookup(topic, lang=lang)
        else:
            self.zim_lookup_fn = None
        self.extra_killswitch_roots = extra_killswitch_roots
        self._lock = threading.Lock()

    def close(self) -> None:
        if self.zim_engine is not None:
            self.zim_engine.close()

    def public_oracle_targets(self) -> list[dict[str, Any]]:
        return [
            {
                "target": tid,
                "arch": tgt.arch,
                "enabled": tgt.enabled,
                "online": tgt.online,
                "keys_host_only": True,
            }
            for tid, tgt in sorted(self.oracles.items())
        ]

    def public_zim_catalog(self) -> list[dict[str, Any]]:
        """Scrubbed catalog for PS4 — exposes ONLY corpus/lang/date, NEVER host paths."""
        if self.zim_engine is None:
            return []
        return [
            {
                "corpus": e.corpus,
                "lang": e.lang,
                "date_tag": e.date_tag or "undated",
                "is_split": e.is_split,
            }
            for e in self.zim_engine.catalog
            if e.corpus == "wikipedia"
        ]

    def route_oracle_exec(self, payload: dict[str, Any]) -> dict[str, Any]:
        op = str(payload.get("op") or "").strip().lower()
        if not op:
            return {"ok": False, "status": "invalid", "error": "Missing 'op' field."}
        requested = str(payload.get("on") or payload.get("target") or "").strip().lower()
        is_raw_passthrough = not any(payload.get(k) for k in ("rigor", "keep", "avoid"))
        x360_sensitive = is_x360_mode_sensitive_op(op)

        if not requested:
            if x360_sensitive:
                requested = "x360"
            elif "x360" in self.oracles and self.oracles["x360"].online:
                requested = "x360"
            elif "ps3" in self.oracles and self.oracles["ps3"].online:
                requested = "ps3"
            elif "pc" in self.oracles and self.oracles["pc"].online:
                requested = "pc"
            else:
                requested = "x360"

        if requested == "ps3" and x360_sensitive and not payload.get("allow_ps3_non_authoritative"):
            return {
                "ok": False,
                "status": "Not assessed",
                "hardware_status": "Not assessed",
                "target": "x360",
                "raw_math_passthrough": is_raw_passthrough,
                "reason": (
                    f"PS3 (64-bit mode) is not authoritative for 32-bit CR0/XER[CA] carry of {op!r}; "
                    "run on --on x360 instead."
                ),
            }

        tgt = self.oracles.get(requested)
        if tgt is None or not tgt.enabled or not tgt.online:
            return {
                "ok": False,
                "status": "Not assessed",
                "hardware_status": "Not assessed",
                "target": requested,
                "raw_math_passthrough": is_raw_passthrough,
                "reason": f"Target console {requested!r} is offline or unconfigured; stamped Not assessed.",
            }

        if self.oracle_executor is None:
            return {
                "ok": False,
                "status": "Not assessed",
                "hardware_status": "Not assessed",
                "target": requested,
                "raw_math_passthrough": is_raw_passthrough,
                "reason": "No live host oracle executor attached.",
            }

        res = dict(self.oracle_executor(tgt, payload))
        res.setdefault("ok", True)
        res.setdefault("target", requested)
        res.setdefault("arch", tgt.arch)
        res["raw_math_passthrough"] = is_raw_passthrough
        res["keys_host_only"] = True
        return res

    def lookup_zim(self, topic: str, lang: str = "en", focus: str = "") -> dict[str, Any]:
        q = zlh.clean_title(topic)
        if not q or len(q) > 200 or zlh._SHELL_INJECTION_RE.search(q):
            return {"ok": False, "error": "Invalid Wikipedia lookup topic."}
        clean_lang = (lang or "en").strip().lower()[:3]
        if self.zim_engine is not None and self.zim_lookup_fn is None:
            hit = self.zim_engine.lookup(q, focus=focus, lang=clean_lang, max_chars=MAX_ZIM_EXCERPT_CHARS)
        elif self.zim_engine is not None:
            hit = self.zim_engine.lookup(q, focus=focus, lang=clean_lang, max_chars=MAX_ZIM_EXCERPT_CHARS)
        elif self.zim_lookup_fn is not None:
            hit = self.zim_lookup_fn(q, clean_lang)
        else:
            return {"ok": True, "found": False, "status": "Not assessed", "excerpt": ""}

        if not hit or not hit.get("found", bool(hit.get("excerpt"))):
            return {
                "ok": True,
                "found": False,
                "topic": q,
                "lang": clean_lang,
                "close_titles": list(hit.get("close_titles", [])) if isinstance(hit, dict) else [],
                "excerpt": "",
            }
        excerpt = zlh.scrub_host_paths(str(hit.get("excerpt") or ""))
        if len(excerpt) > MAX_ZIM_EXCERPT_CHARS:
            excerpt = zlh._trim_words(excerpt, MAX_ZIM_EXCERPT_CHARS)
        return {
            "ok": True,
            "found": True,
            "topic": zlh.scrub_host_paths(str(hit.get("topic") or hit.get("title") or q)),
            "lang": str(hit.get("lang") or clean_lang),
            "disambiguation": bool(hit.get("disambiguation", False)),
            "excerpt": excerpt,
        }

    def list_models(self) -> list[dict[str, Any]]:
        if not self.models_dir or not self.models_dir.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for sub in sorted(self.models_dir.iterdir()):
            if not sub.is_dir() or sub.name.startswith("."):
                continue
            files = []
            total = 0
            for f in sorted(sub.iterdir()):
                if f.is_file() and f.suffix.lower() in (".bin", ".idx", ".json"):
                    sz = f.stat().st_size
                    total += sz
                    files.append({"name": f.name, "bytes": sz})
            if files:
                out.append({"slug": sub.name, "total_bytes": total, "files": files})
        return out

    def resolve_model_file(self, slug: str, filename: str) -> Path | None:
        if not self.models_dir or not self.models_dir.is_dir():
            return None
        if not slug or not filename or "/" in slug or "\\" in slug or "/" in filename or "\\" in filename:
            return None
        if slug.startswith(".") or filename.startswith(".") or ".." in slug or ".." in filename:
            return None
        cand = (self.models_dir / slug / filename).resolve()
        try:
            cand.relative_to(self.models_dir.resolve())
        except ValueError:
            return None
        if cand.is_symlink() or not cand.is_file():
            return None
        return cand


def make_bridge_handler(state: Ps4LanBridgeState) -> type[BaseHTTPRequestHandler]:
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict[str, Any]) -> None:
            body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _gate(self, *, require_auth: bool = True) -> bool:
            ks = check_dual_killswitch(state.extra_killswitch_roots)
            if ks:
                self._send_json(503, {"ok": False, "error": "suite_off", "detail": ks})
                return False
            peer_ip = self.client_address[0] if self.client_address else ""
            if not is_private_lan_ip(peer_ip):
                self._send_json(403, {"ok": False, "error": "private_lan_only"})
                return False
            if require_auth and state.bridge_token:
                auth = str(self.headers.get("Authorization") or "").strip()
                expected = f"Bearer {state.bridge_token}"
                if not hmac.compare_digest(auth, expected):
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return False
            return True

        def _read_json(self) -> dict[str, Any] | None:
            try:
                cl = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "invalid_content_length"})
                return None
            if cl <= 0 or cl > MAX_JSON_BODY:
                self._send_json(413 if cl > MAX_JSON_BODY else 400, {"ok": False, "error": "invalid_body_size"})
                return None
            raw = self.rfile.read(cl)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return None
            if not isinstance(data, dict):
                self._send_json(400, {"ok": False, "error": "json_object_required"})
                return None
            return data

        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path == "/health":
                if not self._gate(require_auth=False):
                    return
                self._send_json(200, {
                    "ok": True,
                    "service": "ps4_lan_bridge",
                    "port": DEFAULT_BRIDGE_PORT,
                    "keys_host_only": True,
                    "wikipedia_archives": len(state.public_zim_catalog()),
                })
                return
            if not self._gate(require_auth=True):
                return
            if path == "/oracle/targets":
                self._send_json(200, {"ok": True, "targets": state.public_oracle_targets()})
                return
            if path == "/zim/catalog":
                self._send_json(200, {
                    "ok": True,
                    "wikipedia_only_for_ps4": True,
                    "max_excerpt_chars": MAX_ZIM_EXCERPT_CHARS,
                    "archives": state.public_zim_catalog(),
                })
                return
            if path == "/models":
                self._send_json(200, {"ok": True, "models": state.list_models()})
                return
            if path.startswith("/models/"):
                parts = [urllib.parse.unquote(p) for p in path[len("/models/"):].split("/")]
                if len(parts) != 2:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                fpath = state.resolve_model_file(parts[0], parts[1])
                if fpath is None:
                    self._send_json(404, {"ok": False, "error": "model_file_not_found"})
                    return
                self._serve_range_file(fpath)
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def _serve_range_file(self, fpath: Path) -> None:
            total = fpath.stat().st_size
            rng = str(self.headers.get("Range") or "").strip()
            start, end = 0, total - 1
            status = 200
            if rng:
                m = _RANGE_RE.match(rng)
                if not m:
                    self._send_json(416, {"ok": False, "error": "invalid_range"})
                    return
                s_raw, e_raw = m.group(1), m.group(2)
                if s_raw and e_raw:
                    start, end = int(s_raw), min(int(e_raw), total - 1)
                elif s_raw:
                    start, end = int(s_raw), total - 1
                elif e_raw:
                    suffix = int(e_raw)
                    start, end = max(0, total - suffix), total - 1
                if start < 0 or end < start or start >= total:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                status = 206

            length = (end - start + 1) if total > 0 else 0
            self.send_response(status)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(length))
            self.send_header("Connection", "close")
            self.end_headers()

            rem = length
            with fpath.open("rb") as fh:
                fh.seek(start)
                while rem > 0:
                    if check_dual_killswitch(state.extra_killswitch_roots):
                        return
                    chunk = fh.read(min(MODEL_STREAM_CHUNK, rem))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)

        def do_POST(self) -> None:  # noqa: N802
            if not self._gate(require_auth=True):
                return
            path = urllib.parse.urlsplit(self.path).path
            data = self._read_json()
            if data is None:
                return
            if path == "/oracle/exec":
                res = state.route_oracle_exec(data)
                code = 200 if res.get("ok") or res.get("status") == "Not assessed" else 400
                self._send_json(code, res)
                return
            if path == "/zim/lookup":
                res = state.lookup_zim(
                    str(data.get("topic") or ""),
                    str(data.get("lang") or "en"),
                    str(data.get("focus") or ""),
                )
                self._send_json(200 if res.get("ok") else 400, res)
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

    return BridgeHandler


def create_bridge_server(
    state: Ps4LanBridgeState,
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_BRIDGE_PORT,
) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "::1", "localhost") and not state.bridge_token:
        raise ValueError("LAN binding requires a non-empty bridge_token (fail-closed security).")
    return ThreadingHTTPServer((host, int(port)), make_bridge_handler(state))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Host :8091 Oracle, Hardened ZIM & Resumable Model Bridge for PS4 GRLCCST01.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_BRIDGE_PORT)
    parser.add_argument("--models-dir", default="")
    parser.add_argument("--zim-path", action="append", default=[], help="Local, USB, or SMB Wikipedia .zim path/dir")
    parser.add_argument("--token-env", default="GARLIC_BRIDGE_TOKEN")
    args = parser.parse_args(argv)
    token = os.environ.get(args.token_env, "").strip()
    st = Ps4LanBridgeState(
        models_dir=args.models_dir or None,
        zim_paths=tuple(args.zim_path),
        bridge_token=token,
    )
    srv = create_bridge_server(st, host=args.host, port=args.port)
    print(f"PS4 LAN Bridge listening on http://{args.host}:{srv.server_address[1]}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        st.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
