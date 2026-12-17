"""Safe, private-LAN remote network deployment & update for all ethernet-capable consoles.

Fixes multi-GB PS4/PS5 `.pkg` delivery & GoldHEN FTP edge cases:
- Supports PS4/PS5 `.pkg` files up to 64 GiB (removes the old 512 MiB cap that rejected 6–26 GiB Garlic-LLM PKGs).
- Enforces 1-stream passive FTP (`set_pasv(True)`), >=600s timeout for multi-GB packages, atomic `.part` ->
  64-bit `LIST` size verification (handles GoldHEN's 32-bit `SIZE` wrap above 4 GiB) -> `RENAME`.
- Polls Master Killswitch mid-stream every 4 MiB during uploads.
- Adds PS3 `/install_ps3/<path>` with `/install.ps3?url=<path>` fallback.
- Gives clear console-specific IP guidance if a blank or invalid IP is entered.
"""
from __future__ import annotations

import base64
import contextlib
from dataclasses import dataclass
import ftplib
import hashlib
import ipaddress
import os
from pathlib import Path
import posixpath
import re
import socket
import threading
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request

try:
    from . import killswitch
except ImportError:  # pragma: no cover
    killswitch = None  # type: ignore[assignment]

FORBIDDEN_FILENAMES = frozenset({
    "updflash.bin",
    "updxell.bin",
    "kboot.conf",
    "xenon.z",
    "vmlinux",
    "nandflash.bin",
    "flashdmp.bin",
})

FORBIDDEN_PATH_PARTS = frozenset({
    "..",
    "dev_flash",
    "dev_flash2",
    "dev_flash3",
    "flash",
    "flash0",
    "sysext",
    "hddx",
    "devkit",
    "intmu",
    "onboardmu",
    "mmcmu",
    "nand",
    "rom0",
    "rom1",
    "system32",
    "system",
    "system_ex",
    "update",
    "dev_blind",
    "dev_rewrite",
    "preinst",
})

FATX_MAX_SEGMENT = 42
FATX_ILLEGAL_CHARS = frozenset('<>:"/\\|?*')
PS3_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_DOS_LIST_RE = re.compile(
    r"^\d{2}[-/]\d{2}[-/]\d{2,4}\s+\d{1,2}:\d{2}(?:[AP]M)?\s+(?P<size>\d+)\s+(?P<name>.+?)\s*$",
    re.IGNORECASE,
)

_HOST_LOCKS_GUARD = threading.Lock()
_HOST_FTP_LOCKS: dict[str, threading.Lock] = {}


def _host_ftp_lock(host: str) -> threading.Lock:
    """Return a shared per-host lock guaranteeing strict 1-stream FTP serialization."""
    key = str(host or "").strip().lower()
    with _HOST_LOCKS_GUARD:
        lock = _HOST_FTP_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _HOST_FTP_LOCKS[key] = lock
        return lock

X360_FTP_PROFILES: dict[str, tuple[str, str]] = {
    "aurora": ("xboxftp", "xboxftp"),
    "xexmenu": ("xbox", "xbox"),
    "fsd": ("f3ftp", "f3ftp"),
}

CROSS_CONSOLE_BLOCKED_FTP_PORTS: dict[str, dict[int, str]] = {
    "ps3": {
        2121: "PS4 GoldHEN FTP (:2121) — PS3 webMAN MOD uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — PS3 expects FTP port 21",
    },
    "x360": {
        2121: "PS4 GoldHEN FTP (:2121) — Xbox 360 Aurora/XeXMenu/FSD uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — Xbox 360 expects FTP port 21",
    },
    "ps4": {
        21: "PS3/Xbox FTP (:21) — PS4 GoldHEN FTP uses port 2121",
        8080: "PS4 Garlic LLM API (:8080) — not an FTP port",
        8082: "PS4 Oracle HTTP (:8082) — not an FTP port",
        8083: "PC-to-PC GLK1 relay (:8083) — direct PS4 push uses GoldHEN FTP :2121",
        8091: "Host LAN Bridge (:8091) — not an FTP port",
    },
    "ps5": {
        21: "PS3/Xbox FTP (:21) — PS5 etaHEN FTP uses port 2121",
        8083: "PC-to-PC GLK1 relay (:8083) — direct PS5 FTP uses etaHEN :2121",
    },
    "ps2": {
        2121: "PS4/PS5 FTP (:2121) — PS2 wLaunchELF PS2Net/OPL uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — PS2 expects FTP port 21",
    },
    "xbox": {
        2121: "PS4/PS5 FTP (:2121) — Original Xbox UnleashX/XBMC/EvolutionX uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — Original Xbox expects FTP port 21",
    },
    "wiiu": {
        2121: "PS4/PS5 FTP (:2121) — Wii U Aroma FTPiiU Everywhere uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — Wii U expects FTP port 21",
    },
    "switch": {
        21: "PS3/Xbox/PS2 FTP (:21) — Switch ftpd uses port 5000",
        2121: "PS4/PS5 FTP (:2121) — Switch ftpd uses port 5000",
        8083: "PC-to-PC GLK1 relay (:8083) — Switch ftpd uses port 5000",
    },
}

MAX_PKG_BYTES = 64 * 1024 * 1024 * 1024  # 64 GiB for multi-model PS4/PS5 PKGs
MAX_BINARY_BYTES = 512 * 1024 * 1024  # 512 MiB for standalone .xex/.elf/.xbe/.nro executables

CONSOLE_DEPLOY_DEFAULTS: dict[str, dict[str, Any]] = {
    "x360": {
        "name": "Xbox 360",
        "method": "ftp",
        "ftp_port": 21,
        "default_user": "xboxftp",
        "default_pass": "xboxftp",
        "http_port": 8080,
        "default_remote_dir": "/Hdd1/Apps/GarlicOracle",
        "default_filename": "x360_oracle.xex",
        "extensions": (".xex", ".elf", ".elf32", ".bin", ".ini"),
        "ip_hint": "Check Aurora / FSD dashboard bottom-left or XeLL TV screen.",
        "note": "Requires Aurora (xboxftp/xboxftp), XeXMenu (xbox/xbox), or FSD 3 (f3ftp/f3ftp) FTP server on Xbox 360. Never overwrites root /default.xex or NAND.",
    },
    "ps3": {
        "name": "PlayStation 3",
        "method": "ftp",
        "ftp_port": 21,
        "default_user": "anonymous",
        "default_pass": "",
        "http_port": 80,
        "default_remote_dir": "/dev_hdd0/packages",
        "default_filename": "ps3-math-node.pkg",
        "extensions": (".pkg", ".self", ".elf", ".bin"),
        "ip_hint": "On PS3: Settings -> Network Settings -> Settings and Connection Status List (or webMAN MOD popup).",
        "note": "Uses webMAN MOD FTP :21 (1 stream) + optional :80 /install_ps3 with /install.ps3 fallback.",
    },
    "ps4": {
        "name": "PlayStation 4",
        "method": "ftp",
        "ftp_port": 2121,
        "default_user": "anonymous",
        "default_pass": "",
        "payload_port": 9090,
        "http_port": 12800,
        "default_remote_dir": "/data/pkg",
        "default_filename": "Garlic-LLM-Custom.pkg",
        "extensions": (".pkg", ".bin", ".elf"),
        "ip_hint": "On PS4: Settings -> Network -> View Connection Status (or enable GoldHEN FTP Server to see IP:2121).",
        "note": "Uses 1-stream GoldHEN FTP (:2121 -> /data/pkg/), BinLoader (:9090), or RPI (:12800). Keep distinct 9-char Title IDs.",
    },
    "ps5": {
        "name": "PlayStation 5",
        "method": "elfldr",
        "ftp_port": 2121,
        "default_user": "anonymous",
        "default_pass": "",
        "payload_port": 9021,
        "default_remote_dir": "/data/payloads",
        "default_filename": "ps5_oracle.elf",
        "extensions": (".elf", ".bin", ".pkg"),
        "ip_hint": "On PS5: Settings -> Network -> Connection Status -> View Connection Status.",
        "note": "Uses etaHEN FTP (:2121) or elfldr TCP socket (:9021).",
    },
    "ps2": {
        "name": "PlayStation 2 (Network Adaptor / Ethernet)",
        "method": "ftp",
        "ftp_port": 21,
        "default_user": "anonymous",
        "default_pass": "",
        "default_remote_dir": "/mass/0/GARLIC_PS2",
        "default_filename": "QUEUE_CHECK.ELF",
        "extensions": (".elf", ".irx"),
        "ip_hint": "Check uLaunchELF PS2Net / OPL Network Config screen.",
        "note": "Uses PS2Net/uLaunchELF/OPL FTP server over PS2 Ethernet.",
    },
    "xbox": {
        "name": "Original Xbox",
        "method": "ftp",
        "ftp_port": 21,
        "default_user": "xbox",
        "default_pass": "xbox",
        "default_remote_dir": "/E/Apps/GarlicOracle",
        "default_filename": "default.xbe",
        "extensions": (".xbe", ".bin"),
        "ip_hint": "Check EvolutionX / UnleashX / XBMC dashboard Network info.",
        "note": "Uses EvolutionX / UnleashX / XBMC FTP (:21, default xbox/xbox). Never touches /C/.",
    },
    "wiiu": {
        "name": "Wii U",
        "method": "ftp",
        "ftp_port": 21,
        "default_user": "anonymous",
        "default_pass": "",
        "default_remote_dir": "/fs/vol/external01/wiiu/apps/garlic_oracle",
        "default_filename": "garlic_oracle.wuhb",
        "extensions": (".wuhb", ".rpx"),
        "ip_hint": "Check Aroma FTPiiU Everywhere plugin overlay on TV/GamePad.",
        "note": "Uses Aroma FTPiiU Everywhere (:21).",
    },
    "switch": {
        "name": "Nintendo Switch",
        "method": "ftp",
        "ftp_port": 5000,
        "default_user": "anonymous",
        "default_pass": "",
        "payload_port": 28200,
        "default_remote_dir": "/switch/garlic_oracle",
        "default_filename": "garlic_oracle.nro",
        "extensions": (".nro", ".bin"),
        "ip_hint": "Check ftpd or hbmenu NetLoader screen on Switch.",
        "note": "Uses ftpd (:5000) or hbmenu NetLoader (:28200).",
    },
}


@dataclass(frozen=True)
class DeployPlan:
    console_type: str
    host: str
    port: int
    method: str
    local_file: str
    remote_dir: str
    remote_filename: str
    size_bytes: int
    sha256: str
    magic: str
    dry_run: bool


def _assert_not_killswitched(settings: Any, action: str) -> None:
    if killswitch is not None and hasattr(killswitch, "assert_active"):
        killswitch.assert_active(settings, action)
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            raise RuntimeError(f"Master Killswitch engaged ({env_name}=1) during {action}.")
    for rel in ("MASTER_OFF", "SUITE_OFF.flag", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
        if (Path.cwd() / rel).exists():
            raise RuntimeError(f"Master Killswitch flag present ({rel}) during {action}.")


def validate_lan_host(host: str, console_type: str = "") -> str:
    """Validate that target host is a private RFC 1918, loopback, or link-local IPv4 address."""
    clean = str(host or "").strip()
    hint = CONSOLE_DEPLOY_DEFAULTS.get((console_type or "").lower(), {}).get("ip_hint", "")
    hint_suffix = f" ({hint})" if hint else ""
    if not clean:
        raise ValueError(f"Console IP address is blank; enter your console's local LAN IPv4 (e.g. 192.168.1.x).{hint_suffix}")
    try:
        ip = ipaddress.IPv4Address(clean)
    except ValueError as exc:
        raise ValueError(
            f"Refused non-IPv4 / hostname target {host!r}; enter only the console's LAN IPv4 address without http:// or port.{hint_suffix}"
        ) from exc
    if not (ip.is_private or ip.is_loopback or ip.is_link_local):
        raise ValueError(f"Refused non-private LAN address {clean}: only private LAN/loopback targets are allowed.")
    return clean


def validate_remote_target(remote_dir: str, remote_filename: str, console_type: str = "") -> tuple[str, str]:
    """Normalize and validate remote FTP/upload path against NAND/flash/traversal hazards."""
    clean_file = Path(str(remote_filename or "").strip()).name
    if not clean_file or clean_file in (".", "..") or "\x00" in clean_file or "/" in clean_file or "\\" in clean_file:
        raise ValueError(f"Invalid remote filename: {remote_filename!r}")
    if clean_file.lower() in FORBIDDEN_FILENAMES:
        raise ValueError(f"Blocked critical boot/NAND filename {clean_file!r} for hardware safety.")

    raw_dir = "/" + str(remote_dir or "").replace("\\", "/").strip("/")
    parts = [p for p in raw_dir.split("/") if p]
    if any(p.lower() in FORBIDDEN_PATH_PARTS for p in parts):
        raise ValueError(f"Blocked unsafe remote path {remote_dir!r} (contains flash/NAND/traversal segment).")

    ctype = (console_type or "").lower()
    if ctype == "x360" and clean_file.lower() == "default.xex" and len(parts) <= 1:
        raise ValueError("Refused root /default.xex on Xbox 360 (E71 hazard); deploy into a subfolder like /Hdd1/Apps/GarlicOracle/.")
    if ctype == "ps4" and (not parts or parts[0].lower() != "data"):
        raise ValueError(f"PS4 GoldHEN FTP uploads must target /data/... (e.g. /data/pkg); got {remote_dir!r}.")
    if ctype == "xbox" and parts and parts[0].lower() == "c":
        raise ValueError("Refused Original Xbox /C/ partition upload (boot dashboard/softmod hazard); use /E/Apps/, /F/Apps/, or /G/Apps/.")
    if ctype in ("x360", "xbox"):
        for seg in (*parts, clean_file):
            if len(seg) > FATX_MAX_SEGMENT:
                raise ValueError(f"FATX filename/folder segment exceeds {FATX_MAX_SEGMENT} chars: {seg!r}")
            if any(ch in FATX_ILLEGAL_CHARS for ch in seg):
                raise ValueError(f"Illegal FATX character in path segment: {seg!r}")
    if ctype == "ps3" and clean_file.lower().endswith(".pkg") and not PS3_SAFE_PKG_RE.fullmatch(clean_file):
        raise ValueError(
            f"Unsafe PS3 .pkg filename {clean_file!r}: use only letters, digits, '.', '_' and '-' so webMAN MOD install URLs work reliably."
        )
    return ("/" + "/".join(parts)) if parts else "/", clean_file


def inspect_artifact(
    local_path: str | Path,
    *,
    console_type: str = "",
    compute_sha256: bool = True,
) -> tuple[Path, int, str, str]:
    """Read header magic & streaming SHA-256 of a local console executable or multi-GB `.pkg`."""
    p = Path(local_path).expanduser()
    if p.is_symlink() or not p.is_file():
        raise FileNotFoundError(f"Deploy artifact not found (or symlink refused): {local_path}")
    size = p.stat().st_size
    if size <= 0:
        raise ValueError(f"Deploy artifact is empty (0 bytes): {local_path}")

    ext = p.suffix.lower()
    is_large_pkg = ext == ".pkg" and (console_type or "").lower() in ("", "ps4", "ps5", "ps3")
    max_cap = MAX_PKG_BYTES if is_large_pkg else MAX_BINARY_BYTES
    if size > max_cap:
        raise ValueError(f"Artifact exceeds {max_cap // (1024 * 1024)} MiB network deploy cap: {size} bytes")

    with open(p, "rb") as f:
        head = f.read(16)
        digest = ""
        if compute_sha256:
            h = hashlib.sha256(head)
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
            digest = h.hexdigest()

    magic = "DATA"
    if head.startswith(b"XEX2") or head.startswith(b"XEX1"):
        magic = head[:4].decode("ascii")
    elif head.startswith(b"\x7fELF"):
        magic = "ELF"
    elif head.startswith(b"XBEH"):
        magic = "XBEH"
    elif head.startswith(b"\x7fPKG") or head.startswith(b"\x7fCNT"):
        magic = "PKG"
    elif head.startswith(b"NRO0"):
        magic = "NRO0"
    elif head.startswith(b"PK\x03\x04"):
        magic = "ZIP/WUHB"

    if ext == ".xex" and magic not in ("XEX1", "XEX2"):
        raise ValueError(f"{p.name} does not have valid XEX1/XEX2 magic bytes (got {head[:4]!r}).")
    if ext in (".elf", ".elf32") and magic != "ELF":
        raise ValueError(f"{p.name} does not have valid \\x7fELF magic bytes (got {head[:4]!r}).")
    if ext == ".xbe" and magic != "XBEH":
        raise ValueError(f"{p.name} does not have valid XBEH magic bytes (got {head[:4]!r}).")
    if ext == ".nro" and magic != "NRO0":
        raise ValueError(f"{p.name} does not have valid NRO0 magic bytes (got {head[:4]!r}).")
    if ext == ".pkg" and magic != "PKG":
        raise ValueError(f"{p.name} does not have valid \\x7fCNT / \\x7fPKG magic bytes (got {head[:4]!r}).")

    return p.resolve(), size, digest, magic


def build_deploy_plan(
    console_type: str,
    host: str,
    local_path: str | Path,
    *,
    port: int | None = None,
    method: str = "",
    remote_dir: str = "",
    remote_filename: str = "",
    dry_run: bool = True,
    compute_sha256: bool = True,
) -> DeployPlan:
    """Validate and construct a safe LAN deploy plan."""
    ctype = str(console_type or "").strip().lower()
    defaults = CONSOLE_DEPLOY_DEFAULTS.get(ctype)
    if not defaults:
        raise ValueError(f"Unsupported console type {console_type!r}. Choose from: {', '.join(CONSOLE_DEPLOY_DEFAULTS)}.")
    clean_host = validate_lan_host(host, console_type=ctype)
    used_method = (method or defaults["method"]).strip().lower()
    if used_method not in ("ftp", "elfldr", "binloader", "netloader"):
        raise ValueError(f"Unsupported deploy method {used_method!r}.")

    default_port = defaults["payload_port"] if used_method in ("elfldr", "binloader", "netloader") and "payload_port" in defaults else defaults["ftp_port"]
    used_port = int(port or default_port)
    if not 1 <= used_port <= 65535:
        raise ValueError(f"Invalid port: {used_port}")
    if used_method == "ftp":
        blocked_reason = CROSS_CONSOLE_BLOCKED_FTP_PORTS.get(ctype, {}).get(used_port)
        if blocked_reason:
            raise ValueError(f"Blocked cross-console FTP port {used_port} for {ctype}: {blocked_reason}.")

    art_path, size, digest, magic = inspect_artifact(local_path, console_type=ctype, compute_sha256=compute_sha256)
    rdir, rname = validate_remote_target(
        remote_dir or defaults["default_remote_dir"],
        remote_filename or art_path.name or defaults["default_filename"],
        console_type=ctype,
    )
    return DeployPlan(
        console_type=ctype,
        host=clean_host,
        port=used_port,
        method=used_method,
        local_file=str(art_path),
        remote_dir=rdir,
        remote_filename=rname,
        size_bytes=size,
        sha256=digest,
        magic=magic,
        dry_run=bool(dry_run),
    )


def _ftp_ensure_dirs(ftp: Any, remote_dir: str) -> None:
    parts = [p for p in remote_dir.split("/") if p]
    if hasattr(ftp, "cwd"):
        try:
            ftp.cwd("/")
        except ftplib.all_errors:
            pass
    cur = ""
    for part in parts:
        cur += f"/{part}"
        if hasattr(ftp, "cwd"):
            try:
                ftp.cwd(part)
                continue
            except ftplib.all_errors:
                pass
        if hasattr(ftp, "mkd"):
            try:
                ftp.mkd(cur if not hasattr(ftp, "cwd") else part)
            except ftplib.all_errors:
                pass
        if hasattr(ftp, "cwd"):
            try:
                ftp.cwd(part)
            except ftplib.all_errors as exc:
                raise RuntimeError(
                    f"Failed to create or enter FTP directory {remote_dir!r} at {part!r}: {exc}"
                ) from exc


def _parse_ftp_list_size(lines: Sequence[str], target_name: str) -> int | None:
    want = target_name.strip()
    want_low = want.lower()
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        m_dos = _DOS_LIST_RE.match(stripped)
        if m_dos:
            name = m_dos.group("name").strip()
            if name == want or name.lower() == want_low:
                return int(m_dos.group("size"))
            continue
        parts = stripped.split(None, 8)
        if len(parts) >= 9 and (parts[8] == want or parts[8].lower() == want_low):
            try:
                return int(parts[4])
            except ValueError:
                continue
        if len(parts) >= 5 and stripped.lower().endswith(" " + want_low):
            for tok in parts[3:6]:
                if tok.isdigit():
                    return int(tok)
    return None


def _verify_remote_size(ftp: Any, remote_full: str, expected_bytes: int) -> tuple[int | None, str]:
    parent, name = remote_full.rsplit("/", 1)
    if hasattr(ftp, "retrlines"):
        for list_cmd in ("LIST", f"LIST {parent or '/'}"):
            list_lines: list[str] = []
            try:
                ftp.retrlines(list_cmd, list_lines.append)
                listed = _parse_ftp_list_size(list_lines, name)
                if listed is not None:
                    return listed, "LIST_64BIT"
            except ftplib.all_errors:
                pass
    if hasattr(ftp, "size"):
        try:
            if hasattr(ftp, "voidcmd"):
                try:
                    ftp.voidcmd("TYPE I")
                except ftplib.all_errors:
                    pass
            sz = ftp.size(remote_full)
            if isinstance(sz, int):
                if expected_bytes >= (1 << 32) and sz == (expected_bytes & 0xFFFFFFFF):
                    return expected_bytes, "SIZE_32BIT_WRAP_MATCH"
                return sz, "SIZE"
        except ftplib.all_errors:
            pass
    return None, "UNVERIFIED"


def default_ftp_credentials(console_type: str, *, ftp_profile: str = "") -> tuple[str, str]:
    """Return the console-accurate default (username, password) for FTP login."""
    ctype = str(console_type or "").strip().lower()
    prof = str(ftp_profile or "").strip().lower()
    if ctype == "x360" and prof in X360_FTP_PROFILES:
        return X360_FTP_PROFILES[prof]
    defaults = CONSOLE_DEPLOY_DEFAULTS.get(ctype, {})
    return (str(defaults.get("default_user", "anonymous")), str(defaults.get("default_pass", "")))


def deploy_artifact(
    settings: Any,
    console_type: str,
    host: str,
    local_path: str | Path,
    *,
    port: int | None = None,
    method: str = "",
    remote_dir: str = "",
    remote_filename: str = "",
    username: str | None = None,
    password: str | None = None,
    ftp_profile: str = "",
    dry_run: bool = False,
    trigger_ps3_install: bool = False,
    timeout: float | None = None,
    compute_sha256: bool = True,
    ftp_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Execute (or dry-run) a single-stream safe remote deployment to an ethernet-capable console."""
    _assert_not_killswitched(settings, f"deploy to {console_type}")
    plan = build_deploy_plan(
        console_type,
        host,
        local_path,
        port=port,
        method=method,
        remote_dir=remote_dir,
        remote_filename=remote_filename,
        dry_run=dry_run,
        compute_sha256=compute_sha256,
    )
    def_user, def_pass = default_ftp_credentials(plan.console_type, ftp_profile=ftp_profile)
    eff_user = def_user if username is None or not str(username).strip() else str(username).strip()
    eff_pass = def_pass if password is None else str(password)
    if plan.dry_run:
        return {
            "ok": True,
            "mode": "dry-run",
            "plan": plan.__dict__,
            "ftp_user": eff_user,
            "message": f"[DRY RUN] Verified {plan.magic} ({plan.size_bytes:,} B) -> {plan.method}://{eff_user}@{plan.host}:{plan.port}{posixpath.join(plan.remote_dir, plan.remote_filename)}",
        }

    started = time.monotonic()
    remote_full = posixpath.join(plan.remote_dir, plan.remote_filename)
    eff_timeout = float(timeout) if timeout is not None else (600.0 if plan.size_bytes >= 64 * 1024 * 1024 else 60.0)

    if plan.method == "ftp":
        size_method = "UNVERIFIED"
        factory = ftp_factory or ftplib.FTP
        with _host_ftp_lock(plan.host):
            with factory() as ftp:
                ftp.connect(plan.host, plan.port, timeout=eff_timeout)
                if hasattr(ftp, "set_pasv"):
                    ftp.set_pasv(True)
                ftp.login(eff_user, eff_pass)
                _ftp_ensure_dirs(ftp, plan.remote_dir)

                can_rename = hasattr(ftp, "rename")
                if can_rename:
                    if plan.console_type in ("x360", "xbox") and len(plan.remote_filename) + 5 > FATX_MAX_SEGMENT:
                        digest = hashlib.sha256(plan.remote_filename.encode("utf-8", errors="replace")).hexdigest()[:8]
                        upload_name = f"_gq_{digest}.tmp"
                    else:
                        upload_name = f"{plan.remote_filename}.part"
                else:
                    upload_name = plan.remote_filename
                upload_full = posixpath.join(plan.remote_dir, upload_name)
                sent_bytes = 0
                next_ks = 4 * 1024 * 1024

                def _on_chunk(chunk: bytes) -> None:
                    nonlocal sent_bytes, next_ks
                    sent_bytes += len(chunk)
                    if sent_bytes >= next_ks:
                        next_ks = sent_bytes + (4 * 1024 * 1024)
                        _assert_not_killswitched(settings, f"FTP upload to {plan.console_type}")

                def _do_stor() -> None:
                    with open(plan.local_file, "rb") as f:
                        try:
                            ftp.storbinary(f"STOR {upload_name}", f, blocksize=65536, callback=_on_chunk)
                        except TypeError:
                            f.seek(0)
                            ftp.storbinary(f"STOR {upload_name}", f, blocksize=65536)

                try:
                    try:
                        _do_stor()
                    except (*ftplib.all_errors, OSError):
                        # XeXMenu 1.2 FTP often fails on PASV data sockets; fall back to Active (PORT) mode once.
                        if plan.console_type == "x360" and sent_bytes == 0 and hasattr(ftp, "set_pasv"):
                            ftp.set_pasv(False)
                            _do_stor()
                        else:
                            raise
                except BaseException:
                    if can_rename and hasattr(ftp, "delete"):
                        try:
                            ftp.delete(upload_name)
                        except ftplib.all_errors:
                            pass
                    raise

                remote_sz, size_method = _verify_remote_size(ftp, upload_full, plan.size_bytes)
                if remote_sz is not None and remote_sz != plan.size_bytes:
                    if can_rename and hasattr(ftp, "delete"):
                        try:
                            ftp.delete(upload_name)
                        except ftplib.all_errors:
                            pass
                    raise RuntimeError(
                        f"FTP size mismatch for {upload_full} ({size_method}): local={plan.size_bytes}, remote={remote_sz}"
                    )

                if can_rename:
                    if hasattr(ftp, "delete"):
                        try:
                            ftp.delete(plan.remote_filename)
                        except ftplib.all_errors:
                            pass
                    ftp.rename(upload_name, plan.remote_filename)

        extra_note = ""
        if plan.console_type == "ps3" and trigger_ps3_install and plan.remote_filename.lower().endswith(".pkg"):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            q_path = urllib.parse.quote(remote_full, safe="/")
            q_url = urllib.parse.quote(remote_full)
            headers: dict[str, str] = {}
            if (eff_user and eff_user != "anonymous") or eff_pass:
                token = base64.b64encode(f"{eff_user or 'admin'}:{eff_pass}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            installed = False
            last_err = ""
            for url in (f"http://{plan.host}/install_ps3{q_path}", f"http://{plan.host}/install.ps3?url={q_url}"):
                try:
                    req = urllib.request.Request(url, method="GET", headers=headers)
                    with opener.open(req, timeout=8) as r:
                        r.read(512)
                    extra_note = f" + webMAN triggered ({url.split(plan.host, 1)[1]})"
                    installed = True
                    break
                except Exception as exc:  # noqa: BLE001
                    last_err = str(exc)
            if not installed:
                extra_note = f" (uploaded; webMAN install note: {last_err})"

        return {
            "ok": True,
            "mode": "deployed",
            "elapsed_s": round(time.monotonic() - started, 2),
            "size_verification": size_method,
            "plan": plan.__dict__,
            "message": f"Uploaded {plan.remote_filename} ({plan.size_bytes:,} bytes, {plan.magic}, {size_method}) to {plan.host}:{plan.port} ({plan.remote_dir}){extra_note}.",
        }

    if plan.method in ("elfldr", "binloader"):
        data = Path(plan.local_file).read_bytes()
        with contextlib.closing(socket.create_connection((plan.host, plan.port), timeout=eff_timeout)) as sock:
            sock.settimeout(eff_timeout)
            sock.sendall(data)
        return {
            "ok": True,
            "mode": "deployed",
            "elapsed_s": round(time.monotonic() - started, 2),
            "plan": plan.__dict__,
            "message": f"Sent {plan.size_bytes:,} bytes ({plan.magic}) to {plan.method} socket {plan.host}:{plan.port}.",
        }

    raise ValueError(f"Use FTP (:5000) for Switch files until NetLoader zlib framing is selected: {plan.method}")
