"""Drop-in garlic-queue module: Hardened PS4 GoldHEN FTP (:2121) 12-Point Audit & Safe Deployer.

Pure Python standard library — satisfies the full garlic_queue/modules.py + MCP contract.
Hard safety & deployment guardrails:
1. Private RFC 1918 / loopback IPv4 only.
2. Strict GoldHEN FTP port :2121 (blocks :21, :8080, :8082, :8083, :8091 cross-console/HTTP ports).
3. Binary magic check BEFORE socket open:
   - .pkg MUST be b"\\x7fCNT" (strictly rejects PS3 b"\\x7fPKG").
   - Track A models MUST start with PMQ5/PMT5/PMTP.
4. Reserved stock Title ID block (PSAI00001..29 / GARLIC* stock IDs blocked; GRLCCST01 / GRLO00001 isolated).
5. /data/pkg and /data/garlic_custom/models allowlist; hard-blocks /system, /system_ex, /update, /dev_flash*, /dev_hdd0.
6. 2x PKG + 10 GiB PS4 HDD headroom check when free_hdd_gib is supplied.
7. Per-console-IP 1-stream lock, 600s+ timeout, short atomic temp file -> 64-bit LIST-first
   verify (safe for >4 GiB PKGs where GoldHEN SIZE wraps 32-bit!) -> DELE -> RENAME.
8. Dry-run by default, Master Killswitch polled mid-stream, full try/except + secret scrubbing.
"""
from __future__ import annotations

import ftplib
import hashlib
import ipaddress
import json
import os
import posixpath
import re
import socket
import threading
from pathlib import Path
from typing import Any, Callable

NAME = "ps4_ftp_deploy"
ABOUT = "Hardened PS4 GoldHEN FTP (:2121) audit & 64-bit LIST-verified single-stream deployer."
REQUEST_WORD = "PS4FTPDEPLOY"
_TOOL_NAME = "ps4_ftp_safe_deploy"

PS4_PKG_MAGIC = b"\x7fCNT"
PS3_PKG_MAGIC = b"\x7fPKG"
VALID_MODEL_MAGICS = (b"PMQ5", b"PMT5", b"PMTP")
DEFAULT_PORT = 2121
DEFAULT_TIMEOUT_S = 600.0
DEFAULT_OS_HEADROOM_GIB = 10.0
CHUNK_BYTES = 262144

CROSS_CONSOLE_PORTS: dict[int, str] = {
    21: "PS3 webMAN MOD / Xbox 360 FTP (:21) — PS4 GoldHEN FTP uses port 2121",
    8080: "PS4 Garlic LLM API (:8080) — not an FTP port",
    8082: "PS4 Oracle HTTP (:8082) — not an FTP port",
    8083: "PC-to-PC GLK1 relay (:8083) — direct PS4 push uses GoldHEN FTP :2121",
    8091: "Host LAN Bridge (:8091) — not an FTP port",
}

RESERVED_TITLE_IDS = frozenset({
    "PSAI00001", "PSAI00002", "PSAI00003", "PSAI00009", "PSAI00027", "PSAI00029",
    "GARLIC009", "GARLIC027", "GARLIC927", "GRLC00009", "GRLC00027", "GRLC92700",
})

FORBIDDEN_REMOTE_PREFIXES = (
    "/system", "/system_ex", "/update", "/dev_flash", "/dev_blind",
    "/dev_rewrite", "/preinst", "/dev_hdd0", "flash:", "nand:",
)
ALLOWED_PKG_PREFIXES = ("/data/pkg",)
ALLOWED_MODEL_PREFIXES = ("/data/garlic_custom/models", "/data/garlic/models")

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SECRET_RE = re.compile(r"(?i)(password|passwd|pass|api[_-]?key|x-api-key|token|secret)\s*[:=]\s*[^\s,;\"'}]+")
_DOS_LIST_RE = re.compile(
    r"^\d{2}[-/]\d{2}[-/]\d{2,4}\s+\d{1,2}:\d{2}(?:[AP]M)?\s+(?P<size>\d+)\s+(?P<name>.+?)\s*$",
    re.IGNORECASE,
)

_LOCKS_GUARD = threading.Lock()
_HOST_LOCKS: dict[str, threading.Lock] = {}


def _host_lock(host: str) -> threading.Lock:
    key = host.strip().lower()
    with _LOCKS_GUARD:
        lk = _HOST_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _HOST_LOCKS[key] = lk
        return lk


def _scrub(msg: Any) -> str:
    return _SECRET_RE.sub(r"\1=<REDACTED>", " ".join(str(msg if msg is not None else "").split()))[:260]


def is_killswitch_engaged(settings: Any = None, suite_root: Path | None = None) -> bool:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    roots: list[Path] = [Path.cwd()]
    if suite_root is not None:
        roots.insert(0, Path(suite_root))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.insert(0, Path(home))
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.insert(0, Path(str(dp)))
    for root in roots:
        for flag in ("SUITE_OFF.flag", "MASTER_OFF", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / flag).exists():
                    return True
            except OSError:
                continue
    return False


def validate_ps4_lan_ip(host: Any) -> str:
    if not isinstance(host, str) or not host.strip():
        raise ValueError("PS4 host must be a non-empty IPv4 string.")
    ip = ipaddress.IPv4Address(host.strip())
    if ip.is_link_local or not (ip.is_private or ip.is_loopback):
        raise ValueError(f"Refusing non-private-LAN PS4 host: {host!r}")
    return str(ip)


def _parse_list_size(lines: list[str], target_name: str) -> int | None:
    want = target_name.strip().lower()
    for raw in lines:
        if not isinstance(raw, str):
            continue
        line = raw.strip()
        if not line:
            continue
        m = _DOS_LIST_RE.match(line)
        if m and m.group("name").strip().lower() == want:
            return int(m.group("size"))
        parts = line.split(None, 8)
        if len(parts) >= 9 and parts[4].isdigit() and parts[8].strip().lower() == want:
            return int(parts[4])
        toks = line.split()
        if len(toks) >= 5 and toks[4].isdigit() and toks[-1].strip().lower() == want:
            return int(toks[4])
    return None


def _ensure_dirs(ftp: Any, remote_dir: str) -> None:
    try:
        ftp.cwd(remote_dir)
        return
    except ftplib.error_perm:
        pass
    try:
        ftp.cwd("/")
    except ftplib.error_perm:
        pass
    cur = ""
    for seg in [s for s in remote_dir.split("/") if s]:
        cur = f"{cur}/{seg}"
        try:
            ftp.cwd(cur)
            continue
        except ftplib.error_perm:
            pass
        try:
            ftp.mkd(cur)
        except ftplib.error_perm:
            try:
                ftp.mkd(seg)
            except ftplib.error_perm:
                pass
        try:
            ftp.cwd(cur)
        except ftplib.error_perm:
            ftp.cwd(seg)


def safe_execute_ps4_ftp_push(
    request: Any,
    *,
    ftp_factory: Callable[[], Any] = ftplib.FTP,
) -> dict[str, Any]:
    """Audit and optionally push a validated PS4 .pkg or Track A model via GoldHEN FTP :2121."""
    if not isinstance(request, dict):
        return {"ok": False, "target": "ps4", "dry_run": True, "error": f"Expected dict request, got {type(request).__name__}."}

    confirmed = bool(request.get("confirmed", False))
    try:
        if is_killswitch_engaged():
            raise PermissionError("Master Killswitch active.")

        host = validate_ps4_lan_ip(request.get("host", ""))
        port = int(request.get("port", DEFAULT_PORT))
        if port in CROSS_CONSOLE_PORTS:
            raise ValueError(f"Blocked cross-console/HTTP port {port}: {CROSS_CONSOLE_PORTS[port]}")
        if not (1 <= port <= 65535):
            raise ValueError(f"Invalid port: {port}")

        title_id = str(request.get("title_id", "") or "").strip().upper()
        if title_id and title_id in RESERVED_TITLE_IDS:
            raise ValueError(f"Blocked reserved stock Title ID {title_id}; use isolated GRLCCST01 or GRLO00001.")

        kind = str(request.get("artifact_kind", "pkg")).strip().lower()
        if kind not in ("pkg", "model"):
            raise ValueError(f"artifact_kind must be 'pkg' or 'model', got {kind!r}")

        raw_dir = str(request.get("remote_dir", "/data/pkg" if kind == "pkg" else "/data/garlic_custom/models")).strip()
        if any(ch in raw_dir for ch in ("\x00", "\r", "\n")):
            raise ValueError("Control characters are forbidden in remote_dir.")
        slashed = raw_dir.replace("\\", "/")
        if not slashed.startswith("/") or ".." in slashed.split("/"):
            raise ValueError(f"Unsafe remote_dir: {raw_dir!r}")
        rdir = posixpath.normpath(slashed)
        low_dir = rdir.lower()
        for bad in FORBIDDEN_REMOTE_PREFIXES:
            b = bad.lower().rstrip("/")
            if low_dir == b or low_dir.startswith(b + "/"):
                raise ValueError(f"Blocked protected PS4 path: {rdir!r}")
        allowed = ALLOWED_PKG_PREFIXES if kind == "pkg" else ALLOWED_MODEL_PREFIXES
        if not any(rdir == a or rdir.startswith(a + "/") for a in allowed):
            raise ValueError(f"remote_dir {rdir!r} outside allowlist {allowed}.")

        local_path = request.get("local_path", "")
        if not isinstance(local_path, (str, Path)) or not str(local_path).strip():
            raise ValueError("local_path must be a non-empty path.")
        raw_p = Path(local_path).expanduser()
        if raw_p.is_symlink():
            raise ValueError(f"Refusing symlink artifact: {raw_p.name}")
        p = raw_p.resolve()
        if not p.is_file():
            raise FileNotFoundError(f"PS4 artifact not found: {p.name}")
        size = p.stat().st_size
        if size < 16:
            raise ValueError(f"PS4 artifact too small ({size} bytes): {p.name}")

        with p.open("rb") as fh:
            head = fh.read(16)
        if kind == "pkg":
            if head[:4] == PS3_PKG_MAGIC:
                raise ValueError(f"{p.name} is a PS3 .pkg (\\x7fPKG), not a PS4 .pkg (\\x7fCNT).")
            if head[:4] != PS4_PKG_MAGIC:
                raise ValueError(f"{p.name} missing PS4 \\x7fCNT magic (got {head[:4].hex().upper()}).")
        else:
            if not any(head.startswith(m) for m in VALID_MODEL_MAGICS):
                raise ValueError(f"{p.name} missing Track A model magic (PMQ5/PMT5/PMTP).")

        remote_name = str(request.get("remote_filename", p.name)).strip()
        if not _SAFE_NAME_RE.fullmatch(remote_name):
            raise ValueError(f"Unsafe remote_filename {remote_name!r}; use [A-Za-z0-9._-] only.")

        free_hdd_gib = request.get("free_hdd_gib")
        if free_hdd_gib is not None:
            need_gib = (2.0 * size / (1024 ** 3)) + DEFAULT_OS_HEADROOM_GIB if kind == "pkg" else (size / (1024 ** 3)) + 2.0
            if float(free_hdd_gib) < need_gib:
                raise ValueError(
                    f"Insufficient PS4 HDD space ({float(free_hdd_gib):.1f} GiB free; need >= {need_gib:.1f} GiB)."
                )

        remote_final = posixpath.join(rdir, remote_name)
        tmp_name = f"_gq_{hashlib.sha256(remote_name.encode('utf-8')).hexdigest()[:8]}.tmp"
        timeout_s = float(request.get("timeout_s", DEFAULT_TIMEOUT_S))
        if not (1.0 <= timeout_s <= 3600.0):
            raise ValueError("timeout_s must be within 1..3600 seconds.")

        if not confirmed:
            return {
                "ok": True,
                "target": "ps4",
                "status": "dry_run_ok",
                "dry_run": True,
                "host": host,
                "port": port,
                "remote_path": remote_final,
                "size_bytes": size,
                "note": "Dry-run only. Pass confirmed=True to transmit over GoldHEN FTP :2121.",
            }

        user = str(request.get("username", "anonymous") or "anonymous")
        password = str(request.get("password", "") or "")

        with _host_lock(host):
            ftp = ftp_factory()
            try:
                ftp.connect(host, port, timeout=timeout_s)
                ftp.login(user, password)
                if hasattr(ftp, "set_pasv"):
                    ftp.set_pasv(True)
                _ensure_dirs(ftp, rdir)

                sent = 0
                next_poll = 4 * 1024 * 1024

                def _poll(chunk: bytes) -> None:
                    nonlocal sent, next_poll
                    sent += len(chunk)
                    if sent >= next_poll:
                        next_poll = sent + 4 * 1024 * 1024
                        if is_killswitch_engaged():
                            raise InterruptedError("Master Killswitch triggered mid-transfer.")

                try:
                    with p.open("rb") as fh:
                        ftp.storbinary(f"STOR {tmp_name}", fh, blocksize=CHUNK_BYTES, callback=_poll)
                except BaseException:
                    try:
                        ftp.delete(tmp_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    raise

                # Strictly 64-bit LIST first (GoldHEN SIZE wraps >4 GiB to 32 bits!)
                remote_size: int | None = None
                lines: list[str] = []
                try:
                    ftp.retrlines("LIST", lines.append)
                    remote_size = _parse_list_size(lines, tmp_name)
                except (*ftplib.all_errors, OSError):
                    remote_size = None
                if remote_size is None and size < (1 << 32):
                    try:
                        sz = ftp.size(tmp_name)
                        if sz is not None:
                            remote_size = int(sz)
                    except (*ftplib.all_errors, OSError, ValueError, TypeError):
                        remote_size = None

                if remote_size != size:
                    try:
                        ftp.delete(tmp_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    return {
                        "ok": False,
                        "target": "ps4",
                        "dry_run": False,
                        "error_type": "VerifyMismatch",
                        "error": f"Remote 64-bit size mismatch (expected {size}, got {remote_size}); deleted temp.",
                    }

                try:
                    ftp.delete(remote_name)
                except (*ftplib.all_errors, OSError):
                    pass
                ftp.rename(tmp_name, remote_name)
            finally:
                try:
                    ftp.quit()
                except (*ftplib.all_errors, OSError, AttributeError):
                    try:
                        ftp.close()
                    except (*ftplib.all_errors, OSError, AttributeError):
                        pass

        return {
            "ok": True,
            "target": "ps4",
            "status": "deployed",
            "dry_run": False,
            "host": host,
            "port": port,
            "remote_path": remote_final,
            "bytes_verified": size,
        }
    except (*ftplib.all_errors, socket.timeout, OSError, PermissionError, InterruptedError, ValueError, TypeError) as exc:
        return {
            "ok": False,
            "target": "ps4",
            "dry_run": not confirmed,
            "error_type": type(exc).__name__,
            "error": _scrub(exc),
        }


class Ps4FtpDeployHelper:
    """garlic-queue drop-in helper contract wrapper."""

    word = REQUEST_WORD
    rounds = 3
    request_max = 800
    result_max = 4000

    def __init__(self, max_uses: int = 8) -> None:
        self.uses = 0
        self.max_uses = max_uses

    def describe(self) -> str:
        return (
            "Hardened PS4 GoldHEN FTP (:2121) deployer with \\x7fCNT magic, Title ID isolation, "
            "2x HDD headroom, and >4 GiB 64-bit LIST verification."
        )

    def prompt(self) -> str:
        return (
            f"Use `{REQUEST_WORD}: {{\"host\":\"192.168.x.x\",\"local_path\":\"...\",\"confirmed\":false}}` "
            "to audit or push PS4 .pkg or Track A model files via GoldHEN FTP :2121."
        )

    def run(self, arg: str, budget_chars: int = 2000) -> str:
        if self.uses >= self.max_uses:
            return json.dumps({"ok": False, "target": "ps4", "error": "Helper call limit reached."})
        self.uses += 1
        try:
            payload = json.loads(arg.strip())
        except json.JSONDecodeError as exc:
            return json.dumps({"ok": False, "target": "ps4", "error": f"Invalid JSON: {exc}"})
        return json.dumps(safe_execute_ps4_ftp_push(payload), separators=(",", ":"))[: max(64, int(budget_chars))]


def _solve_line(req: str) -> str:
    try:
        payload = json.loads(req.strip())
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON: {exc}") from None
    return json.dumps(safe_execute_ps4_ftp_push(payload), separators=(",", ":"))


def check(settings: Any = None) -> str | None:
    return "Master Killswitch engaged." if is_killswitch_engaged(settings) else None


def helper(settings: Any = None) -> Any:
    if is_killswitch_engaged(settings):
        return None
    from garlic_queue.modules import Helper

    return Helper(
        REQUEST_WORD,
        _solve_line,
        f"`{REQUEST_WORD}: {{\"host\":\"192.168.x.x\",\"local_path\":\"...\",\"confirmed\":false}}` audits/deploys PS4 GoldHEN FTP :2121",
        rounds=3,
    )


TOOLS: list[dict[str, Any]] = [
    {
        "name": _TOOL_NAME,
        "description": "Audit or execute hardened PS4 GoldHEN FTP (:2121) deployment with 64-bit LIST verification.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "local_path": {"type": "string"},
                "artifact_kind": {"type": "string", "enum": ["pkg", "model"], "default": "pkg"},
                "remote_dir": {"type": "string", "default": "/data/pkg"},
                "title_id": {"type": "string"},
                "free_hdd_gib": {"type": "number"},
                "confirmed": {"type": "boolean", "default": False},
            },
            "required": ["host", "local_path"],
        },
    }
]


def call(tool_name: Any, args: Any) -> dict[str, Any]:
    if is_killswitch_engaged():
        return {"ok": False, "target": "ps4", "error": "Master Killswitch engaged."}
    if tool_name == _TOOL_NAME:
        return safe_execute_ps4_ftp_push(args)
    return {"ok": False, "target": "ps4", "error": f"Unknown tool: {tool_name!r}"}
