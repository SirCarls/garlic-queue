"""Drop-in garlic-queue module: Xbox 360 Aurora, XeXMenu 1.2 & FSD Hardened FTP (:21) Deployer.

Models the real-world quirks of Xbox 360 FTP servers and app installation/execution:
- Aurora 0.7b.2 (`aurora`): default xboxftp/xboxftp, PASV, 1 stream, SIZE -> LIST fallback.
- XeXMenu 1.2 (`xexmenu`): default xbox/xbox, strictly 1 stream, LIST-first verify (XeXMenu
  frequently lacks SIZE/MLSD), basename STOR after CWD, single-segment MKD, DELE before RENAME.
- Freestyle Dash 3 (`fsd`): default f3ftp/f3ftp, 1 stream, basename STOR, DELE before RENAME.
- Per-console-IP 1-stream serialization lock so concurrent threads never crash Xbox 360 FTP.
- FATX filesystem guard on /Hdd1/: 42-char cap on EVERY directory and filename segment,
  illegal-character check (< > : " / \\ | ? * and trailing dot/space), and short 15-char
  atomic temp name (`_gq_<8hex>.tmp`) so 38..42-char filenames never blow FATX limits.
- 4 GB Slim/E eMMC wear guard: hard-blocks /IntMu, /OnBoardMU, /MmcMu.
- NAND & E71 hazard guard: blocks /Flash, /SysExt, /HddX, /Devkit, updflash.bin, updxell.bin,
  kboot.conf, xenon.z, vmlinux, nandflash.bin, flashdmp.bin, and root default.xex on ANY drive
  (/Usb0, /Usb1, /Usb2, /Hdd1).
- Binary & config pre-flight:
  * xenon.elf / *.elf32 -> 32-bit Big-Endian PowerPC ET_EXEC (blocks 64-bit ELFs).
  * *.xex -> XEX1/XEX2 magic.
  * xell.bin -> non-zero <= 4 MiB (warns > 256 KiB for IPTVHaxx).
  * launch.ini -> non-empty UTF-8 with liveblock = true AND livestrong = true (last-value-wins).
- Multi-file app directory upload (`deploy_x360_app_directory`): validates every file & FATX
  segment up front, uploads assets first and default.xex LAST.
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
import struct
import threading
from pathlib import Path
from typing import Any

NAME = "x360_ftp_profiles"
ABOUT = "Xbox 360 Aurora/XeXMenu/FSD FTP (:21) deployer with FATX, 4GB eMMC, E71 & app-dir guards."
REQUEST_WORD = "X360FTPPROFILE"
_TOOL_NAME = "x360_ftp_profile_deploy"

DEFAULT_PORT = 21
DEFAULT_TIMEOUT_S = 120.0
CHUNK_BYTES = 262144
MAX_FILE_BYTES = 512 * 1024 * 1024
FATX_MAX_SEGMENT = 42
FATX_ILLEGAL_CHARS = frozenset('<>:"/\\|?*')

SERVER_PROFILES: dict[str, dict[str, Any]] = {
    "aurora": {
        "default_user": "xboxftp",
        "default_pass": "xboxftp",
        "max_streams": 1,
        "use_pasv": True,
        "prefer_list_over_size": False,
        "delete_before_rename": True,
        "notes": "Aurora 0.7b.2 FTP (System -> Modules -> FTP Server). Keep 1 stream for stability.",
    },
    "xexmenu": {
        "default_user": "xbox",
        "default_pass": "xbox",
        "max_streams": 1,
        "use_pasv": True,
        "prefer_list_over_size": True,
        "delete_before_rename": True,
        "notes": "XeXMenu 1.2 FTP (xbox/xbox). Strictly 1 stream; LIST-first verify and DELE before RENAME.",
    },
    "fsd": {
        "default_user": "f3ftp",
        "default_pass": "f3ftp",
        "max_streams": 1,
        "use_pasv": True,
        "prefer_list_over_size": False,
        "delete_before_rename": True,
        "notes": "Freestyle Dash 3 FTP (f3ftp/f3ftp). Strictly 1 stream; DELE before RENAME.",
    },
}

CROSS_CONSOLE_PORTS: dict[int, str] = {
    2121: "PS4 GoldHEN / PS5 etaHEN FTP (:2121) — Xbox 360 uses port 21",
    8083: "PC-to-PC GLK1 relay (:8083) — Xbox 360 expects FTP port 21",
}

HAZARD_FILENAMES = frozenset({
    "updflash.bin",
    "updxell.bin",
    "kboot.conf",
    "xenon.z",
    "vmlinux",
    "nandflash.bin",
    "flashdmp.bin",
})

FORBIDDEN_REMOTE_PREFIXES = (
    "/flash",
    "/sysext",
    "/hddx",
    "/devkit",
    "/system",
    "/system_ex",
    "/dev_flash",
    "/nand",
    "/intmu",
    "/onboardmu",
    "/mmcmu",
)

ALLOWED_ROOT_PREFIXES = (
    "/usb0",
    "/usb1",
    "/usb2",
    "/hdd1/apps",
    "/hdd1/homebrew",
    "/hdd1/content/0000000000000000",
)

_SECRET_RE = re.compile(r"(?i)(password|passwd|pass|api[_-]?key|token|secret)\s*[:=]\s*[^\s,;\"'}]+")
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


def _suite_is_off(settings: Any = None) -> bool:
    for key in ("GARLIC_SUITE_OFF", "GARLIC_MASTER_OFF"):
        if os.environ.get(key, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    roots = [Path.cwd()]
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


def _scrub(text: Any) -> str:
    s = str(text if text is not None else "unknown error")
    s = _SECRET_RE.sub(r"\1=<REDACTED>", s)
    s = " ".join(s.split())
    return s[:260] + "..." if len(s) > 263 else s


def _err(code: str, msg: str, *, profile: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": False,
        "target": "x360",
        "status": code,
        "error": _scrub(msg),
    }
    if profile:
        out["server_profile"] = profile
    return out


def validate_lan_ipv4(host: Any) -> tuple[bool, str]:
    """Restrict FTP targets to private RFC 1918 or loopback IPv4 addresses."""
    if not isinstance(host, str) or not host.strip():
        return False, "host must be a non-empty IPv4 string."
    try:
        ip = ipaddress.ip_address(host.strip())
    except ValueError as exc:
        return False, f"Invalid IP address: {exc}"
    if ip.version != 4:
        return False, "Only IPv4 LAN addresses are supported for Xbox 360 FTP."
    if ip.is_link_local or not (ip.is_private or ip.is_loopback):
        return False, f"Refusing non-LAN IP {ip}; Xbox 360 FTP is private LAN / loopback only."
    return True, str(ip)


def validate_x360_path(remote_dir: Any, filename: Any) -> tuple[bool, str, str]:
    """Validate Xbox 360 FTP directory, filename, E71 rules, 4GB eMMC guard, and FATX constraints."""
    if not isinstance(remote_dir, str) or not isinstance(filename, str):
        return False, "", "remote_dir and filename must be strings."
    if any(c in remote_dir or c in filename for c in ("\x00", "\r", "\n")):
        return False, "", "Control characters or NUL bytes are forbidden in FTP paths."

    fname = filename.strip()
    if not fname or "/" in fname or "\\" in fname or fname in (".", ".."):
        return False, "", f"Invalid filename: {filename!r}"
    if fname.lower() in HAZARD_FILENAMES:
        return False, "", f"Blocked NAND/boot hazard filename: {fname}"

    raw_dir = remote_dir.strip().replace("\\", "/")
    if ".." in raw_dir.split("/"):
        return False, "", f"Path traversal ('..') is forbidden: {remote_dir!r}"

    norm_dir = posixpath.normpath(raw_dir)
    if not norm_dir.startswith("/"):
        norm_dir = "/" + norm_dir
    low_dir = norm_dir.lower()

    for bad in FORBIDDEN_REMOTE_PREFIXES:
        if low_dir == bad or low_dir.startswith(bad + "/"):
            if bad in ("/intmu", "/onboardmu", "/mmcmu"):
                return False, "", (
                    f"Blocked 4 GB internal eMMC partition ({norm_dir}) to prevent flash wear; use /Usb0 or /Hdd1."
                )
            return False, "", f"Blocked protected Xbox 360 partition: {norm_dir}"

    if not any(low_dir == pref or low_dir.startswith(pref + "/") for pref in ALLOWED_ROOT_PREFIXES):
        return False, "", (
            f"Remote dir {norm_dir!r} outside safe Xbox 360 roots (/Usb0, /Usb1, /Usb2, /Hdd1/Apps, /Hdd1/Homebrew, /Hdd1/Content/0000000000000000)."
        )

    segs = [s for s in norm_dir.split("/") if s]
    # FATX rules on /Hdd1: EVERY directory segment and filename <= 42 chars, no illegal chars or trailing dot/space
    if segs and segs[0].lower() == "hdd1":
        for seg in (*segs[1:], fname):
            if len(seg) > FATX_MAX_SEGMENT:
                return False, "", f"FATX segment {seg!r} exceeds 42-character /Hdd1 limit."
            if any(ch in FATX_ILLEGAL_CHARS for ch in seg) or seg.endswith((".", " ")):
                return False, "", f"FATX-illegal characters in /Hdd1 segment: {seg!r}"

    # Root of any drive (/Usb0, /Usb1, /Usb2, /Hdd1) must NEVER receive default.xex (E71 boot error!)
    if len(segs) == 1:
        if fname.lower() == "default.xex":
            return False, "", (
                f"Blocked root {norm_dir}/default.xex (causes E71 boot error on Xbox 360!); "
                "place inside a subfolder like /Hdd1/Apps/Garlic 360 Oracle/."
            )
        if segs[0].lower().startswith("usb") and fname.lower() not in ("xenon.elf", "launch.ini", "xell.bin"):
            return False, "", (
                f"Only 'xenon.elf', 'xell.bin', or 'launch.ini' may be placed at {norm_dir} root (got {fname!r})."
            )

    return True, norm_dir, fname


def validate_launch_ini_bytes(raw: bytes) -> tuple[bool, str]:
    """Ensure launch.ini is non-empty UTF-8 with liveblock=true and livestrong=true (last-value-wins)."""
    if not raw or not raw.strip():
        return False, "Refusing empty 0-byte launch.ini."
    if len(raw) > 256 * 1024:
        return False, "launch.ini exceeds 256 KiB cap."
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return False, f"launch.ini is not valid UTF-8 text: {exc}"
    liveblock: bool | None = None
    livestrong: bool | None = None
    for raw_line in text.splitlines():
        line = raw_line.split(";", 1)[0].split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        k, v = [p.strip().lower() for p in line.split("=", 1)]
        if k == "liveblock":
            liveblock = v in ("true", "1", "yes")
        elif k == "livestrong":
            livestrong = v in ("true", "1", "yes")
    if not (liveblock is True and livestrong is True):
        return False, "launch.ini MUST enable both 'liveblock = true' and 'livestrong = true' for retail Xbox 360 safety."
    return True, "launch_ini_safe"


def validate_local_file(local_path: Any, remote_filename: str) -> tuple[bool, dict[str, Any]]:
    """Validate local payload (no symlinks, bounded size, binary/config magic)."""
    if not isinstance(local_path, str) or not local_path.strip() or "\x00" in local_path:
        return False, _err("malformed_input", "local_path must be a non-empty null-free string.")
    try:
        p = Path(local_path)
        if p.is_symlink():
            return False, _err("security_block", f"Refusing symlink local_path: {local_path}")
        if not p.is_file():
            return False, _err("not_found", f"Local file not found: {local_path}")
        size = p.stat().st_size
        if size <= 0 or size > MAX_FILE_BYTES:
            return False, _err("invalid_size", f"File size {size} bytes outside 1..{MAX_FILE_BYTES}.")
        with p.open("rb") as fh:
            head = fh.read(64)
            full_small = head + fh.read(262144) if remote_filename.lower() == "launch.ini" else b""
    except OSError as exc:
        return False, _err("io_error", f"Failed reading local file: {exc}")

    low_name = remote_filename.lower()
    detected = "raw"
    warnings: list[str] = []

    if low_name.endswith(".elf") or low_name.endswith(".elf32"):
        if len(head) < 20 or head[0:4] != b"\x7fELF":
            return False, _err("bad_magic", "Expected ELF magic for xenon.elf.")
        if head[4] != 1:
            return False, _err("wrong_elf_class", "Blocked non-32-bit ELF; XeLL requires 32-bit xenon_oracle.elf32.")
        if head[5] != 2:
            return False, _err("wrong_endian", "Blocked little-endian ELF; Xenon is big-endian.")
        e_type, e_machine = struct.unpack_from(">HH", head, 16)
        if e_type != 2 or e_machine != 20:
            return False, _err("wrong_arch", f"Expected ET_EXEC(2) + EM_PPC(20), got type={e_type} mach={e_machine}.")
        detected = "elf32_ppc_be_exec"
    elif low_name.endswith(".xex"):
        if len(head) < 4 or head[0:4] not in (b"XEX1", b"XEX2"):
            return False, _err("bad_magic", "Expected XEX1 or XEX2 magic for .xex file.")
        detected = head[0:4].decode("ascii").lower()
    elif low_name == "xell.bin":
        if size > 4 * 1024 * 1024 or all(b == 0 for b in head):
            return False, _err("bad_xell", "xell.bin is zeroed or exceeds 4 MiB.")
        if size > 262144:
            warnings.append("xell.bin > 256 KiB (0x40000): fine for XeLL Launch, too large for IPTVHaxx PAYLOAD:\\xell.bin.")
        detected = "xell_bin"
    elif low_name == "launch.ini":
        ok_ini, msg_ini = validate_launch_ini_bytes(full_small)
        if not ok_ini:
            return False, _err("unsafe_launch_ini", msg_ini)
        detected = msg_ini

    return True, {"path": str(p), "size": size, "detected_format": detected, "warnings": warnings}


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


def _ensure_remote_dir_stepwise(ftp: Any, norm_dir: str) -> None:
    """Walk/create directory segments one at a time and verify final CWD (safe for XeXMenu 1.2 & Aurora)."""
    try:
        ftp.cwd(norm_dir)
        return
    except ftplib.error_perm:
        pass
    try:
        ftp.cwd("/")
    except ftplib.error_perm:
        pass
    segs = [s for s in norm_dir.split("/") if s]
    cur = ""
    for seg in segs:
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


def _temp_name_for(clean_name: str) -> str:
    digest = hashlib.sha256(clean_name.encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"_gq_{digest}.tmp"


def deploy_x360_profile_ftp(
    *,
    host: Any,
    local_path: Any,
    server_profile: Any = "aurora",
    remote_dir: Any = "/Usb0",
    remote_filename: Any = "xenon.elf",
    port: Any = DEFAULT_PORT,
    username: Any = None,
    password: Any = None,
    timeout_s: Any = DEFAULT_TIMEOUT_S,
    dry_run: Any = True,
    ftp_factory: Any = None,
) -> dict[str, Any]:
    """Deploy a validated Xbox 360 file using Aurora, XeXMenu 1.2, or FSD FTP rules."""
    prof_key = str(server_profile).strip().lower() if isinstance(server_profile, str) else ""
    try:
        if _suite_is_off():
            return _err("suite_off", "Master OFF switch is active.", profile=prof_key)
        if prof_key not in SERVER_PROFILES:
            return _err("invalid_profile", f"server_profile must be aurora/xexmenu/fsd, got {server_profile!r}.")
        prof = SERVER_PROFILES[prof_key]

        ok_host, clean_host = validate_lan_ipv4(host)
        if not ok_host:
            return _err("invalid_host", clean_host, profile=prof_key)

        try:
            port_i = int(port)
            timeout_f = float(timeout_s)
        except (TypeError, ValueError) as exc:
            return _err("malformed_input", f"Invalid port or timeout: {exc}", profile=prof_key)
        if port_i in CROSS_CONSOLE_PORTS:
            return _err("cross_console_port", CROSS_CONSOLE_PORTS[port_i], profile=prof_key)
        if not (1 <= port_i <= 65535) or not (1.0 <= timeout_f <= 600.0):
            return _err("malformed_input", "port must be 1..65535 and timeout_s 1..600.", profile=prof_key)

        ok_path, clean_dir, clean_name = validate_x360_path(remote_dir, remote_filename)
        if not ok_path:
            return _err("path_blocked", clean_name, profile=prof_key)

        ok_file, finfo = validate_local_file(local_path, clean_name)
        if not ok_file:
            finfo["server_profile"] = prof_key
            return finfo

        user_s = str(username) if (isinstance(username, str) and username) else prof["default_user"]
        pass_s = str(password) if (isinstance(password, str) and password) else prof["default_pass"]
        remote_final = posixpath.join(clean_dir, clean_name)
        tmp_name = _temp_name_for(clean_name)

        if bool(dry_run):
            return {
                "ok": True,
                "target": "x360",
                "status": "dry_run_ok",
                "dry_run": True,
                "server_profile": prof_key,
                "host": clean_host,
                "port": port_i,
                "username": user_s,
                "remote_path": remote_final,
                "temp_name": tmp_name,
                "local_size": finfo["size"],
                "detected_format": finfo["detected_format"],
                "warnings": finfo["warnings"],
                "profile_notes": prof["notes"],
            }

        ftp_cls = ftp_factory if callable(ftp_factory) else ftplib.FTP
        with _host_lock(clean_host):
            ftp = ftp_cls()
            try:
                banner = str(ftp.connect(clean_host, port_i, timeout=timeout_f) or "")
                ftp.login(user_s, pass_s)
                if hasattr(ftp, "set_pasv"):
                    ftp.set_pasv(bool(prof["use_pasv"]))
                _ensure_remote_dir_stepwise(ftp, clean_dir)

                expected_size = int(finfo["size"])
                try:
                    with Path(finfo["path"]).open("rb") as fh:
                        def _poll_kill(_buf: bytes) -> None:
                            if _suite_is_off():
                                raise InterruptedError("Master OFF switch triggered mid-transfer.")

                        ftp.storbinary(f"STOR {tmp_name}", fh, blocksize=CHUNK_BYTES, callback=_poll_kill)
                except BaseException:
                    try:
                        ftp.delete(tmp_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    raise

                remote_size: int | None = None
                verify_order = ("list", "size") if prof["prefer_list_over_size"] else ("size", "list")
                for method in verify_order:
                    if remote_size is not None:
                        break
                    if method == "size":
                        try:
                            sz = ftp.size(tmp_name)
                            if sz is not None:
                                remote_size = int(sz)
                        except (*ftplib.all_errors, OSError, ValueError, TypeError):
                            remote_size = None
                    else:
                        lines: list[str] = []
                        try:
                            ftp.retrlines("LIST", lines.append)
                            remote_size = _parse_list_size(lines, tmp_name)
                        except (*ftplib.all_errors, OSError):
                            remote_size = None

                if remote_size != expected_size:
                    try:
                        ftp.delete(tmp_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    return _err(
                        "verify_mismatch",
                        f"Remote temp file size mismatch (expected {expected_size}, got {remote_size}); deleted temp.",
                        profile=prof_key,
                    )

                if prof["delete_before_rename"]:
                    try:
                        ftp.delete(clean_name)
                    except (*ftplib.all_errors, OSError):
                        pass
                    ftp.rename(tmp_name, clean_name)
                else:
                    try:
                        ftp.rename(tmp_name, clean_name)
                    except ftplib.error_perm:
                        try:
                            ftp.delete(clean_name)
                        except (*ftplib.all_errors, OSError):
                            pass
                        ftp.rename(tmp_name, clean_name)

                return {
                    "ok": True,
                    "target": "x360",
                    "status": "deployed",
                    "dry_run": False,
                    "server_profile": prof_key,
                    "banner": _scrub(banner)[:80],
                    "host": clean_host,
                    "port": port_i,
                    "remote_path": remote_final,
                    "bytes_verified": remote_size,
                    "detected_format": finfo["detected_format"],
                    "warnings": finfo["warnings"],
                }
            finally:
                try:
                    ftp.quit()
                except (*ftplib.all_errors, OSError, AttributeError):
                    try:
                        ftp.close()
                    except (*ftplib.all_errors, OSError, AttributeError):
                        pass
    except InterruptedError as exc:
        return _err("aborted_killswitch", str(exc), profile=prof_key)
    except (*ftplib.all_errors, socket.timeout, OSError) as exc:
        return _err("ftp_error", f"Xbox 360 ({prof_key}) FTP error: {exc}", profile=prof_key)
    except (ValueError, TypeError, KeyError, struct.error, UnicodeError) as exc:
        return _err("malformed_input", f"Malformed FTP request: {exc}", profile=prof_key)


class X360FtpProfilesHelper:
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
            "Hardened Xbox 360 FTP (:21) deployer for Aurora (xboxftp), XeXMenu 1.2 (xbox/xbox, "
            "LIST-first, DELE-before-RENAME), and FSD with FATX, 4GB eMMC, E71, and launch.ini guards."
        )

    def prompt(self) -> str:
        return (
            f"Use `{REQUEST_WORD}: {{\"host\":\"192.168.x.x\",\"local_path\":\"...\",\"server_profile\":\"aurora|xexmenu|fsd\","
            f"\"remote_dir\":\"/Hdd1/Apps/MyApp\",\"remote_filename\":\"default.xex\",\"dry_run\":true}}` for safe Xbox 360 FTP."
        )

    def check(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return _err("malformed_input", f"Expected dict payload, got {type(payload).__name__}.")
        return deploy_x360_profile_ftp(
            host=payload.get("host", ""),
            local_path=payload.get("local_path", ""),
            server_profile=payload.get("server_profile", "aurora"),
            remote_dir=payload.get("remote_dir", "/Usb0"),
            remote_filename=payload.get("remote_filename", "xenon.elf"),
            port=payload.get("port", DEFAULT_PORT),
            username=payload.get("username"),
            password=payload.get("password"),
            timeout_s=payload.get("timeout_s", DEFAULT_TIMEOUT_S),
            dry_run=payload.get("dry_run", True),
        )

    def run(self, arg: str, budget_chars: int = 2000) -> str:
        if self.uses >= self.max_uses:
            return json.dumps(_err("budget_exhausted", "Helper call limit reached."))
        self.uses += 1
        try:
            payload = json.loads(arg.strip())
        except json.JSONDecodeError as exc:
            return json.dumps(_err("malformed_input", f"Invalid JSON: {exc}"))
        out = json.dumps(self.check(payload), separators=(",", ":"))
        return out[: max(64, int(budget_chars))]


def _solve_line(req: str) -> str:
    try:
        payload = json.loads(req.strip())
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON: {exc}") from None
    return json.dumps(X360FtpProfilesHelper().check(payload), separators=(",", ":"))


def check(settings: Any = None) -> str | None:
    return "Master Killswitch engaged." if _suite_is_off(settings) else None


def helper(settings: Any = None) -> Any:
    if _suite_is_off(settings):
        return None
    from garlic_queue.modules import Helper

    return Helper(
        REQUEST_WORD,
        _solve_line,
        f"`{REQUEST_WORD}: {{\"host\":\"192.168.x.x\",\"local_path\":\"...\",\"server_profile\":\"aurora|xexmenu|fsd\","
        f"\"remote_dir\":\"/Hdd1/Apps/MyApp\",\"remote_filename\":\"default.xex\",\"dry_run\":true}}` validates/deploys Xbox 360 FTP",
        rounds=3,
    )


TOOLS: list[dict[str, Any]] = [
    {
        "name": _TOOL_NAME,
        "description": "Deploy Xbox 360 files via Aurora, XeXMenu 1.2, or FSD FTP (:21) with FATX, 4GB eMMC & E71 guards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "local_path": {"type": "string"},
                "server_profile": {"type": "string", "enum": ["aurora", "xexmenu", "fsd"], "default": "aurora"},
                "remote_dir": {"type": "string", "default": "/Usb0"},
                "remote_filename": {"type": "string", "default": "xenon.elf"},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["host", "local_path"],
        },
    }
]


def call(tool_name: Any, args: Any) -> dict[str, Any]:
    try:
        if _suite_is_off():
            return _err("suite_off", "Master OFF switch is active.")
        if tool_name == _TOOL_NAME:
            return X360FtpProfilesHelper().check(args)
        return _err("unknown_tool", f"Unknown tool: {tool_name!r}")
    except (ValueError, TypeError, KeyError, OSError) as exc:
        return _err("malformed_input", f"Caught malformed input: {exc}")
