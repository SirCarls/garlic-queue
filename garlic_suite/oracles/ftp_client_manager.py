"""Complete OOP Private-LAN Console FTP Client & Post-Upload App Installation Guide (All 8 Ethernet Consoles)."""
from __future__ import annotations

import argparse
import ftplib
import hashlib
import json
import posixpath
import re
import struct
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.queue_engine import is_private_or_loopback
from garlic_suite.oracles.ftp_delivery import (
    ALLOWED_MAGIC,
    FORBIDDEN_REMOTE_PREFIXES,
    MAGIC_OFFSETS,
    SafeFtpDeliverer,
    console_ftp_lock,
    get_remote_size_64bit,
    make_atomic_temp_name,
    read_file_head,
    stream_sha256,
)

_DEFAULT_PASSWORDS: dict[str, str] = {
    "x360": "xboxftp",
    "xbox": "xbox",
}

_CROSS_CONSOLE_BLOCKED_PORTS: dict[str, dict[int, str]] = {
    "ps3": {
        2121: "PS4 GoldHEN FTP (:2121) — PS3 webMAN MOD uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — PS3 expects FTP port 21",
    },
    "x360": {
        2121: "PS4 GoldHEN FTP (:2121) — Xbox 360 Aurora/XeXMenu uses port 21",
        8083: "PC-to-PC GLK1 relay (:8083) — Xbox 360 expects FTP port 21",
    },
    "ps4": {
        21: "PS3 webMAN MOD / Xbox 360 FTP (:21) — PS4 GoldHEN FTP uses port 2121",
        8080: "PS4 Garlic LLM API (:8080) — not an FTP port",
        8082: "PS4 Oracle HTTP (:8082) — not an FTP port",
        8083: "PC-to-PC GLK1 relay (:8083) — direct PS4 push uses GoldHEN FTP :2121",
        8091: "Host LAN Bridge (:8091) — not an FTP port",
    },
}

_FATX_ILLEGAL_CHARS = set('<>:"/\\|?*')
_X360_HAZARD_FILENAMES = frozenset({
    "updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux", "nandflash.bin", "flashdmp.bin",
})
_PS3_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_launch_ini_safety(p_local: Path) -> str | None:
    """Verify launch.ini has liveblock = true and livestrong = true (last-value-wins, ignoring comments)."""
    try:
        raw = p_local.read_bytes()
    except OSError as exc:
        return f"launch_ini_read_error:{exc}"
    if not raw or not raw.strip():
        return "empty_launch_ini_blocked"
    if len(raw) > 256 * 1024:
        return "launch_ini_too_large"
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return "launch_ini_not_utf8"
    liveblock: bool | None = None
    livestrong: bool | None = None
    for raw_line in text.splitlines():
        line = raw_line.split(";", 1)[0].split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        k, v = [part.strip().lower() for part in line.split("=", 1)]
        if k == "liveblock":
            liveblock = v in ("true", "1", "yes")
        elif k == "livestrong":
            livestrong = v in ("true", "1", "yes")
    if not (liveblock is True and livestrong is True):
        return "unsafe_launch_ini:requires_liveblock_and_livestrong_true"
    return None


@dataclass(frozen=True)
class ConsoleFtpGuide:
    console_id: str
    display_name: str
    ftp_server_app: str
    default_port: int
    default_user: str
    default_password_hint: str
    max_concurrent_streams: int
    passive_mode: bool
    allowed_extensions: tuple[str, ...]
    default_remote_dir: str
    safe_remote_dirs: tuple[str, ...]
    blocked_paths: tuple[str, ...]
    enable_ftp_steps: tuple[str, ...]
    post_upload_install_steps: tuple[str, ...]
    usb_fallback_steps: tuple[str, ...]


CONSOLE_FTP_GUIDES: dict[str, ConsoleFtpGuide] = {
    "x360": ConsoleFtpGuide(
        console_id="x360", display_name="Xbox 360 (ABadAvatar v1.3-beta + XeUnshackle v1.03 + Aurora)",
        ftp_server_app="Aurora Dashboard FTP / XeXMenu FTP", default_port=21, default_user="xboxftp",
        default_password_hint="xboxftp (configured in Aurora -> Start -> Settings -> Network -> FTP)",
        max_concurrent_streams=1, passive_mode=True, allowed_extensions=(".xex", ".elf", ".ini", ".bin"),
        default_remote_dir="/Hdd1/Homebrew/GarlicOracle/",
        safe_remote_dirs=("/Hdd1/Homebrew/", "/Hdd1/Apps/", "/Usb0/Homebrew/", "/Usb0/BadUpdatePayload/"),
        blocked_paths=("/Flash/", "/default.xex", "/Hdd1/default.xex", "/Usb0/default.xex", "/Usb0/updflash.bin", "/Usb0/updxell.bin", "/Usb0/kboot.conf", "/Usb0/xenon.z", "/Usb0/vmlinux"),
        enable_ftp_steps=(
            "1. Boot Xbox 360 OFFLINE (Ethernet unplugged) and trigger ABadAvatar v1.3-beta -> XeUnshackle v1.03.",
            "2. Once XeUnshackle/Aurora loads, plug Ethernet into your private LAN.",
            "3. In Aurora: Start -> Modules / System -> FTP Server -> Enable (Port 21, default xboxftp/xboxftp).",
        ),
        post_upload_install_steps=(
            "1. Push updated .xex into /Hdd1/Homebrew/GarlicOracle/default.xex (NEVER USB/HDD root default.xex -> E71 error!).",
            "2. NEVER write to FLASH/NAND.",
            "3. Launch from Aurora File Manager, or boot xenon_oracle.elf32 via XeLL.",
        ),
        usb_fallback_steps=("Use badavatar_usb_builder.py --dest <ANY_USB_OR_FOLDER_PATH> --auto-download --execute.",),
    ),
    "ps3": ConsoleFtpGuide(
        console_id="ps3", display_name="PlayStation 3 (HFW 4.93.1 + PS3HEN + webMAN MOD / CFW)",
        ftp_server_app="webMAN MOD FTP / multiMAN FTP", default_port=21, default_user="anonymous",
        default_password_hint="(blank — webMAN MOD accepts anonymous by default)",
        max_concurrent_streams=1, passive_mode=True, allowed_extensions=(".pkg", ".self", ".sprx", ".elf", ".txt"),
        default_remote_dir="/dev_hdd0/packages/", safe_remote_dirs=("/dev_hdd0/packages/", "/dev_hdd0/game/", "/dev_hdd0/tmp/"),
        blocked_paths=("/dev_flash/", "/dev_blind/", "/dev_rewrite/"),
        enable_ftp_steps=("1. Run 'Enable HEN' on XMB after cold boot.", "2. Verify FTP port 21 in webMAN Setup."),
        post_upload_install_steps=("1. Upload .pkg to /dev_hdd0/packages/.", "2. Install via Package Manager -> PS3 System Storage."),
        usb_fallback_steps=("Place .pkg onto FAT32 (MBR) USB root using Console Builder Studio -> Place Any Files.",),
    ),
    "ps4": ConsoleFtpGuide(
        console_id="ps4", display_name="PlayStation 4 (GoldHEN FTP :2121 + Garlic LLM v1.22 :8080)",
        ftp_server_app="GoldHEN Built-in FTP Server", default_port=2121, default_user="anonymous",
        default_password_hint="(blank — GoldHEN FTP uses anonymous on :2121)",
        max_concurrent_streams=1, passive_mode=True, allowed_extensions=(".pkg", ".elf", ".bin", ".prx"),
        default_remote_dir="/data/pkg/", safe_remote_dirs=("/data/pkg/", "/data/payloads/", "/data/homebrew/"),
        blocked_paths=("/system/", "/system_ex/", "/update/"),
        enable_ftp_steps=("1. Keep PSN/Automatic Downloads blocked (nanoDNS).", "2. Enable GoldHEN -> Server Settings -> FTP Server (:2121) and keep PS4 awake."),
        post_upload_install_steps=("1. Upload .pkg to /data/pkg/.", "2. Install via GoldHEN -> Package Installer (Package Source = Hdd or All).", "3. In Garlic LLM v1.22, press L3 on chat screen to turn on API (:8080)."),
        usb_fallback_steps=("Copy .pkg onto exFAT USB root and install via Package Installer.",),
    ),
    "ps5": ConsoleFtpGuide(
        console_id="ps5", display_name="PlayStation 5 (etaHEN FTP :2121)", ftp_server_app="etaHEN FTP Server",
        default_port=2121, default_user="anonymous", default_password_hint="(blank)", max_concurrent_streams=1,
        passive_mode=True, allowed_extensions=(".elf", ".pkg", ".bin"), default_remote_dir="/data/homebrew/",
        safe_remote_dirs=("/data/homebrew/", "/data/etaHEN/", "/data/pkg/"), blocked_paths=("/system/", "/system_ex/", "/update/"),
        enable_ftp_steps=("1. Enable Settings -> etaHEN Toolbox -> FTP Server (:2121).",),
        post_upload_install_steps=("1. Upload .elf to /data/homebrew/ or .pkg to /data/pkg/.",),
        usb_fallback_steps=("Use exFAT USB 3.0 drive via Itemzflow.",),
    ),
    "ps2": ConsoleFtpGuide(
        console_id="ps2", display_name="PlayStation 2 (FreeMCBoot + wLaunchELF PS2Net / USB)",
        ftp_server_app="wLaunchELF -> MISC -> PS2Net", default_port=21, default_user="anonymous",
        default_password_hint="(blank)", max_concurrent_streams=1, passive_mode=True,
        allowed_extensions=(".elf", ".irx", ".tsv", ".txt"), default_remote_dir="/mass/0/GARLIC_PS2/",
        safe_remote_dirs=("/mass/0/GARLIC_PS2/", "/mc/0/APPS/", "/hdd/0/"), blocked_paths=("/rom0/", "/rom1/"),
        enable_ftp_steps=("1. PS2 Slim Ethernet or Phat Sony Network Adapter -> wLaunchELF -> MISC -> PS2Net (:21).",),
        post_upload_install_steps=("1. Upload QUEUE_CHECK.ELF to /mass/0/GARLIC_PS2/ or /mc/0/APPS/.",),
        usb_fallback_steps=("Use Console Builder Studio -> Subfolder 'GARLIC_PS2' -> Place QUEUE_CHECK.ELF onto FAT32 MBR USB.",),
    ),
    "xbox": ConsoleFtpGuide(
        console_id="xbox", display_name="Original Xbox (Rocky5 / UnleashX / XBMC)", ftp_server_app="UnleashX / XBMC FTP",
        default_port=21, default_user="xbox", default_password_hint="xbox", max_concurrent_streams=1, passive_mode=True,
        allowed_extensions=(".xbe", ".bin", ".ini"), default_remote_dir="/E/Apps/GarlicOracle/",
        safe_remote_dirs=("/E/Apps/", "/F/Apps/", "/G/Apps/"), blocked_paths=("/C/", "/C/xboxdash.xbe"),
        enable_ftp_steps=("1. Boot UnleashX/XBMC on private LAN (FTP :21, user=xbox, pass=xbox).",),
        post_upload_install_steps=("1. Upload default.xbe into /E/Apps/GarlicOracle/default.xbe (NEVER touch /C/).",),
        usb_fallback_steps=("Use FATX USB (<4 GB) if Ethernet is unavailable.",),
    ),
    "wiiu": ConsoleFtpGuide(
        console_id="wiiu", display_name="Wii U (Aroma + FTPiiU Everywhere)", ftp_server_app="FTPiiU Everywhere",
        default_port=21, default_user="anonymous", default_password_hint="(blank)", max_concurrent_streams=1,
        passive_mode=True, allowed_extensions=(".wuhb", ".rpx", ".elf"), default_remote_dir="/fs/vol/external01/wiiu/apps/",
        safe_remote_dirs=("/fs/vol/external01/wiiu/apps/", "/wiiu/apps/"), blocked_paths=("/fs/vol/storage_slc/", "/fs/vol/storage_mlc/sys/"),
        enable_ftp_steps=("1. Enable Aroma FTPiiU (keep system-file access OFF).",),
        post_upload_install_steps=("1. Upload .wuhb to /fs/vol/external01/wiiu/apps/.",),
        usb_fallback_steps=("Copy .wuhb onto FAT32 SD card under sd:/wiiu/apps/.",),
    ),
    "switch": ConsoleFtpGuide(
        console_id="switch", display_name="Nintendo Switch (Atmosphere + ftpd)", ftp_server_app="ftpd",
        default_port=5000, default_user="anonymous", default_password_hint="(blank)", max_concurrent_streams=1,
        passive_mode=True, allowed_extensions=(".nro", ".nsp"), default_remote_dir="/switch/garlic_oracle/",
        safe_remote_dirs=("/switch/", "/atmosphere/contents/"), blocked_paths=("/atmosphere/package3", "/bootloader/", "/Nintendo/"),
        enable_ftp_steps=("1. Open Homebrew Menu -> launch ftpd (:5000).",),
        post_upload_install_steps=("1. Upload .nro to /switch/garlic_oracle/.",),
        usb_fallback_steps=("Copy .nro onto SD card /switch/.",),
    ),
}


class ConsoleFtpClient:
    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.killswitch = MasterKillSwitch(suite_root)

    @staticmethod
    def get_guide(console_id: str) -> ConsoleFtpGuide:
        cid = console_id.strip().lower()
        if cid not in CONSOLE_FTP_GUIDES:
            raise ValueError(f"Unknown console {console_id!r}. Supported: {sorted(CONSOLE_FTP_GUIDES)}")
        return CONSOLE_FTP_GUIDES[cid]

    def validate_transfer_plan(self, *, console_id: str, host: str, local_file: str | Path, remote_path: str = "", port: int | None = None) -> dict[str, Any]:
        self.killswitch.assert_running()
        guide = self.get_guide(console_id)
        if not is_private_or_loopback(host):
            return {"ok": False, "error": f"non_private_lan_host_blocked:{host}"}
        use_port = guide.default_port if port is None else int(port)
        blocked_ports = _CROSS_CONSOLE_BLOCKED_PORTS.get(guide.console_id, {})
        if use_port in blocked_ports:
            return {"ok": False, "error": f"cross_console_port_blocked:{use_port}:{blocked_ports[use_port]}"}
        if not (1 <= use_port <= 65535):
            return {"ok": False, "error": f"invalid_ftp_port:{use_port}"}
        p_local = Path(local_file)
        if p_local.is_symlink() or not p_local.is_file():
            return {"ok": False, "error": f"local_file_not_found:{p_local}"}
        if p_local.stat().st_size <= 0:
            return {"ok": False, "error": f"empty_local_file_blocked:{p_local.name}"}
        ext = p_local.suffix.lower()
        if ext not in guide.allowed_extensions:
            return {"ok": False, "error": f"extension_{ext}_not_allowed_for_{guide.console_id}; allowed={guide.allowed_extensions}"}
        head = read_file_head(p_local, 32)
        expected_magic = ALLOWED_MAGIC.get(ext)
        off = MAGIC_OFFSETS.get(ext, 0)
        if expected_magic and not any(head[off:].startswith(m) for m in expected_magic):
            return {"ok": False, "error": f"invalid_binary_magic_{head[:4].hex()}_for_{ext}"}

        # Console-specific binary format guards (prevent PS3/PS4 .pkg and 64-bit X360 ELF mix-ups)
        if ext == ".pkg":
            if guide.console_id == "ps3" and not head.startswith(b"\x7fPKG"):
                return {"ok": False, "error": f"wrong_console_pkg_magic:{head[:4].hex()}:ps3_requires_7f504b47"}
            if guide.console_id in ("ps4", "ps5") and not head.startswith(b"\x7fCNT"):
                return {"ok": False, "error": f"wrong_console_pkg_magic:{head[:4].hex()}:{guide.console_id}_requires_7f434e54"}

        raw_rp = (remote_path or (guide.default_remote_dir.rstrip("/") + "/" + p_local.name)).strip()
        if any(ch in raw_rp for ch in ("\x00", "\r", "\n")):
            return {"ok": False, "error": f"invalid_remote_path:{raw_rp!r}"}
        rp_slashed = raw_rp.replace("\\", "/")
        if ".." in rp_slashed.split("/") or not rp_slashed.startswith("/"):
            return {"ok": False, "error": f"invalid_remote_path:{rp_slashed}"}
        rp = posixpath.normpath(rp_slashed)
        low = rp.lower()
        for bad in (*FORBIDDEN_REMOTE_PREFIXES, *guide.blocked_paths):
            b = bad.lower().rstrip("/")
            if low == b or low.startswith(b + "/") or raw_rp.lower().startswith(bad.lower()):
                return {"ok": False, "error": f"blocked_protected_console_path:{bad}"}

        parts = [seg for seg in rp.split("/") if seg]
        fname = parts[-1] if parts else ""
        fname_low = fname.lower()

        if guide.console_id == "x360":
            if fname_low in _X360_HAZARD_FILENAMES:
                return {"ok": False, "error": f"blocked_x360_nand_boot_hazard:{fname}"}
            if fname_low == "default.xex" and len(parts) <= 2:
                return {"ok": False, "error": f"blocked_x360_root_default_xex_e71:{rp}"}
            if parts and parts[0].lower() == "hdd1":
                for seg in parts[1:]:
                    if len(seg) > 42:
                        return {"ok": False, "error": f"fatx_segment_exceeds_42_chars:{seg}"}
                    if any(ch in _FATX_ILLEGAL_CHARS for ch in seg) or seg.endswith((".", " ")):
                        return {"ok": False, "error": f"fatx_illegal_chars:{seg}"}
            if ext in (".elf", ".elf32") or fname_low == "xenon.elf":
                if len(head) < 20 or head[:4] != b"\x7fELF" or head[4] != 1 or head[5] != 2:
                    return {"ok": False, "error": "x360_requires_elf32_big_endian_ppc"}
                e_type, e_machine = struct.unpack_from(">HH", head, 16)
                if e_type != 2 or e_machine != 20:
                    return {"ok": False, "error": f"x360_requires_et_exec_em_ppc:type={e_type},mach={e_machine}"}
            if fname_low == "launch.ini":
                ini_err = _validate_launch_ini_safety(p_local)
                if ini_err:
                    return {"ok": False, "error": ini_err}
        elif guide.console_id == "ps3" and ext == ".pkg":
            if not _PS3_SAFE_PKG_RE.fullmatch(fname):
                return {"ok": False, "error": f"unsafe_ps3_pkg_filename:{fname}:use_ascii_alnum_dot_dash_underscore"}

        sha = stream_sha256(p_local)
        return {
            "ok": True, "console": guide.console_id, "host": host.strip(), "port": use_port,
            "local_file": str(p_local), "remote_path": rp, "size_bytes": p_local.stat().st_size, "sha256": sha,
            "max_streams": guide.max_concurrent_streams, "enable_ftp_steps": list(guide.enable_ftp_steps),
            "post_upload_install_steps": list(guide.post_upload_install_steps),
        }

    def test_connection(self, *, console_id: str, host: str, port: int | None = None, user: str | None = None, password: str | None = None, remote_dir: str = "", timeout_sec: int = 8, ftp_factory: Callable[[], Any] = ftplib.FTP) -> dict[str, Any]:
        self.killswitch.assert_running()
        guide = self.get_guide(console_id)
        if not is_private_or_loopback(host):
            return {"ok": False, "error": f"non_private_lan_host_blocked:{host}"}
        use_port = guide.default_port if port is None else int(port)
        use_user = guide.default_user if user is None else user
        use_pass = _DEFAULT_PASSWORDS.get(guide.console_id, "") if password is None else password
        target_dir = remote_dir or guide.default_remote_dir
        try:
            with console_ftp_lock(host):
                with ftp_factory() as ftp:
                    ftp.connect(host.strip(), use_port, timeout=timeout_sec)
                    ftp.set_pasv(guide.passive_mode)
                    welcome = ftp.getwelcome()
                    ftp.login(use_user, use_pass)
                    entries: list[str] = []
                    try:
                        entries = ftp.nlst(target_dir)[:50]
                    except ftplib.error_perm:
                        entries = []
            return {"ok": True, "console": guide.console_id, "endpoint": f"ftp://{host.strip()}:{use_port}", "welcome": welcome, "listed_dir": target_dir, "entries_preview": entries}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "console": guide.console_id, "endpoint": f"ftp://{host.strip()}:{use_port}", "error": f"{type(exc).__name__}: {exc}"}

    def _ensure_remote_dirs(self, ftp: ftplib.FTP, remote_dir: str) -> None:
        SafeFtpDeliverer._ensure_remote_dirs(ftp, remote_dir)

    def upload_file(self, *, console_id: str, host: str, local_file: str | Path, remote_path: str = "", port: int | None = None, user: str | None = None, password: str | None = None, dry_run: bool = True, create_dirs: bool = True, timeout_sec: int | None = None, ftp_factory: Callable[[], Any] = ftplib.FTP) -> dict[str, Any]:
        plan = self.validate_transfer_plan(console_id=console_id, host=host, local_file=local_file, remote_path=remote_path, port=port)
        if not plan["ok"]:
            return plan
        if dry_run:
            return {"dry_run": True, **plan, "note": "Dry-run preview only. Pass --execute after confirming."}
        guide = self.get_guide(console_id)
        use_user = guide.default_user if user is None else user
        use_pass = _DEFAULT_PASSWORDS.get(guide.console_id, "") if password is None else password
        sent_bytes = 0
        rp = plan["remote_path"]
        parent_dir, final_name = posixpath.split(rp)
        parent_dir = parent_dir or "/"
        tmp_name = make_atomic_temp_name(final_name)

        def _track(chunk: bytes) -> None:
            nonlocal sent_bytes
            self.killswitch.assert_running()
            sent_bytes += len(chunk)

        with console_ftp_lock(plan["host"]):
            with ftp_factory() as ftp:
                eff_timeout = timeout_sec if timeout_sec is not None else (900 if plan["size_bytes"] >= 100 * 1024 * 1024 else 60)
                ftp.connect(plan["host"], plan["port"], timeout=eff_timeout)
                ftp.set_pasv(guide.passive_mode)
                ftp.login(use_user, use_pass)
                if create_dirs:
                    self._ensure_remote_dirs(ftp, parent_dir)
                else:
                    ftp.cwd(parent_dir)
                try:
                    with Path(plan["local_file"]).open("rb") as f:
                        ftp.storbinary(f"STOR {tmp_name}", f, blocksize=262144, callback=_track)
                except BaseException:
                    try:
                        ftp.delete(tmp_name)
                    except Exception:  # noqa: BLE001
                        pass
                    raise
                remote_size = get_remote_size_64bit(ftp, posixpath.join(parent_dir, tmp_name), in_parent_dir=True)
                if remote_size is not None and remote_size != plan["size_bytes"]:
                    try:
                        ftp.delete(tmp_name)
                    except Exception:  # noqa: BLE001
                        pass
                    return {"ok": False, "error": f"remote_size_mismatch:{remote_size}_vs_{plan['size_bytes']}", **plan}
                try:
                    ftp.delete(final_name)
                except ftplib.error_perm:
                    pass
                ftp.rename(tmp_name, final_name)
        return {"dry_run": False, "uploaded": True, "bytes_sent": sent_bytes, "remote_size_verified": (remote_size == plan["size_bytes"]) if remote_size is not None else "Not supported by server", **plan}
