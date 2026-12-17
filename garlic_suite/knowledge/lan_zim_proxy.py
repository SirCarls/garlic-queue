#!/usr/bin/env python3
r"""Private-LAN Read-Only ZIM Catalog & Lookup Proxy + Unlimited PS4 Sync Manager.

Solves: "Set .zim paths once in garlic-queue and let PS4 (and unlimited PS4s!) see them safely."

Why this beats giving raw SMB passwords to every PS4:
1. Zero SMB credentials or PC drive paths ever leave the host PC (all paths scrubbed).
2. Works identically whether your .zim files sit on a PC SSD, USB drive, or authenticated NAS SMB share.
3. Zero PS4 RAM/OOM risk: the PC decompresses Zstd/XZ clusters, strips HTML chrome, caches by
   (path, mtime_ns, size), and returns compact <=900-char plain-text JSON to unlimited PS4s.
4. Enforces RFC 1918 LAN peer checks, DNS-rebinding Host checks, constant-time Bearer token auth,
   and unified MasterKillSwitch (GARLIC_MASTER_OFF + SUITE_OFF.flag).
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
import re
import secrets
import threading
import urllib.request
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.killswitch import MasterKillSwitch, scrub_bytes
from garlic_suite.core.queue_engine import is_private_or_loopback
from garlic_suite.knowledge.zim_broker import ZimKnowledgeBroker
from garlic_suite.oracles.native_network_oracle import NativeNetworkOracleHub, OracleEndpoint


MAX_PROXY_BODY_BYTES = 8 * 1024
_PATH_SCRUB_RE = re.compile(r"(?:[A-Za-z]:\\|\\\\|/)[^\s\"']*?\.zim(?:[a-z]{2})?", re.IGNORECASE)


def _host_header_safe(host_hdr: str) -> bool:
    h = (host_hdr or "").strip().lower().split(":", 1)[0].strip("[]")
    return is_private_or_loopback(h)


class LanZimProxyServer:
    """Pure-stdlib Private-LAN ZIM catalog & lookup server backing unlimited PS4 Garlic LLM nodes."""

    def __init__(
        self,
        zim_paths: list[str | Path],
        *,
        host: str = "127.0.0.1",
        port: int = 8091,
        api_token: str | None = None,
        suite_root: str | Path | None = None,
        max_excerpt_chars: int = 900,
    ) -> None:
        if not is_private_or_loopback(host):
            raise ValueError(f"LAN ZIM proxy must bind to private LAN or loopback, got {host!r}")
        self.host = host
        self.port = int(port)
        self.max_excerpt_chars = max(200, int(max_excerpt_chars))
        self.killswitch = MasterKillSwitch(suite_root)
        self._token_buf = bytearray((api_token or secrets.token_hex(24)).encode("utf-8"))
        self.broker = ZimKnowledgeBroker(zim_paths, max_excerpt_chars=self.max_excerpt_chars)
        self.broker.scan_zims()
        self._httpd: ThreadingHTTPServer | None = None

    def get_token(self) -> str:
        return self._token_buf.decode("utf-8")

    def _authorized(self, auth_hdr: str) -> bool:
        if not self._token_buf:
            return False
        raw = (auth_hdr or "").strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        return hmac.compare_digest(raw.encode("utf-8"), bytes(self._token_buf))

    def scrubbed_catalog(self) -> list[dict[str, Any]]:
        """Returns ONLY safe logical archive metadata (ZERO PC/NAS filesystem paths or credentials!)."""
        out: list[dict[str, Any]] = []
        for idx, e in enumerate(self.broker.catalog):
            out.append({
                "id": f"{e.corpus}_{e.lang}_{idx}",
                "corpus": e.corpus,
                "lang": e.lang,
                "flavor": e.flavor,
                "date_tag": e.date_tag,
                "is_split_archive": e.is_split_archive,
            })
        return out

    def update_zim_paths(self, new_paths: list[str | Path]) -> dict[str, Any]:
        """Reconfigures .zim directories at runtime (e.g. from garlic-queue GUI) and rescans."""
        self.killswitch.assert_running()
        self.broker.search_paths = [str(p) for p in new_paths]
        scan = self.broker.scan_zims()
        return {"ok": True, "count": scan["count"], "catalog": self.scrubbed_catalog(), "warnings": scan["warnings"]}

    def lookup_excerpt(self, *, topic: str, corpus: str = "wikipedia", lang: str = "en") -> dict[str, Any]:
        self.killswitch.assert_running()
        c = (corpus or "wikipedia").strip().lower()
        if c not in ("wikipedia", "stackoverflow"):
            c = "wikipedia"
        entry = self.broker.pick_best_zim(c, (lang or "en").strip().lower())
        if entry is None:
            return {"ok": False, "found": False, "corpus": c, "lang": lang, "excerpt": ""}
        try:
            hit = self.broker.lookup_cached(entry, topic)
            if not hit or not hit.get("html"):
                return {"ok": True, "found": False, "corpus": c, "lang": entry.lang, "topic": topic, "excerpt": ""}
            compact = self.broker.compact_html(str(hit["html"]), topic, budget_chars=self.max_excerpt_chars)
            return {
                "ok": True,
                "found": True,
                "corpus": c,
                "lang": entry.lang,
                "title": str(hit.get("title") or topic),
                "excerpt": _PATH_SCRUB_RE.sub("<wiki-archive>", compact),
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "found": False, "error": type(exc).__name__}

    def register_oracle_target(self, target: str, host: str, port: int = 0, api_key: str = "") -> dict[str, Any]:
        """Registers a LAN native console/PC oracle behind the host :8091 bridge (PS4 never sees oracle keys!)."""
        t = target.strip().lower()
        p = int(port or self.oracle_hub.default_port_for(t))
        ep = OracleEndpoint(target=t, host=host, port=p, api_key=api_key)
        self._oracle_targets[t] = ep
        return {"ok": True, "target": t, "host": host, "port": p, "key_stored_host_only": bool(api_key)}

    def build_ps4_sync_payload(self, advertise_host: str | None = None, *, include_token: bool = True) -> dict[str, Any]:
        """Builds the scrubbed JSON payload pushed to custom PS4 Garlic LLM nodes (`POST /garlic/zim-config`)."""
        adv = (advertise_host or self.host).strip()
        if not is_private_or_loopback(adv):
            raise ValueError(f"advertise_host must be RFC 1918 private LAN or loopback, got {adv!r}")
        payload: dict[str, Any] = {
            "schema": "garlic-ps4-zim-sync-v1",
            "proxy_base_url": f"http://{adv}:{self.port}",
            "read_only": True,
            "max_excerpt_chars": self.max_excerpt_chars,
            "catalog": self.scrubbed_catalog(),
        }
        if include_token:
            payload["bearer_token"] = self.get_token()
        return payload

    def sync_to_ps4_fleet(
        self,
        ps4_endpoints: list[dict[str, Any]],
        *,
        advertise_host: str | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
        timeout_sec: float = 5.0,
    ) -> dict[str, Any]:
        """Pushes the scrubbed ZIM proxy catalog to unlimited custom PS4 Garlic LLM nodes safely."""
        self.killswitch.assert_running()
        body = json.dumps(self.build_ps4_sync_payload(advertise_host)).encode("utf-8")
        results: list[dict[str, Any]] = []
        for node in ps4_endpoints:
            host = str(node.get("host", "")).strip()
            port = int(node.get("port", 8080))
            nid = str(node.get("node_id") or f"{host}:{port}")
            if not is_private_or_loopback(host):
                results.append({"node_id": nid, "ok": False, "error": f"non_private_lan_blocked:{host}"})
                continue
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            key_env = str(node.get("api_key_env") or "")
            if key_env and os.environ.get(key_env, "").strip():
                headers["Authorization"] = f"Bearer {os.environ[key_env].strip()}"
            url = f"http://{host}:{port}/garlic/zim-config"
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with opener(req, timeout=timeout_sec) as resp:
                    ack = json.loads(resp.read(4096).decode("utf-8", errors="replace") or "{}")
                results.append({"node_id": nid, "ok": True, "endpoint": url, "ack": ack})
            except Exception as exc:  # noqa: BLE001
                results.append({"node_id": nid, "ok": False, "endpoint": url, "error": f"{type(exc).__name__}: {exc}"})
        return {"synced": sum(1 for r in results if r["ok"]), "total": len(results), "results": results}

    def start(self, *, background: bool = False) -> tuple[str, int]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _reply(self, code: int, obj: dict[str, Any]) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _gate(self, *, require_auth: bool) -> bool:
                if not is_private_or_loopback(self.client_address[0]):
                    self._reply(403, {"ok": False, "error": "private_lan_only"})
                    return False
                if not _host_header_safe(self.headers.get("Host", "")):
                    self._reply(403, {"ok": False, "error": "host_header_blocked"})
                    return False
                if outer.killswitch.is_off():
                    self._reply(503, {"ok": False, "error": "master_off_engaged"})
                    return False
                if require_auth and not outer._authorized(self.headers.get("Authorization", "")):
                    self._reply(401, {"ok": False, "error": "unauthorized"})
                    return False
                return True

            def do_GET(self) -> None:
                if self.path == "/health":
                    if not self._gate(require_auth=False):
                        return
                    return self._reply(200, {"ok": True, "service": "garlic_lan_zim_proxy", "archives": len(outer.broker.catalog)})
                if self.path == "/zim/catalog":
                    if not self._gate(require_auth=True):
                        return
                    return self._reply(200, {"ok": True, "catalog": outer.scrubbed_catalog()})
                self._reply(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                if not self._gate(require_auth=True):
                    return
                try:
                    n = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "bad_content_length"})
                if n < 0 or n > MAX_PROXY_BODY_BYTES:
                    return self._reply(413, {"ok": False, "error": "body_too_large"})
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "invalid_json"})
                if self.path == "/zim/lookup":
                    res = outer.lookup_excerpt(
                        topic=str(body.get("topic", "")),
                        corpus=str(body.get("corpus", "wikipedia")),
                        lang=str(body.get("lang", "en")),
                    )
                    return self._reply(200, res)
                self._reply(404, {"ok": False, "error": "not_found"})

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        actual_host, actual_port = self._httpd.server_address
        self.port = actual_port
        self.killswitch.register_shutdown_hook(self.stop)
        if background:
            threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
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
        scrub_bytes(self._token_buf)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Private-LAN ZIM Catalog & Lookup Proxy for PS4 Garlic LLM.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--zim-dir", action="append", default=[])
    parser.add_argument("--catalog-only", action="store_true")
    args = parser.parse_args(argv)
    srv = LanZimProxyServer(args.zim_dir or ["data/zims"], host=args.host, port=args.port)
    if args.catalog_only:
        print(json.dumps({"catalog": srv.scrubbed_catalog()}, indent=2))
        return 0
    print(json.dumps({"listening": f"http://{args.host}:{args.port}", "archives": len(srv.broker.catalog)}))
    srv.start(background=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
