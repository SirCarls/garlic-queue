"""Drop-in garlic-queue module: Hardened PS3 webMAN MOD / multiMAN FTP (:21) Deployer & :80 Probe.

Pure Python standard library — satisfies the full garlic_queue/modules.py + MCP contract.
Hard safety & deployment guardrails:
1. Private RFC 1918 / loopback IPv4 only (blocks public IPs, link-local, hostnames).
2. Strict PS3 port guard: defaults to port 21 (webMAN MOD / multiMAN); blocks PS4 GoldHEN
   :2121 and PC relay GLK1 :8083 to prevent cross-console mix-ups.
3. Flash-write protection: hard-blocks /dev_flash, /dev_flash2, /dev_flash3, /dev_blind,
   /dev_rewrite, /dev_bdvd, symlinks, and '..' traversal.
4. Binary magic & filename verification BEFORE opening any socket:
   - PS3 .pkg MUST start with b"\\x7fPKG" (rejects PS4 b"\\x7fCNT").
   - PS3 .self/.sprx/EBOOT.BIN MUST start with b"SCE\\x00" (or b"\\x7fELF" for dev fself).
   - Enforces [A-Za-z0-9._-] filenames so webMAN /install.ps3 & XMB Package Manager never choke.
5. 1 MiB streaming SHA-256 (zero OOM on multi-GB files), per-console-IP 1-stream lock,
   short atomic temp file -> 64-bit LIST-first (+ SIZE fallback) verify -> DELE -> RENAME.
6. PS3-only webMAN MOD (:80) + Oracle (:8080) probe using a no-proxy, no-redirect opener
   that properly handles HTTP 401/403/404 responses (never misreporting a live webMAN as offline).
7. Master Killswitch check before connect AND mid-stream, dry-run by default, full try/except
   with secret scrubbing.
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
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

NAME = "ps3_ftp_deploy"
ABOUT = "Hardened PS3 webMAN/multiMAN FTP (:21) deployer & PS3-only :80/:8080 probe."
REQUEST_WORD = "PS3FTPDEPLOY"
_TOOL_DEPLOY = "ps3_ftp_deploy"
_TOOL_PROBE = "ps3_webman_probe"

PS3_PKG_MAGIC = b"\x7fPKG"
PS4_PKG_MAGIC = b"\x7fCNT"
PS3_SELF_MAGIC = b"SCE\x00"
ELF_MAGIC = b"\x7fELF"

DEFAULT_PORT = 21
DEFAULT_REMOTE_DIR = "/dev_hdd0/packages"
DEFAULT_TIMEOUT_S = 600.0
CHUNK_BYTES = 262144
STREAM_HASH_CHUNK = 1024 * 1024

ALLOWED_DIRS = ("/dev_hdd0/packages", "/dev_hdd0/tmp", "/dev_hdd0/game/")
BLOCKED_DIRS = ("/dev_flash", "/dev_flash2", "/dev_flash3", "/dev_blind", "/dev_rewrite", "/dev_bdvd")
CROSS_CONSOLE_PORTS: dict[int, str] = {
    2121: "PS4 GoldHEN FTP (:2121) — PS3 webMAN MOD uses port 21",
    8083: "PC-to-PC GLK1 relay (:8083) — PS3 expects FTP port 21",
}
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_TITLE_ID_RE = re.compile(r"^[A-Z0-9]{9}$")
_SECRET_RE = re.compile(r"(?i)(password|passwd|pass|api[_-]?key|x-api-key|token|secret)\s*[:=]\s*[^\s,;\"'}]+")
_DOS_LIST_RE = re.compile(
    r"^\d{2}[-/]\d{2}[-/]\d{2,4}\s+\d{1,2}:\d{2}(?:[AP]M)?\s+(?P<size>\d+)\s+(?P<name>.+?)\s*$",
    re.IGNORECASE,
)

_LOCKS_GUARD = threading.Lock()
_HOST_LOCKS: dict[str, threading.Lock] = {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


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


def killswitch_active(settings: Any = None, flag_dir: Path | None = None) -> bool:
    for key in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(key, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    dirs: list[Path] = [Path.cwd()]
    if flag_dir is not None:
        dirs.insert(0, Path(flag_dir))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        dirs.insert(0, Path(home))
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            dirs.insert(0, Path(str(dp)))
    for d in dirs:
        for flag in ("SUITE_OFF.flag", "MASTER_OFF", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (d / flag).exists():
                    return True
            except OSError:
                continue
    return False


def validate_ps3_lan_ip(host: Any) -> str:
    if not isinstance(host, str) or not host.strip():
        raise ValueError("PS3 host must be a non-empty IPv4 string.")
    ip = ipaddress.IPv4Address(host.strip())
    if ip.is_link_local or not (ip.is_private or ip.is_loopback):
        raise ValueError(f"Refusing non-private-LAN PS3 host: {host!r}")
    return str(ip)


def validate_ps3_remote_dir(remote_dir: Any) -> str:
    if not isinstance(remote_dir, str) or not remote_dir.strip():
        raise ValueError("remote_dir must be a non-empty string.")
    if any(ch in remote_dir for ch in ("\x00", "\r", "\n")):
        raise ValueError("Control characters are forbidden in remote_dir.")
    raw = remote_dir.strip().replace("\\", "/")
    if not raw.startswith("/") or ".." in raw.split("/"):
        raise ValueError(f"Unsafe remote_dir (must be absolute without '..'): {remote_dir!r}")
    norm = posixpath.normpath(raw)
    low = norm.lower()
    for bad in BLOCKED_DIRS:
        if low == bad or low.startswith(bad + "/"):
            raise ValueError(f"Refusing write to protected PS3 flash/optical path: {norm!r}")
    if not any(norm == a.rstrip("/") or norm.startswith(a) for a in ALLOWED_DIRS):
        raise ValueError(f"remote_dir {norm!r} outside allowlist {ALLOWED_DIRS}.")
    if norm.startswith("/dev_hdd0/game/"):
        parts = [p for p in norm.split("/") if p]
        if len(parts) < 3 or not _TITLE_ID_RE.fullmatch(parts[2]):
            raise ValueError(f"Invalid PS3 Title ID segment under /dev_hdd0/game/: {norm!r}")
    return norm


def _streaming_inspect(file_path: str | Path, kind: str) -> dict[str, Any]:
    raw_p = Path(file_path).expanduser()
    if raw_p.is_symlink():
        raise ValueError(f"Refusing symlink payload: {raw_p.name}")
    p = raw_p.resolve()
    if not p.is_file():
        raise FileNotFoundError(f"PS3 payload not found: {p.name}")
    size = p.stat().st_size
    if size < 16 and kind != "text":
        raise ValueError(f"Payload too small ({size} bytes): {p.name}")
    if size <= 0:
        raise ValueError(f"Payload is empty (0 bytes): {p.name}")
    if not _SAFE_NAME_RE.fullmatch(p.name):
        raise ValueError(f"Unsafe PS3 FTP filename {p.name!r}; use [A-Za-z0-9._-] only.")

    h = hashlib.sha256()
    with p.open("rb") as fh:
        head = fh.read(16)
        h.update(head)
        while True:
            buf = fh.read(STREAM_HASH_CHUNK)
            if not buf:
                break
            h.update(buf)

    if kind == "pkg":
        if head[:4] == PS4_PKG_MAGIC:
            raise ValueError(f"{p.name} is a PS4 .pkg (\\x7fCNT), not a PS3 .pkg (\\x7fPKG).")
        if head[:4] != PS3_PKG_MAGIC:
            raise ValueError(f"{p.name} missing PS3 \\x7fPKG magic (got {head[:4].hex().upper()}).")
    elif kind == "self":
        if head[:4] not in (PS3_SELF_MAGIC, ELF_MAGIC):
            raise ValueError(f"{p.name} missing PS3 SCE\\x00 or \\x7fELF magic.")
    elif kind == "text":
        if size > 64 * 1024:
            raise ValueError("Text config exceeds 64 KiB cap.")
    else:
        raise ValueError(f"Unsupported payload_kind={kind!r}")

    return {"path": str(p), "name": p.name, "size": size, "sha256": h.hexdigest(), "kind": kind}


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


def safe_ps3_ftp_deploy(
    request: Any,
    *,
    ftp_factory: Callable[[], Any] = ftplib.FTP,
) -> dict[str, Any]:
    """Crash-proof try/except PS3 FTP preflight & confirmed single-stream deployer."""
    if not isinstance(request, dict):
        return {
            "ok": False,
            "target": "ps3",
            "dry_run": True,
            "error_type": "MalformedRequest",
            "error": f"Expected dict request, got {type(request).__name__}.",
        }

    confirmed = bool(request.get("confirmed", False))
    try:
        if killswitch_active():
            raise PermissionError("Master Killswitch active.")
        host = validate_ps3_lan_ip(request.get("host", ""))
        port = int(request.get("port", DEFAULT_PORT))
        if port in CROSS_CONSOLE_PORTS:
            raise ValueError(f"Blocked cross-console port {port}: {CROSS_CONSOLE_PORTS[port]}")
        if not (1 <= port <= 65535):
            raise ValueError(f"Invalid port: {port}")

        rdir = validate_ps3_remote_dir(request.get("remote_dir", DEFAULT_REMOTE_DIR))
        kind = str(request.get("payload_kind", "pkg")).strip().lower()
        local_path = request.get("local_path", "")
        if not isinstance(local_path, (str, Path)) or not str(local_path).strip():
            raise ValueError("local_path must be a non-empty path.")
        info = _streaming_inspect(local_path, kind)

        remote_name = str(request.get("remote_filename", info["name"])).strip()
        if not _SAFE_NAME_RE.fullmatch(remote_name):
            raise ValueError(f"Unsafe remote_filename {remote_name!r}; use [A-Za-z0-9._-] only.")
        remote_final = posixpath.join(rdir, remote_name)
        tmp_name = f"_gq_{hashlib.sha256(remote_name.encode('utf-8')).hexdigest()[:8]}.tmp"

        user = str(request.get("username", "anonymous") or "anonymous")
        password = str(request.get("password", "") or "")
        timeout_s = float(request.get("timeout_s", DEFAULT_TIMEOUT_S))
        if not (1.0 <= timeout_s <= 1800.0):
            raise ValueError("timeout_s must be within 1..1800 seconds.")

        install_url = f"http://{host}/install.ps3{remote_final}" if kind == "pkg" else ""

        if not confirmed:
            return {
                "ok": True,
                "target": "ps3",
                "status": "dry_run_ok",
                "dry_run": True,
                "host": host,
                "port": port,
                "remote_path": remote_final,
                "size_bytes": info["size"],
                "sha256": info["sha256"],
                "webman_install_url": install_url,
                "note": "Dry-run only. Pass confirmed=True to transmit over PS3 FTP :21.",
            }

        with _host_lock(host):
            ftp = ftp_factory()
            try:
                ftp.connect(host, port, timeout=timeout_s)
                ftp.login(user, password)
                if hasattr(ftp, "set_pasv"):
                    ftp.set_pasv(True)
                _ensure_dirs(ftp, rdir)

                sent = 0
                next_poll = 2 * 1024 * 1024

                def _poll(chunk: bytes) -> None:
                    nonlocal sent, next_poll
                    sent += len(chunk)
                    if sent >= next_poll:
                        next_poll = sent + 2 * 1024 * 1024
                        if killswitch_active():
                            raise InterruptedError("Master Killswitch triggered mid-transfer.")

                try:
                    with Path(info["path"]).open("rb") as fh:
                        ftp.storbinary(f"STOR {tmp_name}", fh, blocksize=CHUNK_BYTES, callback=_poll)
                except BaseException:
                    try:
                        ftp.delete(tmp_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    raise

                # 64-bit LIST first, then SIZE fallback
                remote_size: int | None = None
                lines: list[str] = []
                try:
                    ftp.retrlines("LIST", lines.append)
                    remote_size = _parse_list_size(lines, tmp_name)
                except (*ftplib.all_errors, OSError):
                    remote_size = None
                if remote_size is None:
                    try:
                        sz = ftp.size(tmp_name)
                        if sz is not None:
                            remote_size = int(sz)
                    except (*ftplib.all_errors, OSError, ValueError, TypeError):
                        remote_size = None

                if remote_size != info["size"]:
                    try:
                        ftp.delete(tmp_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    return {
                        "ok": False,
                        "target": "ps3",
                        "dry_run": False,
                        "error_type": "VerifyMismatch",
                        "error": f"Remote size mismatch (expected {info['size']}, got {remote_size}); deleted temp.",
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
            "target": "ps3",
            "status": "deployed",
            "dry_run": False,
            "host": host,
            "port": port,
            "remote_path": remote_final,
            "bytes_verified": info["size"],
            "sha256": info["sha256"],
            "webman_install_url": install_url,
        }
    except (*ftplib.all_errors, socket.timeout, OSError, PermissionError, InterruptedError, ValueError, TypeError) as exc:
        return {
            "ok": False,
            "target": "ps3",
            "dry_run": not confirmed,
            "error_type": type(exc).__name__,
            "error": _scrub(exc),
        }


def probe_ps3_console(
    host: str,
    *,
    oracle_port: int = 8080,
    webman_port: int = 80,
    api_key: str = "",
    target: str = "ps3",
    timeout_s: float = 2.0,
    opener: Any = None,
) -> dict[str, Any]:
    """Probe PS3 Oracle (:8080 /health) and fall back to PS3-only webMAN (:80) with no-proxy opener."""
    if str(target).lower().strip() != "ps3":
        return {"ok": False, "target": str(target), "error": "webMAN MOD port-80 probing is strictly PS3-only."}
    try:
        ip = validate_ps3_lan_ip(host)
    except ValueError as exc:
        return {"ok": False, "target": "ps3", "error": _scrub(exc)}

    http_open = opener.open if opener is not None else _LAN_OPENER.open
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    try:
        req = urllib.request.Request(f"http://{ip}:{int(oracle_port)}/health", headers=headers, method="GET")
        with http_open(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read(8192).decode("utf-8"))
        return {
            "ok": True,
            "target": "ps3",
            "host": ip,
            "state": "online",
            "oracle_port": int(oracle_port),
            "webman_checked": False,
            "health": data,
            "hardware_status": "assessed",
        }
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return {
                "ok": True,
                "target": "ps3",
                "host": ip,
                "state": "wrong-key",
                "oracle_port": int(oracle_port),
                "webman_checked": False,
                "hardware_status": "Not assessed",
            }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        pass

    webman_up = False
    try:
        req_wm = urllib.request.Request(f"http://{ip}:{int(webman_port)}/", method="HEAD")
        with http_open(req_wm, timeout=timeout_s) as resp:
            webman_up = 200 <= int(getattr(resp, "status", 200)) < 500
    except urllib.error.HTTPError as exc:
        webman_up = 200 <= int(exc.code) < 500
    except (urllib.error.URLError, TimeoutError, OSError):
        webman_up = False

    if webman_up:
        return {
            "ok": True,
            "target": "ps3",
            "host": ip,
            "state": "app_closed_webman_up",
            "oracle_port": int(oracle_port),
            "webman_checked": True,
            "note": "PS3 is powered on (webMAN MOD :80 up), but PS3 Oracle app is not open.",
            "hardware_status": "Not assessed",
        }
    return {
        "ok": True,
        "target": "ps3",
        "host": ip,
        "state": "offline",
        "oracle_port": int(oracle_port),
        "webman_checked": True,
        "note": "PS3 unreachable; mark jobs 'Not assessed' for selective replay.",
        "hardware_status": "Not assessed",
    }


class Ps3FtpDeployHelper:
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
            "Hardened PS3 webMAN MOD / multiMAN FTP (:21) deployer (\\x7fPKG magic, flash blocks, "
            "64-bit LIST verify, atomic rename) and PS3-only :80/:8080 probe."
        )

    def prompt(self) -> str:
        return (
            f"Use `{REQUEST_WORD}: {{\"action\":\"deploy\",\"host\":\"192.168.x.x\",\"local_path\":\"...\",\"confirmed\":false}}` "
            f"or `{{\"action\":\"probe\",\"host\":\"192.168.x.x\"}}` for PS3 FTP & webMAN checks."
        )

    def run(self, arg: str, budget_chars: int = 2000) -> str:
        if self.uses >= self.max_uses:
            return json.dumps({"ok": False, "target": "ps3", "error": "Helper call limit reached."})
        self.uses += 1
        try:
            payload = json.loads(arg.strip())
        except json.JSONDecodeError as exc:
            return json.dumps({"ok": False, "target": "ps3", "error": f"Invalid JSON: {exc}"})
        if not isinstance(payload, dict):
            return json.dumps({"ok": False, "target": "ps3", "error": "Expected JSON object."})
        act = str(payload.get("action", "deploy")).strip().lower()
        res = probe_ps3_console(str(payload.get("host", ""))) if act == "probe" else safe_ps3_ftp_deploy(payload)
        return json.dumps(res, separators=(",", ":"))[: max(64, int(budget_chars))]


def _solve_line(req: str) -> str:
    try:
        payload = json.loads(req.strip())
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON: {exc}") from None
    if not isinstance(payload, dict):
        raise ValueError("Expected JSON object.")
    act = str(payload.get("action", "deploy")).strip().lower()
    res = probe_ps3_console(str(payload.get("host", ""))) if act == "probe" else safe_ps3_ftp_deploy(payload)
    return json.dumps(res, separators=(",", ":"))


def check(settings: Any = None) -> str | None:
    return "Master Killswitch engaged." if killswitch_active(settings) else None


def helper(settings: Any = None) -> Any:
    if killswitch_active(settings):
        return None
    from garlic_queue.modules import Helper

    return Helper(
        REQUEST_WORD,
        _solve_line,
        f"`{REQUEST_WORD}: {{\"action\":\"deploy|probe\",\"host\":\"192.168.x.x\",\"local_path\":\"...\",\"confirmed\":false}}` validates/deploys PS3 FTP or probes webMAN",
        rounds=3,
    )


TOOLS: list[dict[str, Any]] = [
    {
        "name": _TOOL_DEPLOY,
        "description": "Dry-run or execute hardened PS3 webMAN/multiMAN FTP (:21) deployment with flash & magic guards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "local_path": {"type": "string"},
                "remote_dir": {"type": "string", "default": DEFAULT_REMOTE_DIR},
                "payload_kind": {"type": "string", "enum": ["pkg", "self", "text"], "default": "pkg"},
                "confirmed": {"type": "boolean", "default": False},
            },
            "required": ["host", "local_path"],
        },
    },
    {
        "name": _TOOL_PROBE,
        "description": "Probe PS3 Oracle (:8080 /health) and PS3-only webMAN MOD (:80) to distinguish online vs XMB vs offline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "oracle_port": {"type": "integer", "default": 8080},
                "webman_port": {"type": "integer", "default": 80},
            },
            "required": ["host"],
        },
    },
]


def call(tool_name: Any, args: Any) -> dict[str, Any]:
    if killswitch_active():
        return {"ok": False, "target": "ps3", "error": "Master Killswitch engaged."}
    if tool_name == _TOOL_DEPLOY:
        return safe_ps3_ftp_deploy(args)
    if tool_name == _TOOL_PROBE:
        if not isinstance(args, dict):
            return {"ok": False, "target": "ps3", "error": "Expected dict arguments."}
        return probe_ps3_console(
            str(args.get("host", "")),
            oracle_port=int(args.get("oracle_port", 8080)),
            webman_port=int(args.get("webman_port", 80)),
            api_key=str(args.get("api_key", "")),
        )
    return {"ok": False, "target": "ps3", "error": f"Unknown tool: {tool_name!r}"}
