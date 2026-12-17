"""Xbox 360 Aurora Dashboard App Delivery, FTP SITE Control, NOVA (:9999) REST Client & LAN Repo Helper.

Pure Python standard library — zero external dependencies, zero USB/disk formatting, zero pathing changes.

What Aurora (0.7b+ with bundled NOVA plugin) offers for delivering & launching apps:
1. Built-in FTP Server (port 21, default xboxftp/xboxftp):
   - Single-stream passive upload to /Hdd1/Apps/<AppName>/ or /Usb0/Apps/<AppName>/
   - Atomic .part -> size verify -> RENAME with root /default.xex (E71) & NAND/flash safety blocks
   - Quarantine stale /Hdd1/xenon.elf -> /Hdd1/xenon.elf.bak so XeLL boots USB /xenon.elf cleanly
   - FTP SITE remote control commands: SITE REBOOT, SITE SHUTDOWN, SITE RESTART
2. NOVA REST API & WebUI (port 9999, default xboxhttp/xboxhttp, JWT Bearer auth):
   - Remote title launching via POST /title/launch (path/exec/type) — including launching
     Apps/Garlic 360 Oracle/default.xex (or Apps/XeLL Launch/default.xex) directly from PC
   - Live hardware telemetry: GET /temperature, GET /memory, GET /title, GET /system, GET /smc
3. Aurora Utility Scripts / LAN HTTP Repo:
   - Generates a lightweight JSON catalog for Aurora Homebrew Store / custom Lua HTTP scripts.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import ftplib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import posixpath
import re
import threading
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request

try:
    from . import killswitch
except ImportError:  # pragma: no cover - supports standalone drop-in execution
    killswitch = None  # type: ignore[assignment]

DEFAULT_FTP_PORT = 21
DEFAULT_FTP_USER = "xboxftp"
DEFAULT_FTP_PASS = "xboxftp"

X360_FTP_PROFILES: dict[str, dict[str, Any]] = {
    "aurora": {
        "default_user": "xboxftp",
        "default_pass": "xboxftp",
        "use_pasv": True,
        "prefer_list_over_size": False,
        "use_basename_stor": False,
        "delete_before_rename": True,
        "notes": "Aurora 0.7b.2 FTP (xboxftp/xboxftp, 1 stream, PASV).",
    },
    "xexmenu": {
        "default_user": "xbox",
        "default_pass": "xbox",
        "use_pasv": True,
        "prefer_list_over_size": True,
        "use_basename_stor": True,
        "delete_before_rename": True,
        "notes": "XeXMenu 1.2 FTP (xbox/xbox, 1 stream, LIST-first, basename STOR, DELE-before-RENAME).",
    },
    "fsd": {
        "default_user": "f3ftp",
        "default_pass": "f3ftp",
        "use_pasv": True,
        "prefer_list_over_size": False,
        "use_basename_stor": True,
        "delete_before_rename": True,
        "notes": "Freestyle Dash 3 FTP (f3ftp/f3ftp, 1 stream, PASV).",
    },
}

DEFAULT_NOVA_PORT = 9999
DEFAULT_NOVA_USER = "xboxhttp"
DEFAULT_NOVA_PASS = "xboxhttp"

DEFAULT_REMOTE_APPS_DIR = "/Hdd1/Apps"
DEFAULT_ORACLE_LAUNCHER_DIR = r"Usb:\Apps\Garlic 360 Oracle"

FTP_SITE_COMMANDS = frozenset({"REBOOT", "SHUTDOWN", "RESTART"})

FATX_MAX_SEGMENT = 42
FATX_ILLEGAL_CHARS = frozenset('<>:"/\\|?*')

_X360_LOCKS_GUARD = threading.Lock()
_X360_FTP_LOCKS: dict[str, threading.Lock] = {}


def _x360_ftp_lock(host: str) -> threading.Lock:
    key = str(host or "").strip().lower()
    with _X360_LOCKS_GUARD:
        lock = _X360_FTP_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _X360_FTP_LOCKS[key] = lock
        return lock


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
    "system",
    "system_ex",
    "update",
})

MAX_X360_ARTIFACT_BYTES = 512 * 1024 * 1024  # 512 MiB cap


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _assert_not_killswitched(action: str, settings: Any = None) -> None:
    if killswitch is not None and hasattr(killswitch, "assert_active"):
        killswitch.assert_active(settings, action)
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            raise RuntimeError(f"Master Killswitch engaged ({env_name}=1) during {action}.")
    for rel in ("MASTER_OFF", "SUITE_OFF.flag", "data/MASTER_OFF", ".garlic_portable/state/SUITE_OFF.flag"):
        if (Path.cwd() / rel).exists():
            raise RuntimeError(f"Master Killswitch flag present ({rel}) during {action}.")


def validate_private_lan_ip(host: str) -> str:
    """Validate private RFC 1918 / loopback / link-local IPv4 address for Xbox 360."""
    clean = str(host or "").strip()
    if not clean:
        raise ValueError(
            "Xbox 360 IP address is blank; press Back in Aurora to read the console LAN IP (e.g. 192.168.1.60)."
        )
    try:
        ip = ipaddress.IPv4Address(clean)
    except ValueError as exc:
        raise ValueError(
            f"Refused non-IPv4 target {host!r}; pass only the console IPv4 address without http:// or port."
        ) from exc
    if not (ip.is_private or ip.is_loopback or ip.is_link_local):
        raise ValueError(f"Refused non-private IP {clean}: Aurora delivery is restricted to private LAN/loopback.")
    return clean


def validate_x360_remote_path(remote_dir: str, remote_filename: str) -> tuple[str, str]:
    """Enforce safe Xbox 360 FTP remote path (blocks NAND/flash/4GB-eMMC, FATX >42 chars, and root /default.xex E71)."""
    raw_file = str(remote_filename or "").strip()
    raw_dir_in = str(remote_dir or "").strip()
    if any(ch in raw_file or ch in raw_dir_in for ch in ("\x00", "\r", "\n")):
        raise ValueError("Control characters or NUL bytes are forbidden in Xbox 360 FTP paths.")
    clean_file = Path(raw_file).name
    if not clean_file or clean_file in (".", "..") or "/" in raw_file or "\\" in raw_file:
        raise ValueError(f"Invalid remote filename: {remote_filename!r}")
    if clean_file.lower() in FORBIDDEN_FILENAMES:
        raise ValueError(f"Blocked critical Xbox 360 boot/NAND filename {clean_file!r} for hardware safety.")

    raw_dir = "/" + raw_dir_in.replace("\\", "/").strip("/")
    parts = [p for p in raw_dir.split("/") if p]
    if any(p.lower() in FORBIDDEN_PATH_PARTS for p in parts):
        raise ValueError(
            f"Blocked unsafe remote path {remote_dir!r} (contains flash/NAND/4GB-eMMC/traversal segment)."
        )

    if clean_file.lower() == "default.xex" and len(parts) <= 1:
        raise ValueError(
            "Refused root default.xex on Xbox 360 (E71 hazard); place inside a subfolder like /Hdd1/Apps/MyApp/."
        )

    # FATX rules on /Hdd1: every directory segment and filename <= 42 chars, no illegal chars or trailing dot/space
    if parts and parts[0].lower() == "hdd1":
        for seg in (*parts[1:], clean_file):
            if len(seg) > FATX_MAX_SEGMENT:
                raise ValueError(f"FATX segment exceeds 42-character /Hdd1 limit: {seg!r}")
            if any(ch in FATX_ILLEGAL_CHARS for ch in seg) or seg.endswith((".", " ")):
                raise ValueError(f"FATX-illegal characters in /Hdd1 segment: {seg!r}")

    return ("/" + "/".join(parts)) if parts else "/", clean_file


def validate_launch_ini_bytes(raw: bytes) -> None:
    """Ensure DashLaunch launch.ini is non-empty UTF-8 with liveblock=true and livestrong=true."""
    if not raw or not raw.strip():
        raise ValueError("Refusing empty 0-byte launch.ini.")
    if len(raw) > 256 * 1024:
        raise ValueError("launch.ini exceeds 256 KiB cap.")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"launch.ini is not valid UTF-8 text: {exc}") from exc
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
        raise ValueError(
            "launch.ini MUST enable both 'liveblock = true' and 'livestrong = true' for retail Xbox 360 safety."
        )


def inspect_x360_artifact(local_path: str | Path, *, compute_sha256: bool = True) -> dict[str, Any]:
    """Validate local .xex / .elf / companion artifact headers before network delivery."""
    p = Path(local_path).expanduser()
    if p.is_symlink() or not p.is_file():
        raise FileNotFoundError(f"Artifact not found (or symlink refused): {local_path}")
    size = p.stat().st_size
    if size <= 0:
        raise ValueError(f"Artifact is empty (0 bytes): {local_path}")
    if size > MAX_X360_ARTIFACT_BYTES:
        raise ValueError(f"Artifact exceeds {MAX_X360_ARTIFACT_BYTES // (1024 * 1024)} MiB cap: {size} bytes")

    with open(p, "rb") as f:
        head = f.read(20)
        digest = ""
        if compute_sha256:
            h = hashlib.sha256(head)
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
            digest = h.hexdigest()

    ext = p.suffix.lower()
    magic = "DATA"
    elf_note = ""
    if head.startswith(b"XEX2") or head.startswith(b"XEX1"):
        magic = head[:4].decode("ascii")
    elif head.startswith(b"\x7fELF"):
        magic = "ELF"
        if len(head) >= 20:
            ei_class = head[4]
            ei_data = head[5]
            e_machine = int.from_bytes(head[18:20], "big" if ei_data == 2 else "little")
            if ei_class == 1 and ei_data == 2 and e_machine == 20:
                magic = "ELF32-BE-PPC32"
            else:
                elf_note = f"non-Xenon ELF header (class={ei_class}, data={ei_data}, machine={e_machine})"
    elif head.startswith(b"PK\x03\x04"):
        magic = "ZIP"

    if ext == ".xex" and magic not in ("XEX1", "XEX2"):
        raise ValueError(f"{p.name} does not start with XEX1/XEX2 magic bytes (got {head[:4]!r}).")
    if ext in (".elf", ".elf32") and not magic.startswith("ELF"):
        raise ValueError(f"{p.name} does not start with \\x7fELF magic bytes (got {head[:4]!r}).")
    if p.name.lower() == "xenon.elf" and magic != "ELF32-BE-PPC32":
        raise ValueError(
            f"xenon.elf must be 32-bit Big-Endian PowerPC ELF ({elf_note or magic}); refusing 64-bit/wrong ELF."
        )
    if p.name.lower() == "launch.ini":
        validate_launch_ini_bytes(p.read_bytes())
        magic = "LAUNCH_INI"
    if p.name.lower() == "xell.bin":
        if size > 4 * 1024 * 1024 or all(b == 0 for b in head):
            raise ValueError("xell.bin is zeroed or exceeds 4 MiB safety cap.")
        if size > 262144:
            elf_note = "xell.bin > 256 KiB (0x40000): fine for XeLL Launch, too large for IPTVHaxx PAYLOAD:\\xell.bin."
        magic = "XELL_BIN"

    return {
        "local_file": str(p.resolve()),
        "filename": p.name,
        "size_bytes": size,
        "sha256": digest,
        "magic": magic,
        "warning": elf_note,
    }


def ftp_to_xbox_path(remote_dir: str, remote_filename: str = "") -> tuple[str, str]:
    """Convert an Aurora FTP path like /Hdd1/Apps/MyApp/default.xex to ('Hdd1:\\Apps\\MyApp', 'default.xex')."""
    clean_dir = "/" + str(remote_dir or "").replace("\\", "/").strip("/")
    parts = [p for p in clean_dir.split("/") if p]
    if not parts:
        raise ValueError("Remote directory must include a drive prefix like /Hdd1/... or /Usb0/...")
    drive = parts[0]
    rest = parts[1:]
    xbox_dir = f"{drive}:\\" + "\\".join(rest) if rest else f"{drive}:\\"
    return xbox_dir, Path(remote_filename).name if remote_filename else ""


@dataclass(frozen=True)
class AuroraDeliveryPlan:
    host: str
    ftp_port: int
    nova_port: int
    local_file: str
    remote_dir: str
    remote_filename: str
    xbox_launch_dir: str
    size_bytes: int
    sha256: str
    magic: str
    launch_after_upload: bool
    dry_run: bool


class AuroraFtpClient:
    """Single-stream passive FTP client tuned for Xbox 360 (Aurora, XeXMenu 1.2, and FSD)."""

    def __init__(
        self,
        host: str,
        *,
        port: int = DEFAULT_FTP_PORT,
        username: str | None = None,
        password: str | None = None,
        server_profile: str = "aurora",
        passive: bool | None = None,
        timeout: float = 45.0,
        ftp_factory: Callable[[], Any] = ftplib.FTP,
    ) -> None:
        self.host = validate_private_lan_ip(host)
        self.port = int(port)
        if not 1 <= self.port <= 65535:
            raise ValueError(f"Invalid FTP port: {self.port}")
        prof_key = str(server_profile or "aurora").strip().lower()
        if prof_key not in X360_FTP_PROFILES:
            raise ValueError(f"Unknown Xbox 360 FTP profile {server_profile!r}; use {sorted(X360_FTP_PROFILES)}")
        self.server_profile = prof_key
        self._profile = X360_FTP_PROFILES[prof_key]
        self.username = username if (username is not None and username != "") else self._profile["default_user"]
        self.password = password if password is not None else self._profile["default_pass"]
        self.passive = bool(self._profile["use_pasv"]) if passive is None else bool(passive)
        self.timeout = float(timeout)
        self._ftp_factory = ftp_factory

    @staticmethod
    def _parse_list_size(lines: list[str], target_name: str) -> int | None:
        want = target_name.strip().lower()
        dos_re = re.compile(
            r"^\d{2}[-/]\d{2}[-/]\d{2,4}\s+\d{1,2}:\d{2}(?:[AP]M)?\s+(?P<size>\d+)\s+(?P<name>.+?)\s*$",
            re.IGNORECASE,
        )
        for raw in lines:
            if not isinstance(raw, str):
                continue
            line = raw.strip()
            if not line:
                continue
            m = dos_re.match(line)
            if m and m.group("name").strip().lower() == want:
                return int(m.group("size"))
            parts = line.split(None, 8)
            if len(parts) >= 9 and parts[4].isdigit() and parts[8].strip().lower() == want:
                return int(parts[4])
            toks = line.split()
            if len(toks) >= 5 and toks[4].isdigit() and toks[-1].strip().lower() == want:
                return int(toks[4])
        return None

    @staticmethod
    def _ensure_dirs(ftp: Any, remote_dir: str) -> None:
        parts = [p for p in remote_dir.split("/") if p]
        if hasattr(ftp, "cwd"):
            try:
                ftp.cwd(remote_dir)
                return
            except ftplib.all_errors:
                pass
            try:
                ftp.cwd("/")
            except ftplib.all_errors:
                pass
        for part in parts:
            if hasattr(ftp, "cwd"):
                try:
                    ftp.cwd(part)
                    continue
                except ftplib.all_errors:
                    pass
            if hasattr(ftp, "mkd"):
                try:
                    ftp.mkd(part)
                except ftplib.all_errors:
                    pass
            if hasattr(ftp, "cwd"):
                try:
                    ftp.cwd(part)
                except ftplib.all_errors as exc:
                    raise RuntimeError(
                        f"Failed to create or enter Xbox 360 FTP directory {remote_dir!r} at {part!r}: {exc}"
                    ) from exc

    @classmethod
    def _verify_size(cls, ftp: Any, remote_full: str, *, prefer_list: bool = False) -> int | None:
        basename = remote_full.rsplit("/", 1)[-1]

        def _try_size() -> int | None:
            if not hasattr(ftp, "size"):
                return None
            for tgt in (remote_full, basename):
                try:
                    sz = ftp.size(tgt)
                    if isinstance(sz, int):
                        return sz
                except (*ftplib.all_errors, KeyError, OSError):
                    continue
            return None

        def _try_list() -> int | None:
            if not hasattr(ftp, "retrlines"):
                return None
            for cmd in ("LIST", f"LIST {basename}", f"LIST {remote_full}"):
                lines: list[str] = []
                try:
                    ftp.retrlines(cmd, lines.append)
                    sz = cls._parse_list_size(lines, basename)
                    if sz is not None:
                        return sz
                except (*ftplib.all_errors, OSError):
                    continue
            return None

        order = (_try_list, _try_size) if prefer_list else (_try_size, _try_list)
        for fn in order:
            val = fn()
            if val is not None:
                return val
        return None

    def upload_file(
        self,
        local_path: str | Path,
        remote_dir: str,
        *,
        remote_filename: str = "",
        dry_run: bool = True,
        settings: Any = None,
    ) -> dict[str, Any]:
        """Upload one validated file to Xbox 360 FTP using 1-stream lock + atomic temp rename."""
        _assert_not_killswitched("Aurora FTP upload", settings)
        info = inspect_x360_artifact(local_path)
        rdir, rname = validate_x360_remote_path(remote_dir, remote_filename or info["filename"])
        remote_full = posixpath.join(rdir, rname)

        if dry_run:
            return {
                "ok": True,
                "mode": "dry-run",
                "server_profile": self.server_profile,
                "host": self.host,
                "port": self.port,
                "remote_path": remote_full,
                "artifact": info,
            }

        started = time.monotonic()
        use_base = bool(self._profile["use_basename_stor"])
        prefer_list = bool(self._profile["prefer_list_over_size"])

        with _x360_ftp_lock(self.host):
            with self._ftp_factory() as ftp:
                ftp.connect(self.host, self.port, timeout=self.timeout)
                ftp.login(self.username, self.password)
                if hasattr(ftp, "set_pasv"):
                    ftp.set_pasv(self.passive)
                self._ensure_dirs(ftp, rdir)

                can_rename = hasattr(ftp, "rename")
                if can_rename:
                    # Keep temp name <= 42 chars for FATX even if rname is 38..42 chars
                    if len(rname) + 5 <= FATX_MAX_SEGMENT:
                        upload_name = f"{rname}.part"
                    else:
                        upload_name = f"_gq_{hashlib.sha256(rname.encode('utf-8')).hexdigest()[:8]}.tmp"
                else:
                    upload_name = rname
                upload_target = upload_name if use_base else posixpath.join(rdir, upload_name)
                final_target = rname if use_base else remote_full

                sent = 0
                next_check = 2 * 1024 * 1024

                def _on_chunk(chunk: bytes) -> None:
                    nonlocal sent, next_check
                    sent += len(chunk)
                    if sent >= next_check:
                        next_check = sent + 2 * 1024 * 1024
                        _assert_not_killswitched("Aurora FTP upload stream", settings)

                try:
                    with open(info["local_file"], "rb") as fh:
                        try:
                            ftp.storbinary(f"STOR {upload_target}", fh, blocksize=65536, callback=_on_chunk)
                        except TypeError:
                            fh.seek(0)
                            ftp.storbinary(f"STOR {upload_target}", fh, blocksize=65536)
                except BaseException:
                    if can_rename and hasattr(ftp, "delete"):
                        try:
                            ftp.delete(upload_target)
                        except ftplib.all_errors:
                            pass
                    raise

                remote_sz = self._verify_size(ftp, upload_target, prefer_list=prefer_list)
                if remote_sz is not None and remote_sz != info["size_bytes"]:
                    if can_rename and hasattr(ftp, "delete"):
                        try:
                            ftp.delete(upload_target)
                        except ftplib.all_errors:
                            pass
                    raise RuntimeError(
                        f"Xbox 360 FTP size mismatch for {upload_target}: local={info['size_bytes']}, remote={remote_sz}"
                    )

                if can_rename:
                    if hasattr(ftp, "delete"):
                        try:
                            ftp.delete(final_target)
                        except ftplib.all_errors:
                            pass
                    ftp.rename(upload_target, final_target)

        return {
            "ok": True,
            "mode": "uploaded",
            "server_profile": self.server_profile,
            "host": self.host,
            "port": self.port,
            "remote_path": remote_full,
            "size_bytes": info["size_bytes"],
            "magic": info["magic"],
            "sha256": info["sha256"],
            "elapsed_s": round(time.monotonic() - started, 2),
        }

    def upload_app_directory(
        self,
        local_dir: str | Path,
        remote_app_dir: str,
        *,
        dry_run: bool = True,
        settings: Any = None,
    ) -> dict[str, Any]:
        """Upload a multi-file Xbox 360 app folder (assets first, default.xex LAST) with FATX checks."""
        _assert_not_killswitched("Xbox 360 app directory upload", settings)
        root = Path(local_dir).expanduser()
        if root.is_symlink() or not root.is_dir():
            raise FileNotFoundError(f"App directory not found (or symlink refused): {local_dir}")

        files: list[tuple[Path, str, str]] = []
        for item in sorted(root.rglob("*")):
            if item.is_symlink():
                raise ValueError(f"Refusing symlink inside Xbox 360 app directory: {item}")
            if not item.is_file():
                continue
            rel = item.relative_to(root)
            sub_dir = posixpath.join(remote_app_dir, *rel.parts[:-1]) if len(rel.parts) > 1 else remote_app_dir
            rdir, rname = validate_x360_remote_path(sub_dir, rel.name)
            inspect_x360_artifact(item, compute_sha256=False)
            files.append((item, rdir, rname))

        if not files:
            raise ValueError(f"App directory contains no files: {local_dir}")

        # Upload default.xex LAST so an interrupted transfer never leaves a half-installed launchable app.
        files.sort(key=lambda t: (1 if t[2].lower() == "default.xex" else 0, t[1], t[2]))

        results: list[dict[str, Any]] = []
        for item, rdir, rname in files:
            results.append(
                self.upload_file(item, rdir, remote_filename=rname, dry_run=dry_run, settings=settings)
            )
        return {
            "ok": True,
            "mode": "dry-run" if dry_run else "uploaded",
            "server_profile": self.server_profile,
            "host": self.host,
            "remote_app_dir": remote_app_dir,
            "files_count": len(results),
            "files": results,
        }

    def quarantine_hdd_xenon_elf(self, *, confirmed: bool = False, settings: Any = None) -> dict[str, Any]:
        """Rename stale /Hdd1/xenon.elf -> /Hdd1/xenon.elf.bak so XeLL boots USB /xenon.elf cleanly."""
        _assert_not_killswitched("Aurora FTP quarantine /Hdd1/xenon.elf", settings)
        src = "/Hdd1/xenon.elf"
        dst = "/Hdd1/xenon.elf.bak"
        if not confirmed:
            return {
                "ok": True,
                "mode": "dry-run",
                "host": self.host,
                "port": self.port,
                "action": f"RENAME {src} -> {dst}",
                "note": "Pass confirmed=True (or --confirm) to execute rename on Xbox 360.",
            }
        with self._ftp_factory() as ftp:
            ftp.connect(self.host, self.port, timeout=15.0)
            ftp.login(self.username, self.password)
            if hasattr(ftp, "set_pasv"):
                ftp.set_pasv(True)
            if hasattr(ftp, "delete"):
                try:
                    ftp.delete(dst)
                except ftplib.all_errors:
                    pass
            ftp.rename(src, dst)
        return {"ok": True, "mode": "quarantined", "host": self.host, "renamed": f"{src} -> {dst}"}

    def site_command(self, command: str, *, confirmed: bool = False, settings: Any = None) -> dict[str, Any]:
        """Issue an Aurora FTP SITE power/dashboard command (REBOOT, SHUTDOWN, or RESTART)."""
        _assert_not_killswitched(f"Aurora FTP SITE {command}", settings)
        cmd = str(command or "").strip().upper()
        if cmd not in FTP_SITE_COMMANDS:
            raise ValueError(f"Unsupported Aurora SITE command {command!r}; allowed: {sorted(FTP_SITE_COMMANDS)}")
        if not confirmed:
            return {
                "ok": True,
                "mode": "dry-run",
                "command": f"SITE {cmd}",
                "host": self.host,
                "port": self.port,
                "note": "Pass confirmed=True to execute console power/restart command.",
            }
        with self._ftp_factory() as ftp:
            ftp.connect(self.host, self.port, timeout=15.0)
            ftp.login(self.username, self.password)
            reply = ftp.sendcmd(f"SITE {cmd}")
        return {"ok": True, "mode": "executed", "command": f"SITE {cmd}", "reply": str(reply)}


class AuroraNovaClient:
    """Pure-stdlib REST client for Aurora's bundled NOVA WebUI plugin (default port 9999)."""

    def __init__(
        self,
        host: str,
        *,
        port: int = DEFAULT_NOVA_PORT,
        username: str = DEFAULT_NOVA_USER,
        password: str = DEFAULT_NOVA_PASS,
        timeout: float = 8.0,
        opener: Any = None,
    ) -> None:
        self.host = validate_private_lan_ip(host)
        self.port = int(port)
        if not 1 <= self.port <= 65535:
            raise ValueError(f"Invalid NOVA port: {self.port}")
        self.username = username or DEFAULT_NOVA_USER
        self.password = password if password is not None else DEFAULT_NOVA_PASS
        self.timeout = float(timeout)
        self._opener = opener or _LAN_OPENER
        self._token: str = ""

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _raw_request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        content_type: str = "application/json",
        auth: bool = True,
    ) -> tuple[int, bytes]:
        url = self.base_url + "/" + path.lstrip("/")
        headers: dict[str, str] = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = content_type
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
        with self._opener.open(req, timeout=self.timeout) as resp:
            status = int(getattr(resp, "status", 200))
            data = resp.read(256 * 1024)
            return status, data

    def authenticate(self, *, settings: Any = None) -> str:
        """Authenticate with NOVA (/authenticate) and cache the returned JWT token."""
        _assert_not_killswitched("Aurora NOVA authenticate", settings)
        attempts = (
            (
                urllib.parse.urlencode({"username": self.username, "password": self.password}).encode("utf-8"),
                "application/x-www-form-urlencoded",
            ),
            (
                json.dumps({"username": self.username, "password": self.password}).encode("utf-8"),
                "application/json",
            ),
        )
        last_err: Exception | None = None
        for payload, ctype in attempts:
            try:
                status, raw = self._raw_request("POST", "/authenticate", body=payload, content_type=ctype, auth=False)
                if 200 <= status < 300:
                    text = raw.decode("utf-8", errors="replace").strip()
                    token = ""
                    if text.startswith("{"):
                        parsed = json.loads(text)
                        token = str(parsed.get("token") or parsed.get("jwt") or parsed.get("access_token") or "")
                    elif text:
                        token = text.strip('"')
                    if token:
                        self._token = token
                        return token
            except Exception as exc:  # noqa: BLE001
                last_err = exc
        raise RuntimeError(f"Aurora NOVA authentication failed at {self.base_url}/authenticate: {last_err}")

    def _get_json(self, path: str, *, settings: Any = None) -> Any:
        _assert_not_killswitched(f"Aurora NOVA GET {path}", settings)
        if not self._token:
            self.authenticate(settings=settings)
        try:
            _, raw = self._raw_request("GET", path, auth=True)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                self.authenticate(settings=settings)
                _, raw = self._raw_request("GET", path, auth=True)
            else:
                raise
        text = raw.decode("utf-8", errors="replace").strip()
        return json.loads(text) if text else {}

    def get_telemetry(self, *, settings: Any = None) -> dict[str, Any]:
        """Collect read-only status from NOVA (title, temperatures, memory, system, smc)."""
        out: dict[str, Any] = {"host": self.host, "port": self.port, "reachable": False}
        self.authenticate(settings=settings)
        out["reachable"] = True
        for key, ep in (
            ("title", "/title"),
            ("temperature", "/temperature"),
            ("memory", "/memory"),
            ("system", "/system"),
            ("smc", "/smc"),
        ):
            try:
                out[key] = self._get_json(ep, settings=settings)
            except Exception as exc:  # noqa: BLE001
                out[key] = {"error": str(exc)}
        return out

    def launch_title(
        self,
        xbox_dir: str,
        executable: str = "default.xex",
        *,
        launch_type: int = 0,
        dry_run: bool = False,
        settings: Any = None,
    ) -> dict[str, Any]:
        """Remotely launch an executable on Xbox 360 via Aurora NOVA POST /title/launch."""
        _assert_not_killswitched("Aurora NOVA launch_title", settings)
        clean_exec = Path(str(executable or "").strip()).name
        if not clean_exec or clean_exec.lower() in FORBIDDEN_FILENAMES:
            raise ValueError(f"Refused unsafe executable name for NOVA launch: {executable!r}")
        clean_dir = str(xbox_dir or "").strip().rstrip("\\/")
        if not clean_dir:
            raise ValueError("xbox_dir is required (e.g. 'Hdd1:\\Apps\\MyApp' or 'Usb:\\Apps\\Garlic 360 Oracle').")

        payload = {"path": clean_dir, "exec": clean_exec, "type": int(launch_type)}
        if dry_run:
            return {"ok": True, "mode": "dry-run", "endpoint": f"{self.base_url}/title/launch", "payload": payload}

        if not self._token:
            self.authenticate(settings=settings)
        body = json.dumps(payload).encode("utf-8")
        try:
            status, raw = self._raw_request("POST", "/title/launch", body=body, content_type="application/json", auth=True)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                self.authenticate(settings=settings)
                status, raw = self._raw_request(
                    "POST", "/title/launch", body=body, content_type="application/json", auth=True
                )
            else:
                raise
        return {
            "ok": 200 <= status < 300,
            "mode": "launched",
            "status": status,
            "payload": payload,
            "response": raw.decode("utf-8", errors="replace").strip(),
        }

    def launch_oracle_launcher(
        self,
        launcher_dir: str = DEFAULT_ORACLE_LAUNCHER_DIR,
        *,
        dry_run: bool = False,
        settings: Any = None,
    ) -> dict[str, Any]:
        """Hand off from Aurora directly into Garlic 360 Oracle (XeLL Launch) -> /xenon.elf."""
        return self.launch_title(launcher_dir, "default.xex", launch_type=0, dry_run=dry_run, settings=settings)


def deliver_and_optionally_launch(
    host: str,
    local_path: str | Path,
    *,
    remote_dir: str = "/Hdd1/Apps/GarlicApp",
    remote_filename: str = "",
    ftp_port: int = DEFAULT_FTP_PORT,
    ftp_user: str = DEFAULT_FTP_USER,
    ftp_password: str = DEFAULT_FTP_PASS,
    nova_port: int = DEFAULT_NOVA_PORT,
    nova_user: str = DEFAULT_NOVA_USER,
    nova_password: str = DEFAULT_NOVA_PASS,
    launch_after_upload: bool = False,
    dry_run: bool = True,
    settings: Any = None,
    ftp_factory: Callable[[], Any] = ftplib.FTP,
    nova_opener: Any = None,
) -> dict[str, Any]:
    """High-level one-call Aurora FTP upload + optional NOVA :9999 remote launch."""
    _assert_not_killswitched("Aurora deliver_and_optionally_launch", settings)
    info = inspect_x360_artifact(local_path)
    rdir, rname = validate_x360_remote_path(remote_dir, remote_filename or info["filename"])
    xbox_dir, xbox_exec = ftp_to_xbox_path(rdir, rname)

    plan = AuroraDeliveryPlan(
        host=validate_private_lan_ip(host),
        ftp_port=int(ftp_port),
        nova_port=int(nova_port),
        local_file=info["local_file"],
        remote_dir=rdir,
        remote_filename=rname,
        xbox_launch_dir=xbox_dir,
        size_bytes=info["size_bytes"],
        sha256=info["sha256"],
        magic=info["magic"],
        launch_after_upload=bool(launch_after_upload),
        dry_run=bool(dry_run),
    )

    if dry_run:
        return {"ok": True, "mode": "dry-run", "plan": asdict(plan)}

    ftp_client = AuroraFtpClient(
        plan.host, port=plan.ftp_port, username=ftp_user, password=ftp_password, ftp_factory=ftp_factory
    )
    upload_res = ftp_client.upload_file(
        plan.local_file, plan.remote_dir, remote_filename=plan.remote_filename, dry_run=False, settings=settings
    )

    launch_res: dict[str, Any] | None = None
    if launch_after_upload and rname.lower().endswith(".xex"):
        nova = AuroraNovaClient(
            plan.host, port=plan.nova_port, username=nova_user, password=nova_password, opener=nova_opener
        )
        launch_res = nova.launch_title(xbox_dir, xbox_exec, dry_run=False, settings=settings)

    return {
        "ok": True,
        "mode": "delivered",
        "plan": asdict(plan),
        "upload": upload_res,
        "launch": launch_res,
    }


def build_aurora_repo_manifest(
    packages_dir: str | Path,
    base_url: str,
    *,
    repo_name: str = "Garlic Local Xbox 360 Repo",
) -> dict[str, Any]:
    """Build a JSON catalog for Aurora Homebrew Store / custom Lua HTTP repo scripts."""
    root = Path(packages_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Packages directory not found: {root}")
    clean_base = str(base_url or "").rstrip("/")
    items: list[dict[str, Any]] = []
    for p in sorted(root.iterdir()):
        if p.is_symlink() or not p.is_file():
            continue
        if p.name.lower() in FORBIDDEN_FILENAMES:
            continue
        if p.suffix.lower() not in (".xex", ".zip", ".elf"):
            continue
        info = inspect_x360_artifact(p)
        items.append({
            "name": p.stem,
            "filename": p.name,
            "url": f"{clean_base}/{urllib.parse.quote(p.name)}",
            "size_bytes": info["size_bytes"],
            "sha256": info["sha256"],
            "magic": info["magic"],
            "install_dir": f"Hdd1:\\Apps\\{p.stem}",
        })
    return {
        "repo": repo_name,
        "schema": "aurora-lan-repo-v1",
        "count": len(items),
        "packages": items,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Xbox 360 Aurora FTP + NOVA (:9999) delivery & remote launch helper.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_up = sub.add_parser("push", help="Upload a .xex / .elf to Aurora FTP and optionally launch via NOVA :9999")
    p_up.add_argument("--host", required=True, help="Xbox 360 LAN IP (press Back in Aurora)")
    p_up.add_argument("--file", required=True, help="Local .xex / .elf / companion file")
    p_up.add_argument("--remote-dir", default="/Hdd1/Apps/GarlicApp")
    p_up.add_argument("--remote-name", default="")
    p_up.add_argument("--ftp-port", type=int, default=DEFAULT_FTP_PORT)
    p_up.add_argument("--ftp-user", default=DEFAULT_FTP_USER)
    p_up.add_argument("--ftp-pass", default=DEFAULT_FTP_PASS)
    p_up.add_argument("--nova-port", type=int, default=DEFAULT_NOVA_PORT)
    p_up.add_argument("--nova-user", default=DEFAULT_NOVA_USER)
    p_up.add_argument("--nova-pass", default=DEFAULT_NOVA_PASS)
    p_up.add_argument("--launch", action="store_true", help="Remote-launch uploaded .xex via NOVA :9999")
    p_up.add_argument("--confirm", action="store_true", help="Execute live transfer (default is dry-run)")

    p_stat = sub.add_parser("status", help="Read live telemetry (title, temps, RAM) from Aurora NOVA :9999")
    p_stat.add_argument("--host", required=True)
    p_stat.add_argument("--nova-port", type=int, default=DEFAULT_NOVA_PORT)
    p_stat.add_argument("--nova-user", default=DEFAULT_NOVA_USER)
    p_stat.add_argument("--nova-pass", default=DEFAULT_NOVA_PASS)

    p_xell = sub.add_parser("launch-xell", help="Remotely launch Garlic 360 Oracle / XeLL Launch via NOVA :9999")
    p_xell.add_argument("--host", required=True)
    p_xell.add_argument("--xell-dir", default=DEFAULT_ORACLE_LAUNCHER_DIR)
    p_xell.add_argument("--nova-port", type=int, default=DEFAULT_NOVA_PORT)
    p_xell.add_argument("--nova-user", default=DEFAULT_NOVA_USER)
    p_xell.add_argument("--nova-pass", default=DEFAULT_NOVA_PASS)
    p_xell.add_argument("--confirm", action="store_true")

    p_hdd = sub.add_parser("quarantine-hdd-elf", help="Rename stale /Hdd1/xenon.elf -> /Hdd1/xenon.elf.bak via FTP")
    p_hdd.add_argument("--host", required=True)
    p_hdd.add_argument("--ftp-port", type=int, default=DEFAULT_FTP_PORT)
    p_hdd.add_argument("--ftp-user", default=DEFAULT_FTP_USER)
    p_hdd.add_argument("--ftp-pass", default=DEFAULT_FTP_PASS)
    p_hdd.add_argument("--confirm", action="store_true")

    p_site = sub.add_parser("site", help="Send Aurora FTP SITE REBOOT / RESTART / SHUTDOWN")
    p_site.add_argument("--host", required=True)
    p_site.add_argument("--action", choices=("REBOOT", "RESTART", "SHUTDOWN"), required=True)
    p_site.add_argument("--ftp-port", type=int, default=DEFAULT_FTP_PORT)
    p_site.add_argument("--ftp-user", default=DEFAULT_FTP_USER)
    p_site.add_argument("--ftp-pass", default=DEFAULT_FTP_PASS)
    p_site.add_argument("--confirm", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "push":
        res = deliver_and_optionally_launch(
            args.host,
            args.file,
            remote_dir=args.remote_dir,
            remote_filename=args.remote_name,
            ftp_port=args.ftp_port,
            ftp_user=args.ftp_user,
            ftp_password=args.ftp_pass,
            nova_port=args.nova_port,
            nova_user=args.nova_user,
            nova_password=args.nova_pass,
            launch_after_upload=args.launch,
            dry_run=not args.confirm,
        )
    elif args.cmd == "status":
        res = AuroraNovaClient(
            args.host, port=args.nova_port, username=args.nova_user, password=args.nova_pass
        ).get_telemetry()
    elif args.cmd == "launch-xell":
        res = AuroraNovaClient(
            args.host, port=args.nova_port, username=args.nova_user, password=args.nova_pass
        ).launch_oracle_launcher(args.xell_dir, dry_run=not args.confirm)
    elif args.cmd == "quarantine-hdd-elf":
        res = AuroraFtpClient(
            args.host, port=args.ftp_port, username=args.ftp_user, password=args.ftp_pass
        ).quarantine_hdd_xenon_elf(confirmed=args.confirm)
    else:
        res = AuroraFtpClient(
            args.host, port=args.ftp_port, username=args.ftp_user, password=args.ftp_pass
        ).site_command(args.action, confirmed=args.confirm)

    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
