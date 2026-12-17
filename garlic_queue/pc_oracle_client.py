"""Minimal Safe Client for Local / LAN Host PC Oracle (`--on pc` / `pc_x86`, default 127.0.0.1:8083).

Pure Python standard library — drop-in module for garlic-queue.

Guardrails:
- Loopback (127.0.0.1) by default; private RFC 1918 LAN allowed only with explicit IPv4 check.
- Honors global Master Killswitch (`MASTER_OFF` / `SUITE_OFF.flag` / `GARLIC_MASTER_OFF`).
- Strict bounded response reads (<= 64 KiB) so low-RAM (<= 8 GB DDR4) machines never stall.
- Returns clean `Not assessed` when the host oracle is offline — NEVER silently substitutes
  for `--on x360` (32-bit PPC CR0/XER[CA] + VMX128), `--on ps3` (Cell PPU/SPU), or `ps2`.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import ipaddress
import json
import os
from pathlib import Path
from typing import Any, Mapping
import urllib.error
import urllib.request

try:
    from . import killswitch
except ImportError:  # pragma: no cover
    killswitch = None  # type: ignore[assignment]

DEFAULT_PC_ORACLE_HOST = "127.0.0.1"
DEFAULT_PC_ORACLE_PORT = 8083
MAX_RESPONSE_BYTES = 65536


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _check_killswitch(settings: Any = None) -> str | None:
    if killswitch is not None and hasattr(killswitch, "is_engaged") and killswitch.is_engaged(settings):
        return killswitch.reason(settings) or "Master Killswitch engaged"
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    for rel in ("MASTER_OFF", "SUITE_OFF.flag", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
        if (Path.cwd() / rel).exists():
            return f"Master Killswitch flag present ({rel})"
    return None


def validate_pc_oracle_host(host: str) -> str:
    clean = str(host or DEFAULT_PC_ORACLE_HOST).strip()
    if clean.lower() == "localhost":
        return "127.0.0.1"
    try:
        ip = ipaddress.IPv4Address(clean)
    except ValueError as exc:
        raise ValueError(f"PC oracle host must be a private LAN or loopback IPv4 address, got {host!r}.") from exc
    if not (ip.is_private or ip.is_loopback or ip.is_link_local):
        raise ValueError(f"Refused non-private PC oracle host: {clean}")
    return clean


@dataclass(frozen=True)
class PcOracleResult:
    ok: bool
    status: str
    target: str
    host: str
    port: int
    data: dict[str, Any] | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PcOracleClient:
    """HTTP JSON client for `pc_oracle_min.c` / `local_host_oracle.py` (`--on pc` / `pc_x86`)."""

    def __init__(
        self,
        host: str = DEFAULT_PC_ORACLE_HOST,
        *,
        port: int = DEFAULT_PC_ORACLE_PORT,
        api_key: str = "",
        timeout: float = 5.0,
        opener: Any = None,
    ) -> None:
        self.host = validate_pc_oracle_host(host)
        self.port = int(port)
        if not 1 <= self.port <= 65535:
            raise ValueError(f"Invalid port: {self.port}")
        self.api_key = str(api_key or "").strip()
        self.timeout = float(timeout)
        self._opener = opener or _LOCAL_OPENER

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _headers(self, *, is_json: bool = False) -> dict[str, str]:
        h = {"Accept": "application/json"}
        if is_json:
            h["Content-Type"] = "application/json"
        if self.api_key:
            h["X-API-Key"] = self.api_key
        return h

    def health(self, *, settings: Any = None) -> PcOracleResult:
        ks = _check_killswitch(settings)
        if ks:
            return PcOracleResult(False, "Not assessed", "pc_x86", self.host, self.port, reason=ks)
        req = urllib.request.Request(f"{self.base_url}/health", headers=self._headers(), method="GET")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES)
                body = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
            return PcOracleResult(True, "online", "pc_x86", self.host, self.port, data=body)
        except Exception as exc:  # noqa: BLE001
            return PcOracleResult(
                False,
                "Not assessed",
                "pc_x86",
                self.host,
                self.port,
                reason=f"PC host oracle unreachable at {self.base_url}: {exc}",
            )

    def exec_op(
        self,
        op: str,
        operands: Mapping[str, Any] | None = None,
        *,
        requested_target: str = "pc_x86",
        settings: Any = None,
    ) -> PcOracleResult:
        norm_target = str(requested_target or "pc_x86").strip().lower()
        if norm_target not in ("pc", "pc_x86", "host", "x86", "x86_64"):
            return PcOracleResult(
                False,
                "Not assessed",
                norm_target,
                self.host,
                self.port,
                reason=(
                    f"Refused silent substitution: pc_x86 oracle cannot verify {norm_target!r} hardware semantics "
                    "(use --on x360 for 32-bit PPC/VMX128 or --on ps3 for Cell PPU/SPU)."
                ),
            )
        ks = _check_killswitch(settings)
        if ks:
            return PcOracleResult(False, "Not assessed", "pc_x86", self.host, self.port, reason=ks)

        payload = json.dumps({"op": str(op), "operands": dict(operands or {})}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/exec", data=payload, headers=self._headers(is_json=True), method="POST"
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES)
                body = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
            return PcOracleResult(True, "verified", "pc_x86", self.host, self.port, data=body)
        except Exception as exc:  # noqa: BLE001
            return PcOracleResult(
                False,
                "Not assessed",
                "pc_x86",
                self.host,
                self.port,
                reason=f"PC host oracle offline/error at {self.base_url}/exec: {exc}",
            )
