"""Unified Native Network Oracle Client across ALL Ethernet Consoles & PC (v5.0).

Speaks BOTH native wire protocols cleanly over private LAN (RFC 1918 / loopback only):
  1. Native PowerPC Big-Endian Consoles (`x360` :8080/:8093 & `ps3` :8080/:8094 — `oracle_common.h`):
     - `GET /ops`, `POST /exec`, `POST /exec-bin` (160B BE), `POST /exec-mem` (416B X360 only), `POST /sweep`
  2. Portable C99 / PC Native Oracles (`pc_x86` :8083, `ps4` :8082, `ps5` :8084, `ps2` :8085,
     `wiiu` :8086, `switch` :8087, `dreamcast` :8088, `n64` :8090, `xbox` :8092):
     - `GET /health`, `GET /ops`, `POST /exec`, `POST /batch`
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import struct
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.port_registry import CONSOLE_DEFAULT_PORTS

NATIVE_PPC_REC = struct.Struct(">IIIIQ4Q4QII64s")
assert NATIVE_PPC_REC.size == 160
NATIVE_MEM_SCRATCH = 256
NATIVE_MEM_REC_SIZE = NATIVE_PPC_REC.size + NATIVE_MEM_SCRATCH
PPC_NATIVE_TARGETS = frozenset({"x360", "ps3"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> Any:
        return None


def _default_lan_opener(req: urllib.request.Request, timeout: float = 5.0) -> Any:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    return opener.open(req, timeout=timeout)


def validate_private_lan_ip(host: str) -> str:
    h = (host or "").strip()
    try:
        ip = ipaddress.ip_address(h)
    except ValueError as exc:
        raise ValueError(f"Oracle host must be a raw private IPv4 address (no hostnames): {host!r}") from exc
    if not (ip.is_private or ip.is_loopback or ip.is_link_local):
        raise ValueError(f"Blocked non-private LAN oracle host: {host!r}")
    return str(ip)


def pack_ppc_exec_bin_record(
    op_index: int,
    *,
    cr: int = 0,
    fpscr: int = 0,
    vscr: int = 0,
    xer: int = 0,
    gprs: tuple[int, int, int, int] = (0, 0, 0, 0),
    fprs: tuple[int, int, int, int] = (0, 0, 0, 0),
    mem_flags: int = 0,
    vrs: bytes = b"\x00" * 64,
) -> bytes:
    if len(vrs) != 64:
        raise ValueError(f"vrs must be exactly 64 bytes (4x16B), got {len(vrs)}")
    return NATIVE_PPC_REC.pack(
        op_index & 0xFFFFFFFF, cr & 0xFFFFFFFF, fpscr & 0xFFFFFFFF, vscr & 0xFFFFFFFF,
        xer & 0xFFFFFFFFFFFFFFFF,
        gprs[0] & 0xFFFFFFFFFFFFFFFF, gprs[1] & 0xFFFFFFFFFFFFFFFF, gprs[2] & 0xFFFFFFFFFFFFFFFF, gprs[3] & 0xFFFFFFFFFFFFFFFF,
        fprs[0] & 0xFFFFFFFFFFFFFFFF, fprs[1] & 0xFFFFFFFFFFFFFFFF, fprs[2] & 0xFFFFFFFFFFFFFFFF, fprs[3] & 0xFFFFFFFFFFFFFFFF,
        0, mem_flags & 0xFFFFFFFF, vrs,
    )


def unpack_ppc_exec_bin_record(blob: bytes) -> dict[str, Any]:
    if len(blob) != 160:
        raise ValueError(f"Expected 160-byte record, got {len(blob)}")
    u = NATIVE_PPC_REC.unpack(blob)
    return {
        "status": u[0], "cr": f"0x{u[1]:08X}", "fpscr": f"0x{u[2]:08X}", "vscr": f"0x{u[3]:08X}",
        "xer": f"0x{u[4]:016X}", "rd": f"0x{u[5]:016X}", "ra": f"0x{u[6]:016X}", "rb": f"0x{u[7]:016X}",
        "rc": f"0x{u[8]:016X}", "fd": f"0x{u[9]:016X}", "fa": f"0x{u[10]:016X}", "fb": f"0x{u[11]:016X}",
        "fc": f"0x{u[12]:016X}", "word": f"0x{u[13]:08X}", "scratch_crc32": f"0x{u[14]:08X}", "vrs_hex": u[15].hex(),
    }


@dataclass(frozen=True)
class OracleEndpoint:
    target: str
    host: str
    port: int
    api_key: str = ""


class NativeNetworkOracleHub:
    def __init__(self, suite_root: str | Path = ".", *, opener: Any | None = None) -> None:
        self.root = Path(suite_root).resolve()
        self.killswitch = MasterKillSwitch(self.root)
        self._opener = opener or _default_lan_opener

    @staticmethod
    def default_port_for(target: str) -> int:
        t = target.strip().lower()
        if t in ("pc", "pc_x86"):
            return 8083
        if t == "ps4":
            return 8082
        return int(CONSOLE_DEFAULT_PORTS.get(t, 8080))

    @staticmethod
    def _headers(api_key: str, content_type: str = "application/json") -> dict[str, str]:
        h = {"Accept": "application/json"}
        if content_type:
            h["Content-Type"] = content_type
        if api_key:
            h["X-API-Key"] = api_key
        return h

    def probe_health(self, ep: OracleEndpoint, *, timeout_sec: float = 2.5) -> dict[str, Any]:
        self.killswitch.assert_running()
        host = validate_private_lan_ip(ep.host)
        target = ep.target.strip().lower()
        path = "/ops" if target in PPC_NATIVE_TARGETS else "/health"
        url = f"http://{host}:{int(ep.port)}{path}"
        req = urllib.request.Request(url, headers=self._headers(ep.api_key, ""), method="GET")
        try:
            with self._opener(req, timeout=timeout_sec) as r:
                data = json.loads(r.read(65536).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "target": target, "host": host, "port": int(ep.port), "hardware_status": "Not assessed", "error": f"{type(exc).__name__}: {exc}"}
        reported = str(data.get("target", "")).strip().lower()
        if reported and reported != target and not (target in ("pc", "pc_x86") and reported in ("pc", "pc_x86")):
            return {"ok": False, "target": target, "reported_target": reported, "hardware_status": "Not assessed", "error": f"silicon_mismatch:requested_{target}_got_{reported}"}
        busy = bool(data.get("busy", False))
        return {"ok": True, "target": target, "host": host, "port": int(ep.port), "busy": busy, "hardware_status": "Not assessed" if busy else "assessed", "info": data}

    def exec_json(self, ep: OracleEndpoint, payload: dict[str, Any], *, timeout_sec: float = 5.0) -> dict[str, Any]:
        self.killswitch.assert_running()
        host = validate_private_lan_ip(ep.host)
        target = ep.target.strip().lower()
        url = f"http://{host}:{int(ep.port)}/exec"
        body = json.dumps(payload).encode("utf-8")
        if len(body) > 16384:
            raise ValueError("Oracle /exec payload exceeds 16 KiB safety limit")
        req = urllib.request.Request(url, data=body, headers=self._headers(ep.api_key), method="POST")
        try:
            with self._opener(req, timeout=timeout_sec) as r:
                out = json.loads(r.read(65536).decode("utf-8"))
            return {"ok": True, "target": target, "host": host, "port": int(ep.port), "hardware_status": "assessed" if out.get("ok", True) else "Not assessed", "result": out}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "target": target, "host": host, "port": int(ep.port), "hardware_status": "Not assessed", "error": f"{type(exc).__name__}: {exc}"}

    def exec_ppc_binary_batch(self, ep: OracleEndpoint, records: list[bytes], *, with_mem_scratch: bool = False, timeout_sec: float = 10.0) -> dict[str, Any]:
        self.killswitch.assert_running()
        target = ep.target.strip().lower()
        if target not in PPC_NATIVE_TARGETS:
            return {"ok": False, "hardware_status": "Not assessed", "error": f"ppc_binary_batch_unsupported_for:{target}"}
        if with_mem_scratch and target != "x360":
            return {"ok": False, "hardware_status": "Not assessed", "error": "exec_mem_is_x360_only"}
        rec_size = NATIVE_MEM_REC_SIZE if with_mem_scratch else NATIVE_PPC_REC.size
        max_batch = 150 if with_mem_scratch else 400
        if not records or len(records) > max_batch:
            return {"ok": False, "hardware_status": "Not assessed", "error": f"batch_count_out_of_range:1..{max_batch}"}
        if any(len(r) != rec_size for r in records):
            return {"ok": False, "hardware_status": "Not assessed", "error": f"each_record_must_be_{rec_size}_bytes"}
        host = validate_private_lan_ip(ep.host)
        endpoint = "/exec-mem" if with_mem_scratch else "/exec-bin"
        url = f"http://{host}:{int(ep.port)}{endpoint}"
        req = urllib.request.Request(url, data=b"".join(records), headers=self._headers(ep.api_key, "application/octet-stream"), method="POST")
        try:
            with self._opener(req, timeout=timeout_sec) as r:
                raw = r.read(max_batch * rec_size + 4096)
            if len(raw) != len(records) * rec_size:
                return {"ok": False, "hardware_status": "Not assessed", "error": f"short_reply:{len(raw)}"}
            decoded = []
            for i in range(len(records)):
                chunk = raw[i * rec_size:(i + 1) * rec_size]
                item = unpack_ppc_exec_bin_record(chunk[:160])
                if with_mem_scratch:
                    item["scratch_hex"] = chunk[160:].hex()
                decoded.append(item)
            return {"ok": True, "target": target, "endpoint": endpoint, "count": len(decoded), "hardware_status": "assessed", "records": decoded}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "target": target, "endpoint": endpoint, "hardware_status": "Not assessed", "error": f"{type(exc).__name__}: {exc}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Native Network Oracle Hub across ALL Ethernet consoles & PC.")
    sub = parser.add_subparsers(dest="cmd")
    p_h = sub.add_parser("health")
    p_h.add_argument("--target", required=True)
    p_h.add_argument("--host", required=True)
    p_h.add_argument("--port", type=int, default=0)
    p_h.add_argument("--key", default="")
    p_e = sub.add_parser("exec")
    p_e.add_argument("--target", required=True)
    p_e.add_argument("--host", required=True)
    p_e.add_argument("--port", type=int, default=0)
    p_e.add_argument("--key", default="")
    p_e.add_argument("--payload", required=True)
    args = parser.parse_args(argv)
    hub = NativeNetworkOracleHub()
    if args.cmd == "health":
        res = hub.probe_health(OracleEndpoint(args.target, args.host, args.port or hub.default_port_for(args.target), args.key))
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "exec":
        res = hub.exec_json(OracleEndpoint(args.target, args.host, args.port or hub.default_port_for(args.target), args.key), json.loads(args.payload))
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    print(json.dumps({"targets": sorted(CONSOLE_DEFAULT_PORTS), "ppc_binary_record_bytes": NATIVE_PPC_REC.size, "x360_mem_record_bytes": NATIVE_MEM_REC_SIZE}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
