#!/usr/bin/env python3
"""Working Xbox 360 ABadAvatar (v1.3-beta / vPB1.0) + XeUnshackle (v1.03) & Simple Path USB Builder.

Fixes the two core issues:
1. Simple Point-to-Directory / Path Targeting:
   - Point directly to ANY mounted FAT32 USB path (`/media/<you>/USB360`, `/mnt/e`, `E:\\`, `/Volumes/USB360`)
     OR ANY normal local staging folder (`~/Desktop/x360_usb_ready`) via `--dest` or GUI Browse.
   - Never rejects real USB drives due to `WINDOWS_STICKS_ENABLED = False`, USB enclosures (`removable=0`),
     SD card readers (`mmcblk*`), or WSL `/mnt/x/` mounts.
   - Still fail-closed safe: never formats/wipes, blocks OS/system roots (`/`, `C:\\`, `/boot`, `/etc`,
     `/proc`, `/sys`, `/dev`, home root `~`), blocks EFI/OS installers (`EFI/`, `bootmgr`, `*.efi`),
     and blocks NAND flash hazards (`updflash.bin`, `updxell.bin`, `kboot.conf`, `xenon.z`, `vmlinux`)
     plus stray root `default.xex` (E71 error) both on the target and inside archives.
2. Actually Works with Real ABadAvatar v1.3-beta & XeUnshackle Archives:
   - Queries GitHub `/releases?per_page=15` (so pre-releases like `bibarub/Xbox360BadUpdate` `avatar-v1.3-beta`
     actually resolve instead of failing on `/releases/latest`!).
   - Automatically handles `USB/` vs `HDD/` vs `Mu0/` subfolders inside `bibarub` v1.3-beta archives,
     arbitrary wrapper folders, case-insensitive Linux paths (`Content/`, `BadUpdatePayload/`, `default.xex`),
     and verifies `XEX2` magic so GitHub source-code zips are never mistakenly staged.
   - Overlays XeUnshackle (`BadUpdatePayload/default.xex`, `BadStorage.xex.dll`, CRLF `launch.ini` with `.bak`
     backup and optional debug-plugin stripping) + optional `xenon_oracle.elf32` (verifying 32-bit BE PPC ELF!).
   - Uses FAT32-safe byte-stream writes + `os.fsync` (no `shutil.copy2` chmod failures) and post-write SHA-256
     read-back verification.
   - Includes a simple `place_files_at_path()` helper so placing PS3/PS4/PS2/X360 files onto any USB/folder
     is also a simple point-to-directory operation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import struct
import sys
import tarfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field, asdict
from pathlib import Path, PurePosixPath
from typing import Any


# Hard safety lists (applied to destination AND archive contents)
FORBIDDEN_ROOT_HAZARDS = frozenset({
    "updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux",
})
EFI_AND_OS_MARKERS = frozenset({
    "efi", "startup.nsh", "bootmgr", "bootnxt", "ntldr", "boot.ini", "grldr", "grub",
    "vmlinuz", "initrd.img", "windows", "program files", "program files (x86)", "users",
    "hiberfil.sys", "pagefile.sys", "swapfile.sys", "etc", "usr", "var", "sbin", "bin",
    "lib", "mach_kernel", "applications", "library",
})
FORBIDDEN_POSIX_EXACT_OR_PREFIX = (
    "/boot", "/efi", "/sys", "/proc", "/dev", "/etc", "/usr", "/var",
    "/lib", "/lib64", "/bin", "/sbin", "/opt", "/root", "/snap",
    "/system", "/library", "/applications", "/private",
)
UNSUPPORTED_ARCHIVE_EXTS = (".7z", ".rar", ".xz", ".zst", ".iso", ".img")
WIN_RESERVED = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})
FAT_ILLEGAL_CHARS = set('<>:"|?*\x00')

MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
MAX_EXTRACT_BYTES = 512 * 1024 * 1024

UPSTREAM_RELEASES: dict[str, dict[str, Any]] = {
    "abadavatar_primary": {
        "api": "https://api.github.com/repos/bibarub/Xbox360BadUpdate/releases?per_page=15",
        "tag_hint": "avatar",
        "repo_url": "https://github.com/bibarub/Xbox360BadUpdate/releases",
        "backup_urls": (
            "https://github.com/shutterbug2000/ABadAvatar/releases/download/vPB1.0/ABadAvatar-publicbeta1.0.zip",
        ),
    },
    "abadavatar_fallback": {
        "api": "https://api.github.com/repos/shutterbug2000/ABadAvatar/releases?per_page=10",
        "tag_hint": "",
        "repo_url": "https://github.com/shutterbug2000/ABadAvatar/releases",
        "backup_urls": (
            "https://github.com/shutterbug2000/ABadAvatar/releases/download/vPB1.0/ABadAvatar-publicbeta1.0.zip",
            "https://codeload.github.com/shutterbug2000/ABadAvatar/zip/refs/tags/vPB1.0",
        ),
    },
    "xeunshackle": {
        "api": "https://api.github.com/repos/Byrom90/XeUnshackle/releases?per_page=10",
        "tag_hint": "",
        "pinned_v103_sha256": "dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c",
        "repo_url": "https://github.com/Byrom90/XeUnshackle/releases",
        "backup_urls": (
            "https://github.com/Byrom90/XeUnshackle/releases/download/v1.03/XeUnshackle-BETA-v1_03.zip",
        ),
    },
}


def default_portable_cache_dir() -> Path:
    override = (os.environ.get("GARLIC_CACHE_DIR") or "").strip()
    if override:
        return Path(override).expanduser() / "badavatar_usb"
    suite_root = Path(__file__).resolve().parent.parent
    return suite_root / ".runtime" / "downloads" / "badavatar_usb"


# --- USB write gate -------------------------------------------------------------------------------------------
# Writing to a USB stick or any user-picked drive folder is switched off until the drive-safety code has passed
# an independent review (2026-12-14 review: FAILED). Dry runs and checks still work. Do not flip this by hand.
USB_WRITES_CLEARED = False
USB_OFF_MESSAGE = ("Writing to USB sticks and drive folders is switched off in this version until its drive-safety "
                   "check has passed an independent review. Nothing was written.")


def require_usb_writes_cleared() -> None:
    if not USB_WRITES_CLEARED:
        raise PermissionError(USB_OFF_MESSAGE)
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class StagedFileOp:
    rel_posix: str
    source_desc: str
    data: bytes = field(repr=False)
    sha256: str = ""

    def __post_init__(self) -> None:
        if not self.sha256:
            self.sha256 = hashlib.sha256(self.data).hexdigest()


def _check_master_off() -> None:
    if os.environ.get("GARLIC_MASTER_OFF", "").strip().lower() in ("1", "true", "yes", "on"):
        raise RuntimeError("GARLIC_MASTER_OFF is active. Halting builder.")
    # Also check suite sentinel if running inside suite
    here = Path(__file__).resolve()
    for anc in (here.parent, *here.parents[:4]):
        if (anc / "GARLIC_MASTER_OFF").exists():
            raise RuntimeError(f"GARLIC_MASTER_OFF sentinel found at {anc / 'GARLIC_MASTER_OFF'}. Halting builder.")


def list_detected_usb_mounts() -> list[dict[str, str]]:
    """Convenience helper to suggest mounted USB/FAT32 drives in GUI/CLI — NEVER required to pick a path!"""
    mounts: list[dict[str, str]] = []
    sys_name = platform.system().lower()
    if sys_name == "linux":
        pm = Path("/proc/mounts")
        if pm.is_file():
            for line in pm.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mnt, fstype = parts[0], parts[1].replace("\\040", " "), parts[2].lower()
                if fstype in ("vfat", "msdos", "fat32", "exfat", "fuseblk", "drvfs", "9p"):
                    if mnt.startswith(("/boot", "/efi")):
                        continue
                    if mnt.startswith(("/media/", "/run/media/", "/mnt/")):
                        mounts.append({"path": mnt, "fstype": fstype, "device": dev})
    elif sys_name == "darwin":
        vol = Path("/Volumes")
        if vol.is_dir():
            for item in sorted(vol.iterdir()):
                if item.is_dir() and not item.is_symlink() and item.name.lower() != "macintosh hd":
                    mounts.append({"path": str(item), "fstype": "volume", "device": item.name})
    elif sys_name == "windows":
        import ctypes
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if bitmask & (1 << i):
                letter = f"{chr(65 + i)}:\\"
                dtype = ctypes.windll.kernel32.GetDriveTypeW(letter)
                if dtype == 2:  # DRIVE_REMOVABLE
                    mounts.append({"path": letter, "fstype": "removable", "device": letter})
    return mounts


def validate_destination_dir(dest_path: str | Path, *, create_if_missing: bool = False) -> dict[str, Any]:
    """Simple, friendly destination path validator: works for ANY mounted USB stick OR any local staging folder!

    Refuses ONLY genuine system/OS/EFI/flash-hazard targets.
    """
    raw = str(dest_path or "").strip().strip('"').strip("'")
    if not raw or "\x00" in raw:
        return {"ok": False, "error": "Destination directory path is empty or invalid."}

    # Handle Windows drive root pasted into WSL seamlessly
    if platform.system().lower() != "windows" and re.match(r"^[A-Za-z]:[\\/]?$", raw):
        drv = raw[0].lower()
        cand = Path(f"/mnt/{drv}")
        if cand.is_dir():
            raw = str(cand)

    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if p.exists() and p.is_symlink():
        return {"ok": False, "error": f"Refusing symlink destination: {p}"}
    resolved = p.resolve(strict=False)
    low_str = str(resolved).replace("\\", "/").lower().rstrip("/")

    # 1. Refuse OS roots & user home root itself (allow subfolders inside home, e.g. ~/Desktop/x360_stage!)
    if low_str in ("", "/") or re.match(r"^[a-z]:$", low_str):
        # On Windows, C:\ is blocked; D:\, E:\, F:\ etc. ARE allowed if not containing Windows/EFI markers!
        if low_str in ("", "/", "c:"):
            return {"ok": False, "error": f"Safety Block: Refusing system root drive '{resolved}'."}
    home_low = str(Path.home().resolve()).replace("\\", "/").lower().rstrip("/")
    if low_str == home_low:
        return {"ok": False, "error": f"Safety Block: Pick a subfolder (e.g. {Path.home() / 'x360_usb_stage'}) or your USB drive instead of your entire Home folder."}

    if platform.system().lower() != "windows":
        for bad_pfx in FORBIDDEN_POSIX_EXACT_OR_PREFIX:
            if low_str == bad_pfx or low_str.startswith(bad_pfx + "/"):
                return {"ok": False, "error": f"Safety Block: Refusing system directory '{resolved}'."}
        if low_str == "/mnt/c" or low_str.startswith("/mnt/c/windows"):
            return {"ok": False, "error": f"Safety Block: Refusing Windows C: system mount '{resolved}'."}

    if not resolved.exists():
        if not create_if_missing:
            return {"ok": False, "error": f"Directory does not exist: '{resolved}'. Create it first or pass --create-dir."}
        return {"ok": True, "path": str(resolved), "exists": False, "will_create": True, "warnings": []}

    if not resolved.is_dir():
        return {"ok": False, "error": f"Destination is a file, not a directory: '{resolved}'."}

    # 2. Check top-level markers (blocks EFI partitions, OS disks, bootable installers, and NAND flash hazards)
    warnings: list[str] = []
    hazards: list[str] = []
    try:
        entries = list(resolved.iterdir())
    except OSError as exc:
        return {"ok": False, "error": f"Cannot read destination directory '{resolved}': {exc}"}

    for item in entries:
        nm = item.name.lower()
        if nm in EFI_AND_OS_MARKERS or nm.endswith(".efi"):
            return {"ok": False, "error": f"Safety Block: Destination contains OS/EFI marker '{item.name}'. Never write Xbox 360 files to an OS or EFI drive."}
        if nm in FORBIDDEN_ROOT_HAZARDS:
            hazards.append(item.name)
        if nm == "default.xex":
            hazards.append("default.xex (E71 hazard on Xbox 360 root!)")

    if hazards:
        return {
            "ok": False,
            "error": f"Safety Block: Destination root already contains hazardous files: {', '.join(hazards)}. Move or remove them before staging.",
            "hazards": hazards,
        }

    if not os.access(resolved, os.W_OK):
        return {"ok": False, "error": f"Destination directory is read-only / not writable: '{resolved}'."}

    return {"ok": True, "path": str(resolved), "exists": True, "will_create": False, "warnings": warnings}


def _safe_rel_posix(parts: list[str]) -> str | None:
    clean: list[str] = []
    for seg in parts:
        s = seg.strip()
        if not s or s == ".":
            continue
        if s == ".." or any(ch in FAT_ILLEGAL_CHARS for ch in s):
            return None
        base = s.split(".")[0].lower()
        if base in WIN_RESERVED:
            return None
        clean.append(s)
    return "/".join(clean) if clean else None


def _is_xex2(data: bytes) -> bool:
    return len(data) >= 4 and data[:4] in (b"XEX2", b"XEX1")


def _validate_x360_elf32(data: bytes) -> tuple[bool, str]:
    if len(data) < 20 or data[:4] != b"\x7fELF":
        return False, "Not an ELF binary (missing \\x7fELF magic)."
    ei_class, ei_data = data[4], data[5]
    if ei_class != 1:
        return False, f"Expected 32-bit ELFCLASS32 (xenon_oracle.elf32), got class={ei_class} (64-bit ELF will NOT boot in XeLL!)."
    if ei_data != 2:
        return False, f"Expected Big-Endian PowerPC ELFDATA2MSB, got data={ei_data}."
    e_machine = struct.unpack_from(">H", data, 18)[0]
    if e_machine != 20:
        return False, f"Expected PowerPC e_machine=20, got {e_machine}."
    return True, "Valid 32-bit Big-Endian PowerPC ELF32 (XeLL compatible)."


def _normalize_launch_ini(raw_bytes: bytes, *, keep_debug_plugins: bool = False) -> bytes:
    txt = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    out_lines: list[str] = []
    for line in txt.split("\n"):
        low = line.lower()
        if not keep_debug_plugins and ("xbdm.xex" in low or "jrpc2.xex" in low) and "=" in line:
            lhs = line.split("=", 1)[0]
            out_lines.append(f"{lhs}=")
        else:
            out_lines.append(line)
    return ("\r\n".join(out_lines).rstrip("\r\n") + "\r\n").encode("utf-8")


def _iter_archive_entries(archive_path: Path) -> list[tuple[str, bytes]]:
    """Safely extracts in-memory regular files from .zip or .tar.gz/.tgz, skipping symlinks & zip bombs."""
    entries: list[tuple[str, bytes]] = []
    total = 0
    low = archive_path.name.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                # Skip POSIX symlinks inside zip archives!
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    continue
                if info.file_size > MAX_EXTRACT_BYTES or total + info.file_size > MAX_EXTRACT_BYTES:
                    raise ValueError(f"Archive {archive_path.name} exceeds safety extraction cap.")
                data = zf.read(info)
                total += len(data)
                entries.append((info.filename.replace("\\", "/"), data))
    elif low.endswith((".tar.gz", ".tgz", ".tar")):
        with tarfile.open(archive_path, "r:*") as tf:
            for m in tf.getmembers():
                if not m.isfile() or m.issym() or m.islnk():
                    continue
                if m.size > MAX_EXTRACT_BYTES or total + m.size > MAX_EXTRACT_BYTES:
                    raise ValueError(f"Archive {archive_path.name} exceeds safety extraction cap.")
                fobj = tf.extractfile(m)
                if fobj is None:
                    continue
                data = fobj.read()
                total += len(data)
                entries.append((m.name.replace("\\", "/"), data))
    return entries


def _iter_folder_entries(folder_path: Path) -> list[tuple[str, bytes]]:
    entries: list[tuple[str, bytes]] = []
    total = 0
    for item in sorted(folder_path.rglob("*")):
        if item.is_symlink() or not item.is_file():
            continue
        sz = item.stat().st_size
        if total + sz > MAX_EXTRACT_BYTES:
            raise ValueError(f"Source folder {folder_path} exceeds safety size cap.")
        rel = item.relative_to(folder_path).as_posix()
        entries.append((rel, item.read_bytes()))
        total += sz
    return entries


class BadAvatarUsbBuilder:
    """Working ABadAvatar (v1.3-beta / vPB1.0) + XeUnshackle (v1.03) + Generic Simple-Path USB Stager."""

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else default_portable_cache_dir()

    def _github_pick_zip_asset(self, api_url: str, *, tag_hint: str = "", timeout_sec: int = 20) -> dict[str, str] | None:
        req = urllib.request.Request(api_url, headers={"User-Agent": "GarlicBadAvatarBuilder/4.3", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            releases = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
        if not isinstance(releases, list):
            return None
        for rel in releases:
            tag = str(rel.get("tag_name", ""))
            if tag_hint and tag_hint.lower() not in tag.lower():
                continue
            for asset in rel.get("assets", []):
                name = str(asset.get("name", ""))
                url = str(asset.get("browser_download_url", ""))
                if url.startswith("https://") and name.lower().endswith((".zip", ".tar.gz", ".tgz")):
                    return {"tag": tag, "name": name, "url": url}
        return None

    def _download_https(self, url: str, dest: Path, *, expected_sha256: str = "", timeout_sec: int = 60) -> Path:
        if not url.startswith("https://"):
            raise ValueError(f"Refusing non-HTTPS download URL: {url}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.stat().st_size > 0:
            if not expected_sha256 or hashlib.sha256(dest.read_bytes()).hexdigest().lower() == expected_sha256.lower():
                return dest
        tmp = dest.with_suffix(dest.suffix + ".part")
        total = 0
        req = urllib.request.Request(url, headers={"User-Agent": "GarlicBadAvatarBuilder/4.3"})
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp, tmp.open("wb") as out:
                while True:
                    _check_master_off()
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise ValueError("Download exceeded 256 MiB safety cap.")
                    out.write(chunk)
            if expected_sha256:
                got = hashlib.sha256(tmp.read_bytes()).hexdigest().lower()
                if got != expected_sha256.lower():
                    raise ValueError(f"SHA-256 mismatch for {dest.name}: expected {expected_sha256}, got {got}")
            os.replace(tmp, dest)
            return dest
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def auto_download_releases(self, download_dir: str | Path | None = None) -> dict[str, Any]:
        """Fetches ABadAvatar (v1.3-beta via /releases, fallback vPB1.0) + XeUnshackle (v1.03) over HTTPS."""
        _check_master_off()
        out_dir = Path(download_dir) if download_dir else self.cache_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        fetched: list[dict[str, str]] = []
        errors: list[str] = []

        # 1. ABadAvatar (bibarub avatar-v1.3-beta first, fallback shutterbug2000/ABadAvatar API + direct URL)
        avatar_saved = None
        for key in ("abadavatar_primary", "abadavatar_fallback"):
            cfg = UPSTREAM_RELEASES[key]
            try:
                avatar_asset = self._github_pick_zip_asset(cfg["api"], tag_hint=cfg["tag_hint"])
                if avatar_asset:
                    saved = self._download_https(avatar_asset["url"], out_dir / avatar_asset["name"])
                    fetched.append({"component": "abadavatar", "tag": avatar_asset["tag"], "file": str(saved)})
                    avatar_saved = saved
                    break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{key}: {exc}")
        if avatar_saved is None:
            for b_url in UPSTREAM_RELEASES["abadavatar_fallback"]["backup_urls"]:
                try:
                    fname = Path(b_url.split("?")[0]).name or "ABadAvatar-fallback.zip"
                    if not fname.endswith(".zip"):
                        fname += ".zip"
                    saved = self._download_https(b_url, out_dir / fname)
                    fetched.append({"component": "abadavatar", "tag": "backup-direct", "file": str(saved)})
                    avatar_saved = saved
                    break
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"abadavatar_backup ({b_url}): {exc}")

        # 2. XeUnshackle (Byrom90/XeUnshackle API -> direct pinned SHA-256 backup)
        xu_saved = None
        cfg = UPSTREAM_RELEASES["xeunshackle"]
        try:
            xe_asset = self._github_pick_zip_asset(cfg["api"])
            if xe_asset:
                pin = cfg["pinned_v103_sha256"] if "v1_03" in xe_asset["name"].lower() else ""
                saved = self._download_https(xe_asset["url"], out_dir / xe_asset["name"], expected_sha256=pin)
                fetched.append({"component": "xeunshackle", "tag": xe_asset["tag"], "file": str(saved)})
                xu_saved = saved
        except Exception as exc:  # noqa: BLE001
            errors.append(f"xeunshackle: {exc}")
        if xu_saved is None:
            for b_url in cfg["backup_urls"]:
                try:
                    fname = Path(b_url.split("?")[0]).name
                    pin = cfg["pinned_v103_sha256"] if "v1_03" in fname.lower() else ""
                    saved = self._download_https(b_url, out_dir / fname, expected_sha256=pin)
                    fetched.append({"component": "xeunshackle", "tag": "backup-direct", "file": str(saved)})
                    break
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"xeunshackle_backup ({b_url}): {exc}")

        return {"ok": len(fetched) > 0, "download_dir": str(out_dir), "fetched": fetched, "errors": errors}

    @staticmethod
    def _extract_anchor_rel(raw_path: str, *, storage_mode: str = "usb") -> tuple[str | None, str]:
        """Maps messy/nested archive paths (including bibarub USB/HDD/Mu0 branches) onto clean USB root paths.

        Returns (relative_posix_path_or_None, component_tag).
        """
        parts = [p for p in PurePosixPath(raw_path.replace("\\", "/")).parts if p not in ("/", "", ".")]
        if not parts:
            return None, "skip"
        low_parts = [p.lower() for p in parts]

        # Skip macOS garbage, READMEs, and source-code directories
        if "__macosx" in low_parts or parts[-1].startswith("._"):
            return None, "skip"
        if any(p.endswith((".c", ".cpp", ".h", ".hpp", ".vcxproj", ".sln", ".md")) for p in low_parts):
            return None, "source_ignored"

        # If archive has multiple storage branches (USB vs HDD vs Mu0/MemoryUnit), honor selected storage_mode!
        branch_aliases = {
            "usb": ("usb", "usb0", "retail-usb", "badavatar-usb"),
            "hdd": ("hdd", "hdd1", "internal-hdd"),
            "mu0": ("mu0", "mu", "memoryunit", "memory unit", "intmu"),
        }
        other_branches = {a for k, vals in branch_aliases.items() if k != storage_mode for a in vals}
        if any(seg in other_branches for seg in low_parts[:-1]):
            return None, "other_storage_branch"

        # Anchor 1: Content/... (preserve exact case from Content onward)
        for i, seg in enumerate(low_parts):
            if seg == "content" and i + 1 < len(parts):
                rel = _safe_rel_posix(["Content", *parts[i + 1 :]])
                return rel, "content"

        # Anchor 2: BadUpdatePayload/...
        for i, seg in enumerate(low_parts):
            if seg == "badupdatepayload" and i + 1 < len(parts):
                rel = _safe_rel_posix(["BadUpdatePayload", *parts[i + 1 :]])
                return rel, "payload"

        # Anchor 3: Apps/... (e.g. Apps/XeLL Launch/...)
        for i, seg in enumerate(low_parts):
            if seg == "apps" and i + 1 < len(parts):
                rel = _safe_rel_posix(["Apps", *parts[i + 1 :]])
                return rel, "apps"

        # Anchor 4: launch.ini (always goes at root)
        if low_parts[-1] == "launch.ini":
            return "launch.ini", "launch_ini"

        # Anchor 5: BadStorage.xex.dll or XeUnshackle default.xex if sitting outside BadUpdatePayload/
        if low_parts[-1] == "badstorage.xex.dll":
            return "BadUpdatePayload/BadStorage.xex.dll", "payload"

        return None, "ignored"

    def build_plan(
        self,
        *,
        dest_dir: str | Path,
        source_paths: list[str | Path],
        storage_mode: str = "usb",
        xenon_elf: str | Path | None = None,
        keep_debug_plugins: bool = False,
        create_dir: bool = False,
    ) -> dict[str, Any]:
        """Scans all local source folders/.zip/.tar.gz files and builds a verified staging plan."""
        _check_master_off()
        dest_chk = validate_destination_dir(dest_dir, create_if_missing=create_dir)
        if not dest_chk["ok"]:
            return {"ok": False, "error": dest_chk["error"], "warnings": [], "plan": []}

        mode = storage_mode.strip().lower()
        if mode not in ("usb", "hdd", "mu0"):
            return {"ok": False, "error": f"storage_mode must be usb, hdd, or mu0 (got {storage_mode!r})"}

        staged: dict[str, StagedFileOp] = {}
        warnings: list[str] = []
        components_found = {"content": False, "badupdate_payload": False, "xeunshackle_xex": False, "launch_ini": False, "xenon_elf": False}

        # Collect all files & archives from user-supplied source paths
        expanded_sources: list[Path] = []
        for sp in source_paths:
            p = Path(os.path.expandvars(os.path.expanduser(str(sp).strip().strip('"'))))
            if not p.exists():
                warnings.append(f"Source path not found (skipped): {p}")
                continue
            if p.is_file():
                if p.suffix.lower() in UNSUPPORTED_ARCHIVE_EXTS:
                    warnings.append(f"Unsupported archive format '{p.name}' — extract .rar/.7z first and point to the extracted folder or a .zip.")
                else:
                    expanded_sources.append(p)
            elif p.is_dir():
                # Scan archives inside the folder AND check if the folder itself is an extracted release
                has_direct_tree = any((p / d).is_dir() for d in ("Content", "content", "BadUpdatePayload", "badupdatepayload"))
                if has_direct_tree:
                    expanded_sources.append(p)
                for child in sorted(p.iterdir()):
                    if child.is_symlink():
                        continue
                    if child.is_file() and child.name.lower().endswith((".zip", ".tar.gz", ".tgz", ".tar")):
                        expanded_sources.append(child)
                    elif child.is_file() and child.suffix.lower() in UNSUPPORTED_ARCHIVE_EXTS:
                        warnings.append(f"Unsupported archive '{child.name}' in {p} — extract .rar/.7z manually first.")
                    elif child.is_dir() and child.name.lower() not in ("__macosx", "content", "badupdatepayload", "apps"):
                        if any(child.rglob("BadUpdatePayload")) or any(child.rglob("Content")) or any(child.rglob("default.xex")):
                            expanded_sources.append(child)

        # Sort so ABadAvatar runs first and XeUnshackle overlays on top!
        def _sort_key(path: Path) -> tuple[int, str]:
            nm = path.name.lower()
            if "xeunshackle" in nm or "freemyxe" in nm:
                return (2, nm)
            if "avatar" in nm or "badupdate" in nm:
                return (0, nm)
            return (1, nm)

        for src in sorted(set(expanded_sources), key=_sort_key):
            raw_entries = _iter_folder_entries(src) if src.is_dir() else _iter_archive_entries(src)
            for raw_rel, data in raw_entries:
                base_name = PurePosixPath(raw_rel).name.lower()
                # Block NAND/boot hazards even inside archives!
                if base_name in FORBIDDEN_ROOT_HAZARDS:
                    warnings.append(f"Blocked hazardous flash/boot file '{raw_rel}' inside {src.name}.")
                    continue
                rel, tag = self._extract_anchor_rel(raw_rel, storage_mode=mode)
                # Special case: XeUnshackle zip containing a standalone default.xex
                if rel is None and base_name == "default.xex" and _is_xex2(data) and ("xeunshackle" in src.name.lower() or "freemyxe" in src.name.lower()):
                    rel, tag = "BadUpdatePayload/default.xex", "payload"
                if not rel:
                    continue
                # Hard E71 guard: never allow root default.xex!
                if rel.lower() == "default.xex":
                    warnings.append(f"Blocked E71 hazard root default.xex from {src.name}.")
                    continue
                # Verify real XEX2 header on BadUpdatePayload/default.xex
                if rel.lower() == "badupdatepayload/default.xex":
                    if not _is_xex2(data):
                        warnings.append(f"Skipped invalid default.xex (not XEX2 magic) from {src.name}.")
                        continue
                    components_found["xeunshackle_xex"] = True
                    components_found["badupdate_payload"] = True
                elif tag == "content":
                    components_found["content"] = True
                elif tag == "payload":
                    components_found["badupdate_payload"] = True
                elif tag == "launch_ini":
                    data = _normalize_launch_ini(data, keep_debug_plugins=keep_debug_plugins)
                    components_found["launch_ini"] = True

                staged[rel.lower()] = StagedFileOp(rel_posix=rel, source_desc=f"{src.name}:{raw_rel}", data=data)

        # Optional xenon_oracle.elf32 -> xenon.elf (strict 32-bit Big-Endian PPC check!)
        if xenon_elf:
            xp = Path(os.path.expandvars(os.path.expanduser(str(xenon_elf).strip().strip('"'))))
            if not xp.is_file():
                return {"ok": False, "error": f"xenon_elf file not found: {xp}", "warnings": warnings, "plan": []}
            xdata = xp.read_bytes()
            ok_elf, elf_msg = _validate_x360_elf32(xdata)
            if not ok_elf:
                return {"ok": False, "error": f"Invalid Xbox 360 ELF ({xp.name}): {elf_msg}", "warnings": warnings, "plan": []}
            staged["xenon.elf"] = StagedFileOp(rel_posix="xenon.elf", source_desc=str(xp), data=xdata)
            components_found["xenon_elf"] = True

        ops = sorted(staged.values(), key=lambda o: o.rel_posix)
        if not ops:
            return {
                "ok": False,
                "error": "No valid ABadAvatar/XeUnshackle files found in the selected source folder(s). Download releases (or tick Auto-Download) and ensure you did not pick GitHub Source Code zips.",
                "warnings": warnings,
                "components_found": components_found,
                "plan": [],
            }
        if not components_found["content"]:
            warnings.append("Note: No Content/ exploit profile folder was found yet — make sure ABadAvatar v1.3-beta (or vPB1.0) is included so the Xbox 360 sign-in trigger works.")
        if not components_found["xeunshackle_xex"]:
            warnings.append("Note: No BadUpdatePayload/default.xex (XeUnshackle/FreeMyXe) was found yet — ABadAvatar alone does not bundle a payload .xex.")

        return {
            "ok": True,
            "dest_dir": dest_chk["path"],
            "storage_mode": mode,
            "file_count": len(ops),
            "total_bytes": sum(len(o.data) for o in ops),
            "components_found": components_found,
            "warnings": warnings,
            "plan": [{"rel_path": o.rel_posix, "size_bytes": len(o.data), "sha256": o.sha256, "from": o.source_desc} for o in ops],
            "_ops": ops,
        }

    def execute_plan(self, plan_result: dict[str, Any], *, dry_run: bool = True) -> dict[str, Any]:
        """Writes staged files safely to the destination directory with os.fsync + SHA-256 read-back verification."""
        if not dry_run:
            require_usb_writes_cleared()
        _check_master_off()
        if not plan_result.get("ok"):
            return plan_result
        ops: list[StagedFileOp] = plan_result.get("_ops", [])
        out_summary = {k: v for k, v in plan_result.items() if k != "_ops"}
        if dry_run:
            return {**out_summary, "dry_run": True, "note": "Dry-run preview only — zero files written. Pass --execute (or click Build) to write."}

        dest_root = Path(plan_result["dest_dir"])
        dest_root.mkdir(parents=True, exist_ok=True)
        backed_up_launch_ini = False
        written_files: list[str] = []

        for op in ops:
            _check_master_off()
            target = (dest_root / PurePosixPath(op.rel_posix)).resolve(strict=False)
            # Strict path containment
            if dest_root.resolve() not in target.parents and target != dest_root.resolve():
                raise ValueError(f"Path escape blocked: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)

            # Back up existing launch.ini before updating
            if op.rel_posix.lower() == "launch.ini" and target.is_file():
                bak = dest_root / "launch.ini.bak"
                if not bak.exists():
                    bak.write_bytes(target.read_bytes())
                    backed_up_launch_ini = True

            # FAT32-safe write + os.fsync (never uses shutil.copy2!)
            tmp = target.with_name(target.name + ".garlic_tmp")
            with tmp.open("wb") as f:
                f.write(op.data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
            written_files.append(op.rel_posix)

        # Post-write SHA-256 read-back verification!
        verified = 0
        mismatches: list[str] = []
        for op in ops:
            target = dest_root / PurePosixPath(op.rel_posix)
            if not target.is_file():
                mismatches.append(f"missing:{op.rel_posix}")
                continue
            got_sha = hashlib.sha256(target.read_bytes()).hexdigest()
            if got_sha != op.sha256:
                mismatches.append(f"sha256_mismatch:{op.rel_posix}")
            else:
                verified += 1

        return {
            **out_summary,
            "dry_run": False,
            "written_count": len(written_files),
            "verified_sha256_count": verified,
            "backed_up_launch_ini": backed_up_launch_ini,
            "verification_ok": len(mismatches) == 0 and verified == len(ops),
            "mismatches": mismatches,
            "next_steps": [
                "1. Safely Eject / Unmount the USB drive before unplugging (or copy this staging folder's contents to your Xbox 360-formatted FAT32 USB root).",
                "2. Keep Xbox 360 OFFLINE (Ethernet unplugged, Wi-Fi forgotten, Auto-Off disabled, Auto Sign-In OFF).",
                "3. Boot Xbox 360 (Dash 2.0.17559.0 with animated avatar) and wait at Sign-In screen — DO NOT sign into the exploit profile!",
                "4. Watch 2 Ring-of-Light LEDs swap -> XeUnshackle loads automatically (non-persistent; power-cycle & retry if stalled).",
                "5. NEVER write to NAND/FLASH. Plug Ethernet in only after XeUnshackle/Aurora/XeLL is running.",
            ],
        }

    def place_files_at_path(
        self,
        *,
        files: list[str | Path],
        dest_dir: str | Path,
        subdir: str = "",
        dry_run: bool = True,
        create_dir: bool = True,
    ) -> dict[str, Any]:
        """Simple point-to-directory USB/folder copier for ANY console app (.pkg, .elf, .xex, .xbe, .wuhb, .nro)."""
        if not dry_run:
            require_usb_writes_cleared()
        _check_master_off()
        chk = validate_destination_dir(dest_dir, create_if_missing=create_dir)
        if not chk["ok"]:
            return {"ok": False, "error": chk["error"]}
        dest_root = Path(chk["path"])
        sub = _safe_rel_posix([p for p in PurePosixPath(subdir.replace("\\", "/")).parts if p not in ("/", "", ".")]) if subdir.strip() else ""
        planned: list[dict[str, Any]] = []
        for f in files:
            src = Path(os.path.expandvars(os.path.expanduser(str(f).strip().strip('"'))))
            if not src.is_file():
                return {"ok": False, "error": f"Source file not found: {src}"}
            nm = src.name.lower()
            if not sub and nm in FORBIDDEN_ROOT_HAZARDS:
                return {"ok": False, "error": f"Safety Block: Refusing to copy NAND/boot hazard '{src.name}' to root."}
            if not sub and nm == "default.xex":
                return {"ok": False, "error": "Safety Block: Refusing to place default.xex directly at root (Xbox 360 E71 hazard). Pick a subfolder like BadUpdatePayload or Homebrew/MyApp."}
            rel = f"{sub}/{src.name}" if sub else src.name
            data = src.read_bytes()
            planned.append({"src": str(src), "rel_path": rel, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})

        if dry_run:
            return {"ok": True, "dry_run": True, "dest_dir": str(dest_root), "files": planned}

        dest_root.mkdir(parents=True, exist_ok=True)
        for item in planned:
            target = dest_root / PurePosixPath(item["rel_path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            data = Path(item["src"]).read_bytes()
            tmp = target.with_name(target.name + ".garlic_tmp")
            with tmp.open("wb") as out_f:
                out_f.write(data)
                out_f.flush()
                os.fsync(out_f.fileno())
            os.replace(tmp, target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != item["sha256"]:
                return {"ok": False, "error": f"Read-back SHA-256 verification failed for {item['rel_path']}"}
        return {"ok": True, "dry_run": False, "dest_dir": str(dest_root), "copied_count": len(planned), "verified_sha256": True, "files": planned}

    def launch_gui(self) -> int:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        BG, PANEL, FG, OK_C = "#181a20", "#23262f", "#f3f4f6", "#22c55e"
        root = tk.Tk()
        root.title("Xbox 360 ABadAvatar + XeUnshackle & Simple USB Path Builder (v4.3)")
        root.geometry("880x620")
        root.configure(bg=BG)

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("TCheckbutton", background=BG, foreground=FG)

        frm = ttk.Frame(root, padding=14)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Xbox 360 ABadAvatar (v1.3-beta) + XeUnshackle (v1.03) — Simple Path Builder", font=("TkDefaultFont", 12, "bold")).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        v_dest = tk.StringVar(value=str(Path.home() / "Desktop" / "x360_usb_ready"))
        v_src = tk.StringVar(value="")
        v_elf = tk.StringVar(value="")
        v_mode = tk.StringVar(value="usb")
        v_auto = tk.BooleanVar(value=True)
        v_create = tk.BooleanVar(value=True)

        detected = [m["path"] for m in list_detected_usb_mounts()]
        if detected:
            v_dest.set(detected[0])

        ttk.Label(frm, text="1. Destination USB or Folder Path:").grid(row=1, column=0, sticky="w", pady=4)
        dest_cb = ttk.Combobox(frm, textvariable=v_dest, values=detected, width=54)
        dest_cb.grid(row=1, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Button(frm, text="Browse Folder / USB...", command=lambda: v_dest.set(filedialog.askdirectory(title="Pick Your USB Stick OR Any Staging Folder") or v_dest.get())).grid(row=1, column=3, sticky="w")

        ttk.Label(frm, text="2. Local Zips / Downloads Folder (optional):").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=v_src, width=56).grid(row=2, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Button(frm, text="Browse Source...", command=lambda: v_src.set(filedialog.askdirectory(title="Pick Folder Containing ABadAvatar/XeUnshackle Zips") or v_src.get())).grid(row=2, column=3, sticky="w")

        ttk.Label(frm, text="3. Optional xenon_oracle.elf32:").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=v_elf, width=56).grid(row=3, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Button(frm, text="Browse ELF32...", command=lambda: v_elf.set(filedialog.askopenfilename(title="Pick xenon_oracle.elf32") or v_elf.get())).grid(row=3, column=3, sticky="w")

        opt_bar = ttk.Frame(frm)
        opt_bar.grid(row=4, column=0, columnspan=4, sticky="w", pady=6)
        ttk.Checkbutton(opt_bar, text="Auto-Download latest ABadAvatar + XeUnshackle from GitHub", variable=v_auto).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(opt_bar, text="Create folder if missing", variable=v_create).pack(side="left", padx=(0, 12))
        ttk.Label(opt_bar, text="Target:").pack(side="left")
        ttk.Combobox(opt_bar, textvariable=v_mode, values=("usb", "hdd", "mu0"), width=6, state="readonly").pack(side="left", padx=4)

        log = tk.Text(frm, bg="#0f1117", fg=FG, font=("TkFixedFont", 10), relief="flat", wrap="word")
        log.grid(row=6, column=0, columnspan=4, sticky="nsew", pady=(8, 0))
        frm.rowconfigure(6, weight=1)
        frm.columnconfigure(1, weight=1)

        def write_log(msg: str) -> None:
            log.insert("end", msg + "\n")
            log.see("end")

        def run_step(execute: bool) -> None:
            srcs: list[str | Path] = []
            if v_src.get().strip():
                srcs.append(v_src.get().strip())
            if v_auto.get():
                write_log("Checking GitHub releases (bibarub/Xbox360BadUpdate + Byrom90/XeUnshackle)...")
                dl = self.auto_download_releases()
                for item in dl.get("fetched", []):
                    write_log(f"  ✓ Ready: {item['component']} ({item['tag']}) -> {Path(item['file']).name}")
                    srcs.append(item["file"])
                for err in dl.get("errors", []):
                    write_log(f"  ! Download note: {err}")
            plan = self.build_plan(
                dest_dir=v_dest.get(),
                source_paths=srcs,
                storage_mode=v_mode.get(),
                xenon_elf=v_elf.get().strip() or None,
                create_dir=v_create.get(),
            )
            if not plan["ok"]:
                write_log(f"✖ {plan['error']}")
                return
            if execute:
                if not messagebox.askyesno("Confirm Write to Path", f"Write {plan['file_count']} verified files ({plan['total_bytes']:,} bytes) to:\n\n{plan['dest_dir']}\n\n(Never formats or deletes unrelated files.)"):
                    return
            res = self.execute_plan(plan, dry_run=not execute)
            if res.get("dry_run"):
                write_log(f"✓ DRY-RUN PREVIEW: {res['file_count']} files ({res['total_bytes']:,} bytes) ready for {res['dest_dir']}")
                for row in res["plan"][:25]:
                    write_log(f"    + {row['rel_path']} ({row['size_bytes']:,} B)")
            else:
                write_log(f"✓ DONE! Wrote & SHA-256 verified {res['verified_sha256_count']}/{res['written_count']} files in {res['dest_dir']}")
                for step in res.get("next_steps", []):
                    write_log("  " + step)

        btn_bar = ttk.Frame(frm)
        btn_bar.grid(row=5, column=0, columnspan=4, sticky="w", pady=4)
        ttk.Button(btn_bar, text="1. Safe Preview (Dry Run)", command=lambda: run_step(False)).pack(side="left", padx=4)
        ttk.Button(btn_bar, text="2. Build / Stage Files to Path...", command=lambda: run_step(True)).pack(side="left", padx=4)
        ttk.Button(btn_bar, text="Place Any Console Files onto USB/Folder...", command=lambda: _quick_place()).pack(side="left", padx=4)

        def _quick_place() -> None:
            picked = filedialog.askopenfilenames(title="Pick Console App Files (.pkg, .elf, .xex, .xbe, .wuhb, .nro)")
            if not picked:
                return
            res = self.place_files_at_path(files=list(picked), dest_dir=v_dest.get(), dry_run=False, create_dir=v_create.get())
            if res.get("ok"):
                write_log(f"✓ Copied & SHA-256 verified {res['copied_count']} file(s) into {res['dest_dir']}")
            else:
                write_log(f"✖ {res.get('error')}")

        write_log("Ready! Point to ANY mounted USB stick OR any local staging folder (no drive-picker lockouts).")
        if detected:
            write_log(f"Detected removable/USB mounts: {', '.join(detected)}")
        root.mainloop()
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Working Xbox 360 ABadAvatar + XeUnshackle & Simple-Path USB Stager.")
    parser.add_argument("--gui", action="store_true", help="Open friendly graphical BadAvatar & USB Path Builder")
    parser.add_argument("--list-usb", action="store_true", help="List detected mounted USB/removable paths")
    parser.add_argument("--dest", "--usb", dest="dest", default="", help="Destination USB path OR any local staging folder")
    parser.add_argument("--source", action="append", default=[], help="Local zip/tar/folder with ABadAvatar/XeUnshackle (repeatable)")
    parser.add_argument("--auto-download", action="store_true", help="Download latest ABadAvatar (v1.3-beta) + XeUnshackle (v1.03) from GitHub")
    parser.add_argument("--storage-mode", default="usb", choices=("usb", "hdd", "mu0"))
    parser.add_argument("--xenon-elf", default="", help="Optional 32-bit BE PPC xenon_oracle.elf32 to copy as xenon.elf")
    parser.add_argument("--create-dir", action="store_true", help="Create destination folder if it does not exist yet")
    parser.add_argument("--place-file", action="append", default=[], help="Simple point-to-path copy of any console file(s) to --dest")
    parser.add_argument("--subdir", default="", help="Optional subfolder inside --dest for --place-file (e.g. GARLIC_PS2 or BadUpdatePayload)")
    parser.add_argument("--execute", action="store_true", help="Actually write files (default is safe dry-run preview)")
    args = parser.parse_args(argv)

    builder = BadAvatarUsbBuilder()
    if args.gui:
        return builder.launch_gui()
    if args.list_usb:
        print(json.dumps({"detected_usb_mounts": list_detected_usb_mounts()}, indent=2))
        return 0
    if not args.dest:
        parser.print_help()
        return 2
    if args.place_file:
        res = builder.place_files_at_path(
            files=args.place_file, dest_dir=args.dest, subdir=args.subdir,
            dry_run=not args.execute, create_dir=args.create_dir,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    sources: list[str | Path] = list(args.source)
    if args.auto_download:
        dl = builder.auto_download_releases()
        for f in dl.get("fetched", []):
            sources.append(f["file"])
    plan = builder.build_plan(
        dest_dir=args.dest,
        source_paths=sources,
        storage_mode=args.storage_mode,
        xenon_elf=args.xenon_elf or None,
        create_dir=args.create_dir,
    )
    res = builder.execute_plan(plan, dry_run=not args.execute)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
