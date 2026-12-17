#!/usr/bin/env python3
"""
True One-Click USB Builder & Pre-Flight Verifier for Xbox 360:
ABadAvatar + XeUnshackle + XeLL Launch/Reloaded + Read-Only NAND Dumper + garlic-queue (FAT32).

- 100% standalone (zero garlic-queue code dependency, pure Python 3 standard library, no pip install).
- Designed for starting from absolutely nothing and getting your Xbox 360 ready for
  garlic-queue (--on x360 via XeLL Reloaded + xenon.elf) with minimal friction:
    1. ABadAvatar (bibarub/Xbox360BadUpdate v1.3 pre-release via /releases, fallback to
       shutterbug2000/ABadAvatar vPB1.0) -> Content/ + BadUpdatePayload/
       (Also supports local extracted folders and optional offline $SystemUpdate 17559.)
    2. XeUnshackle (Byrom90/XeUnshackle v1.03, SHA-256 verified) ->
       BadUpdatePayload/default.xex, BadUpdatePayload/BadStorage.xex.dll, hardened launch.ini.
    3. XeLL Launch + XeLL Reloaded (required for garlic-queue to boot xenon.elf):
         * Non-Winchester (Fat / Slim / Corona / Trinity / Jasper / Falcon):
           Apps/XeLL Launch/default.xex + official Free60Project v0.993 xell-2f.bin -> xell.bin
         * Xbox 360 E / Winchester (--360e):
           Apps/XeLL Launch/default.xex + alex-free v0.993-d4f08b4 Winchester xell.bin
    4. Simple 360 NAND Flasher v1.5b Read-Only (BadUpdate Edition, alex-free/XDK_Projects):
       Write/flash disabled in binary -> safely dumps NAND + CPUKey only (bound to Hold X).
    5. Optional garlic-queue xenon_oracle.elf32 -> xenon.elf at USB root (ELF32 PPC32 BE validated;
       explicitly catches 64-bit xenon_oracle.elf mistakes).
    6. Built-in Read-Only Pre-Flight Verifier (--verify / GUI "Verify USB" button) AND
       RFC 1918 Private-LAN Oracle Reachability Probe (--probe-oracle).
- Hardened Safety & Security Architecture:
    * NEVER formats, repartitions, or deletes unrelated files on any drive.
    * Enforces USB root targeting across Windows (GetDriveTypeW/GetVolumeInformationW),
      macOS (diskutil info), Linux (/proc/mounts + /sys/block USB/removable + st_dev match),
      and WSL (blocks /mnt/c and subfolders).
    * Refuses system drives, home/temp dirs, read-only mounts, non-FAT32 volumes, and
      bootable OS/EFI installer USB sticks (EFI/, bootmgr, .efi, etc.).
    * Blocks risky root NAND flash / boot files (updflash.bin, updxell.bin, kboot.conf,
      xenon.z, vmlinux) and stray root default.xex (E71 hazard) on USB AND inside archives.
    * Validates XEX1/XEX2 magic bytes on every staged .xex and ELF32 PowerPC magic on xenon.elf.
    * Enforces HTTPS-only downloads INCLUDING across HTTP 30x redirects, checks GitHub API
      SHA-256 asset digests + pinned SHA-256 + ZIP CRC integrity, and streams extraction
      with strict zip-bomb byte caps (128 MiB/file, 512 MiB total).
    * POSIX writes walk/create directories via dir_fd + O_NOFOLLOW (preventing symlink escapes),
      never use shutil.copy2 metadata calls on FAT32, flush every file with os.fsync, and
      verify every staged file size and magic header post-write.
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import io
import ipaddress
import json
import os
import platform
import queue
import re
import secrets
import stat
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, Iterable, List, Optional, Tuple

APP_NAME = "BadAvatar + XeUnshackle + garlic-queue One-Click USB Builder"
VERSION = "2.23.0"

GITHUB_API_UA = f"BadAvatar-XeUnshackle-OneClick/{VERSION}"
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024         # 256 MiB per downloaded archive
MAX_EXTRACTED_FILE_BYTES = 128 * 1024 * 1024   # 128 MiB per extracted file
MAX_EXTRACTED_TOTAL_BYTES = 512 * 1024 * 1024  # 512 MiB total extracted safety cap
MAX_XENON_ELF_BYTES = 64 * 1024 * 1024         # 64 MiB cap for user-supplied xenon.elf
MAX_PLANNED_FILES = 2000                       # Guard against high-file-count FAT32/inode zip bombs
FAT32_FREE_HEADROOM_BYTES = 4 * 1024 * 1024    # 4 MiB cluster/backup headroom on top of atomic tmp file

ALLOWED_GITHUB_HOSTS = (
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "codeload.github.com",
    "raw.githubusercontent.com",
)

# Verified upstream GitHub repositories & pinned direct fallbacks
BADAVATAR_PRIMARY_REPO = "bibarub/Xbox360BadUpdate"
BADAVATAR_FALLBACK_REPO = "shutterbug2000/ABadAvatar"
BADAVATAR_FALLBACK_DIRECT_URL = (
    "https://github.com/shutterbug2000/ABadAvatar/releases/download/"
    "vPB1.0/ABadAvatar-publicbeta1.0.zip"
)

XEUNSHACKLE_REPO = "Byrom90/XeUnshackle"
XEUNSHACKLE_FALLBACK_DIRECT_URL = (
    "https://github.com/Byrom90/XeUnshackle/releases/download/"
    "v1.03/XeUnshackle-BETA-v1_03.zip"
)

# XeLL Launch + Winchester-compatible XeLL Reloaded (alex-free/xell-reloaded)
XELL_WINCHESTER_REPO = "alex-free/xell-reloaded"
XELL_WINCHESTER_DIRECT_URL = (
    "https://github.com/alex-free/xell-reloaded/releases/download/"
    "v0.993-d4f08b4/xelllaunch-v0.993-d4f08b4.zip"
)

# Official non-Winchester XeLL Reloaded v0.993 (xell-2f.bin for Fat/Slim/Corona/Trinity/Jasper/Falcon)
XELL_OFFICIAL_REPO = "Free60Project/xell-reloaded"
XELL_OFFICIAL_DIRECT_URL = (
    "https://github.com/Free60Project/xell-reloaded/releases/download/"
    "v0.993/XeLL_Reloaded-2stages-v0.993.tar.gz"
)

# Read-Only Simple 360 NAND Flasher v1.5b (BadUpdate Edition — dump-only, cannot flash/brick)
NAND_FLASHER_RO_REPO = "alex-free/XDK_Projects"
NAND_FLASHER_RO_DIRECT_URL = (
    "https://github.com/alex-free/XDK_Projects/releases/download/"
    "v1.5b/simple-360-nand-flasher-v1.5b-read-only.zip"
)

# Official SHA-256 published on Byrom90/XeUnshackle v1.03 release page
KNOWN_SHA256: Dict[str, str] = {
    "xeunshackle-beta-v1_03.zip": "dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c",
}

# Risky files that must NEVER exist at USB root before or during staging
BLOCKED_ROOT_FILES = frozenset({
    "updflash.bin",
    "updxell.bin",
    "kboot.conf",
    "xenon.z",
    "vmlinux",
})

# Markers indicating an OS drive or bootable OS/EFI installer USB stick
DANGEROUS_USB_MARKERS = frozenset({
    "efi",
    "startup.nsh",
    "bootmgr",
    "bootnxt",
    "ntldr",
    "boot.ini",
    "grldr",
    "grub",
    "vmlinuz",
    "initrd.img",
    "windows",
    "program files",
    "program files (x86)",
    "system32",
    "etc",
    "usr",
    "var",
    "bin",
    "sbin",
    "applications",
    "library",
    "system",
})

# Source-code / repo-metadata extensions never copied to an Xbox 360 USB
# Note: .dll is intentionally NOT skipped (BadStorage.xex.dll is required by XeUnshackle v1.03+)
SKIP_EXTENSIONS = (
    ".c",
    ".cpp",
    ".cc",
    ".h",
    ".hpp",
    ".py",
    ".rs",
    ".go",
    ".java",
    ".cs",
    ".sln",
    ".vcxproj",
    ".gitignore",
    ".gitattributes",
    ".bat",
    ".sh",
    ".md",
)

OPTIONAL_DEBUG_PLUGINS = frozenset({
    "xbdm.xex",
    "jrpc2.xex",
})

FAT32_ILLEGAL_CHARS_RE = re.compile(r'[\x00-\x1f<>:"\\|?*]')
FAT32_RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})

RFC1918_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)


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


def _is_trusted_github_https_url(url: str) -> bool:
    if not url.startswith("https://"):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None:
        return False
    if port is not None and port != 443:
        return False
    host = (parsed.hostname or "").lower()
    return host in ALLOWED_GITHUB_HOSTS


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow GitHub release redirects ONLY to trusted GitHub HTTPS hosts, stripping Authorization cross-host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_str = str(newurl)
        if not _is_trusted_github_https_url(new_str):
            raise urllib.error.URLError(f"Refused untrusted or non-HTTPS redirect to {newurl!r}")
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            old_host = (urllib.parse.urlsplit(req.full_url).hostname or "").lower()
            new_host = (urllib.parse.urlsplit(new_str).hostname or "").lower()
            if old_host != new_host:
                new_req.remove_header("Authorization")
                new_req.unredirected_hdrs.pop("Authorization", None)
        return new_req


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never follow redirects on local LAN probes."""

    def redirect_request(self, *args, **kwargs):
        return None


_HTTPS_OPENER = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())



@dataclass(frozen=True)
class MotherboardProfile:
    id: str
    display_name: str
    console_family: str
    xell_variant: str  # "official_0993", "winchester_d4f08b4", or "both"
    identify_hint: str
    notes: str


MOTHERBOARD_PROFILES: Dict[str, MotherboardProfile] = {
    "auto": MotherboardProfile(
        id="auto",
        display_name="Unsure / Universal Safe (Stages Both XeLL Builds)",
        console_family="All Xbox 360 models",
        xell_variant="both",
        identify_hint="Best if you haven't checked your motherboard yet — XeUnshackle shows your exact board on screen.",
        notes=(
            "Stages official XeLL Reloaded v0.993 as default (Xenon/Zephyr/Opus/Falcon/Jasper/Trinity/Corona) "
            "AND Winchester XeLL Reloaded v0.993-d4f08b4 on Hold Y (late 360 E Winchester)."
        ),
    ),
    "xenon": MotherboardProfile(
        id="xenon",
        display_name="Xenon (Original Phat, No HDMI, 2005-2007)",
        console_family="Xbox 360 Phat",
        xell_variant="official_0993",
        identify_hint="No HDMI port; 12V 16.5A (203W PSU); 16MB NAND.",
        notes="Uses official Free60Project XeLL Reloaded v0.993 (xell-2f.bin).",
    ),
    "zephyr": MotherboardProfile(
        id="zephyr",
        display_name="Zephyr (Original Phat, Early HDMI, 2007)",
        console_family="Xbox 360 Phat",
        xell_variant="official_0993",
        identify_hint="Has HDMI; 12V 16.5A (203W PSU); 16MB NAND.",
        notes="Uses official Free60Project XeLL Reloaded v0.993 (xell-2f.bin).",
    ),
    "opus": MotherboardProfile(
        id="opus",
        display_name="Opus (Phat Service Replacement, No HDMI)",
        console_family="Xbox 360 Phat",
        xell_variant="official_0993",
        identify_hint="No HDMI port; 12V 14.2A (175W PSU); 16MB NAND.",
        notes="Uses official Free60Project XeLL Reloaded v0.993 (xell-2f.bin).",
    ),
    "falcon": MotherboardProfile(
        id="falcon",
        display_name="Falcon (Original Phat, HDMI, 2007-2008)",
        console_family="Xbox 360 Phat",
        xell_variant="official_0993",
        identify_hint="Has HDMI; 12V 14.2A (175W PSU); 16MB NAND.",
        notes="Uses official Free60Project XeLL Reloaded v0.993 (xell-2f.bin).",
    ),
    "jasper": MotherboardProfile(
        id="jasper",
        display_name="Jasper / Tonasket (Original Phat, HDMI, 2008-2010)",
        console_family="Xbox 360 Phat",
        xell_variant="official_0993",
        identify_hint="Has HDMI; 12V 12.1A (150W PSU); 16MB/256MB/512MB NAND.",
        notes="Strictly uses official v0.993 xell-2f.bin (Winchester build is reported broken on Jasper v3).",
    ),
    "trinity": MotherboardProfile(
        id="trinity",
        display_name="Trinity (Xbox 360 S Slim, 10.83A, 2010-mid 2011)",
        console_family="Xbox 360 S",
        xell_variant="official_0993",
        identify_hint="12V 10.83A on rear label; 16MB NAND (+ optional 4GB USB module).",
        notes="Uses official Free60Project XeLL Reloaded v0.993 (xell-2f.bin).",
    ),
    "corona": MotherboardProfile(
        id="corona",
        display_name="Corona / Stingray (360 S 9.6A & Early 360 E before ~Aug 2014)",
        console_family="Xbox 360 S / Early 360 E",
        xell_variant="official_0993",
        identify_hint="12V 9.6A; 360 S (mid 2011+) or 360 E (MFR before ~2014-08-14); 16MB or 4GB eMMC.",
        notes=(
            "Uses official Free60Project XeLL Reloaded v0.993 (xell-2f.bin, includes Corona HDMI). "
            "On 4GB eMMC units, keep ABadAvatar on FAT32 USB rather than stressing the internal 4GB eMMC."
        ),
    ),
    "winchester": MotherboardProfile(
        id="winchester",
        display_name="Winchester (Late Xbox 360 E, MFR ~Aug 2014+, Bare Die APU)",
        console_family="Xbox 360 E (Late)",
        xell_variant="winchester_d4f08b4",
        identify_hint="Xbox 360 E manufactured ~2014-08-14 or later (500GB E models are Winchester); bare die XCGPU.",
        notes=(
            "Requires Winchester-compatible XeLL Reloaded (alex-free v0.993-d4f08b4). "
            "Official 2021 v0.993 xell-2f.bin will NOT boot on Winchester."
        ),
    ),
}


def resolve_motherboard(board: str = "auto", x360_e_winchester: bool = False) -> MotherboardProfile:
    key = (board or "").strip().lower()
    if x360_e_winchester and key in ("", "auto"):
        key = "winchester"
    if not key:
        key = "auto"
    aliases = {
        "phat": "jasper",
        "fat": "jasper",
        "tonasket": "jasper",
        "kronos": "jasper",
        "slim": "corona",
        "360s": "corona",
        "stingray": "corona",
        "360e": "winchester",
        "e": "winchester",
        "unsure": "auto",
        "all": "auto",
        "universal": "auto",
    }
    key = aliases.get(key, key)
    if key not in MOTHERBOARD_PROFILES:
        valid = ", ".join(MOTHERBOARD_PROFILES.keys())
        raise ValueError(f"Unknown Xbox 360 motherboard {board!r}. Valid options: {valid}")
    return MOTHERBOARD_PROFILES[key]


@dataclass
class DetectedUSB:
    path: Path
    label: str
    fs_type: str
    free_bytes: Optional[int] = None
    has_x360_name_txt: bool = False

    def display(self) -> str:
        free_str = f"{self.free_bytes / (1024 ** 3):.1f} GB free" if self.free_bytes is not None else "size unknown"
        lbl = f" [{self.label}]" if self.label else ""
        x360 = " [Xbox360 FAT32]" if self.has_x360_name_txt else ""
        return f"{self.path}{lbl}{x360} ({self.fs_type}, {free_str})"


@dataclass
class PlannedCopy:
    rel_dest: str
    size_bytes: int
    role: str  # "badavatar", "xeunshackle", "xell_launch", "nand_dumper_ro", "xenon_elf", "system_update"
    source_path: Optional[Path] = None
    inline_bytes: Optional[bytes] = None
    archive_path: Optional[Path] = None
    archive_member: Optional[str] = None
    archive_kind: Optional[str] = None  # "zip" or "tar"


@dataclass
class BuildPlan:
    usb_root: Path
    cache_dir: Path
    copies: List[PlannedCopy] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    badavatar_source: str = ""
    xeunshackle_source: str = ""
    xell_source: str = ""
    nand_dumper_source: str = ""
    system_update_source: str = ""
    board_id: str = "auto"
    xenon_elf_staged: bool = False
    auto_boot_xell: bool = False

    @property
    def total_bytes(self) -> int:
        return sum(max(0, c.size_bytes) for c in self.copies)


def default_cache_dir() -> Path:
    """Return a portable download/staging folder inside the suite (.runtime/downloads) or GARLIC_CACHE_DIR."""
    override = (os.environ.get("GARLIC_CACHE_DIR") or "").strip()
    if override:
        return Path(override).expanduser() / "badavatar_unshackled"
    suite_root = Path(__file__).resolve().parent.parent
    portable = suite_root / ".runtime" / "downloads" / "badavatar_unshackled"
    try:
        portable.mkdir(parents=True, exist_ok=True)
        return portable
    except OSError:
        base = os.environ.get("GARLIC_QUEUE_HOME") or os.environ.get("XDG_CACHE_HOME") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base).expanduser() / "badavatar_unshackled"
        return suite_root / ".local_state" / "badavatar_unshackled"


def clean_temp_downloads(cache_dir: Path) -> int:
    """Remove leftover partial (.part / tmp*) download artifacts inside cache_dir without deleting verified archives."""
    removed = 0
    if not cache_dir.is_dir():
        return 0
    for item in cache_dir.iterdir():
        low = item.name.lower()
        if item.is_file() and (low.endswith(".part") or low.startswith(".tmp") or low.endswith(".tmp")):
            try:
                item.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def validate_repo_slug(repo: str) -> str:
    cleaned = repo.strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", cleaned):
        raise ValueError(f"Invalid GitHub repository slug: {repo!r} (expected 'owner/repo').")
    return cleaned


def _github_headers() -> Dict[str, str]:
    hdrs = {
        "User-Agent": GITHUB_API_UA,
        "Accept": "application/vnd.github+json",
    }
    tok = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if tok:
        hdrs["Authorization"] = f"Bearer {tok}"
    return hdrs


def _http_get_json_any(url: str, timeout: int = 20) -> Any:
    if not _is_trusted_github_https_url(url):
        raise ValueError(f"Refused untrusted or non-HTTPS API URL: {url!r}")
    req = urllib.request.Request(url, headers=_github_headers())
    with _HTTPS_OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read(5 * 1024 * 1024).decode("utf-8", errors="replace")
    return json.loads(raw)


def _open_read_nofollow(path: Path) -> BinaryIO:
    """Open a local regular file for reading without following symlinks (POSIX O_NOFOLLOW)."""
    if path.is_symlink():
        raise ValueError(f"Refused symlink source file: {path}")
    if os.name == "posix" and hasattr(os, "O_NOFOLLOW"):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"Refused non-regular source file: {path}")
            return os.fdopen(fd, "rb")
        except Exception:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise
    if not path.is_file():
        raise ValueError(f"Refused non-regular source file: {path}")
    return open(path, "rb")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(1 << 20)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest().lower()


def _safe_cache_filename(raw_name: str) -> str:
    base = Path(str(raw_name).replace("\\", "/")).name.strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"Refused unsafe download filename: {raw_name!r}")
    return cleaned


def _verify_archive_integrity_safe(path: Path, display_name: str) -> Tuple[bool, str]:
    """
    Validate ZIP/TAR structure and zip-bomb bounds BEFORE running CRC decompression
    so a maliciously compressed bomb cannot exhaust CPU or memory during verification.
    """
    low = display_name.lower()
    max_entries = MAX_PLANNED_FILES * 2
    if low.endswith(".zip"):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                infos = zf.infolist()
                if not infos:
                    return False, f"ZIP archive {display_name} is empty."
                if len(infos) > max_entries:
                    return False, f"ZIP archive {display_name} exceeds entry safety cap ({len(infos)} > {max_entries})."
                total_uncomp = 0
                for info in infos:
                    if info.file_size > MAX_EXTRACTED_FILE_BYTES:
                        return False, f"ZIP member {info.filename!r} exceeds per-file cap ({info.file_size:,} bytes)."
                    total_uncomp += max(0, int(info.file_size))
                    if total_uncomp > MAX_EXTRACTED_TOTAL_BYTES:
                        return False, f"ZIP archive {display_name} exceeds total uncompressed cap ({total_uncomp:,} bytes)."
                bad_member = zf.testzip()
                if bad_member is not None:
                    return False, f"Corrupt ZIP member {bad_member!r} in {display_name}."
            return True, "OK"
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            return False, f"Archive {display_name} is not a valid ZIP: {exc}"
    if low.endswith((".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar")):
        try:
            with tarfile.open(path, "r:*") as tf:
                members = tf.getmembers()
                if not members:
                    return False, f"TAR archive {display_name} is empty."
                if len(members) > max_entries:
                    return False, f"TAR archive {display_name} exceeds entry safety cap ({len(members)} > {max_entries})."
                total_uncomp = 0
                for m in members:
                    if m.size > MAX_EXTRACTED_FILE_BYTES:
                        return False, f"TAR member {m.name!r} exceeds per-file cap ({m.size:,} bytes)."
                    total_uncomp += max(0, int(m.size))
                    if total_uncomp > MAX_EXTRACTED_TOTAL_BYTES:
                        return False, f"TAR archive {display_name} exceeds total uncompressed cap ({total_uncomp:,} bytes)."
            return True, "OK"
        except (tarfile.TarError, OSError) as exc:
            return False, f"Archive {display_name} is not a valid TAR: {exc}"
    return False, f"Unsupported archive type: {display_name}"


def _http_download_file(
    url: str,
    dest_file: Path,
    timeout: int = 45,
    expected_sha256: Optional[str] = None,
) -> int:
    if not _is_trusted_github_https_url(url):
        raise ValueError(f"Refused untrusted or non-HTTPS download URL: {url!r}")
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    if dest_file.is_symlink() or (dest_file.exists() and dest_file.is_dir()):
        raise ValueError(f"Refused unsafe download destination (symlink or directory): {dest_file}")
    tmp_file = dest_file.with_name(f".dl_{os.getpid()}_{secrets.token_hex(4)}.part")
    if tmp_file.is_symlink():
        raise ValueError(f"Refused symlink temp download path: {tmp_file}")
    req = urllib.request.Request(url, headers={"User-Agent": GITHUB_API_UA})
    written = 0
    tmp_fd = -1
    try:
        open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            open_flags |= os.O_NOFOLLOW
        tmp_fd = os.open(tmp_file, open_flags, 0o600)
        with _HTTPS_OPENER.open(req, timeout=timeout) as resp, os.fdopen(tmp_fd, "wb") as out:
            tmp_fd = -1
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_DOWNLOAD_BYTES:
                    raise ValueError(f"Download exceeded safety cap ({MAX_DOWNLOAD_BYTES} bytes): {url}")
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())

        if written == 0:
            raise ValueError(f"Downloaded empty 0-byte file from {url}")

        # Verify against pinned SHA-256 or GitHub API digest if available
        want_sha = (expected_sha256 or "").strip().lower()
        if want_sha.startswith("sha256:"):
            want_sha = want_sha.split(":", 1)[1].strip()
        pinned_sha = KNOWN_SHA256.get(dest_file.name.lower())
        if pinned_sha:
            want_sha = pinned_sha

        if want_sha:
            actual_sha = _sha256_file(tmp_file)
            if actual_sha != want_sha:
                raise ValueError(
                    f"SHA-256 mismatch for {dest_file.name}: expected {want_sha}, got {actual_sha}"
                )

        ok_arc, arc_err = _verify_archive_integrity_safe(tmp_file, dest_file.name)
        if not ok_arc:
            raise ValueError(arc_err)

        tmp_file.replace(dest_file)
        return written
    finally:
        if tmp_fd >= 0:
            with contextlib.suppress(OSError):
                os.close(tmp_fd)
        if tmp_file.exists() or tmp_file.is_symlink():
            with contextlib.suppress(OSError):
                tmp_file.unlink()


def pick_release_asset(
    release_obj: dict,
    prefer_keywords: Iterable[str] = (),
    avoid_keywords: Iterable[str] = (),
) -> Optional[Tuple[str, str, str]]:
    """
    Pick the best downloadable binary archive asset (.zip / .tar.*) from a GitHub release object.
    Returns (asset_name, download_url, digest_str) or None.
    """
    if not isinstance(release_obj, dict) or release_obj.get("draft"):
        return None
    assets = release_obj.get("assets")
    if not isinstance(assets, list) or not assets:
        return None

    tag = str(release_obj.get("tag_name") or "").lower()
    rel_name = str(release_obj.get("name") or "").lower()
    prefs = [k.lower() for k in prefer_keywords]
    avoids = [k.lower() for k in avoid_keywords]

    candidates: List[Tuple[int, str, str, str]] = []
    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "").strip()
        url = str(a.get("browser_download_url") or "").strip()
        digest = str(a.get("digest") or "").strip()
        low = name.lower()
        if not name or not url or not _is_trusted_github_https_url(url):
            continue
        if not low.endswith((".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar")):
            continue
        if re.search(r"\bsource\b", low) and not any(p in low for p in prefs):
            continue

        score = 0
        combined = f"{tag} {rel_name} {low}"
        for idx, kw in enumerate(prefs):
            if kw in low:
                score += (len(prefs) - idx) * 15
            elif kw in combined:
                score += (len(prefs) - idx) * 8
        for kw in avoids:
            if kw in low:
                score -= 20
        if low.endswith(".zip"):
            score += 3
        if any(bad in low for bad in ("debug", "tools", "sdk")):
            score -= 10
        candidates.append((score, name, url, digest))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1].lower()))
    return candidates[0][1], candidates[0][2], candidates[0][3]


def find_best_github_asset(
    repo: str,
    prefer_keywords: Iterable[str] = (),
    avoid_keywords: Iterable[str] = (),
    require_any_keyword: Iterable[str] = (),
    fetcher: Optional[Callable[[str], Any]] = None,
) -> Optional[Tuple[str, str, str, str]]:
    """
    Query /releases?per_page=20 (which includes pre-releases like bibarub avatar-v1.3-beta).
    Returns (tag_name, asset_name, download_url, digest) or None.
    """
    if fetcher is None:
        fetcher = _http_get_json_any
    safe_repo = validate_repo_slug(repo)
    list_url = f"https://api.github.com/repos/{safe_repo}/releases?per_page=20"
    data = fetcher(list_url)
    releases: List[dict] = []
    if isinstance(data, list):
        releases = [r for r in data if isinstance(r, dict) and not r.get("draft")]
    elif isinstance(data, dict):
        releases = [data]

    req_kws = [k.lower() for k in require_any_keyword]
    for rel in releases:
        tag = str(rel.get("tag_name") or "")
        title = str(rel.get("name") or "")
        if req_kws:
            hay = f"{tag} {title}".lower()
            asset_names = " ".join(
                str(a.get("name") or "").lower()
                for a in (rel.get("assets") or [])
                if isinstance(a, dict)
            )
            if not any(k in hay or k in asset_names for k in req_kws):
                continue
        picked = pick_release_asset(rel, prefer_keywords=prefer_keywords, avoid_keywords=avoid_keywords)
        if picked:
            return tag, picked[0], picked[1], picked[2]
    return None


def _is_valid_cached_archive(path: Path, expected_sha256: Optional[str] = None) -> bool:
    if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
        return False
    want_sha = (expected_sha256 or "").strip().lower()
    if want_sha.startswith("sha256:"):
        want_sha = want_sha.split(":", 1)[1].strip()
    pinned = KNOWN_SHA256.get(path.name.lower())
    if pinned:
        want_sha = pinned
    if want_sha:
        try:
            if _sha256_file(path) != want_sha:
                return False
        except OSError:
            return False
    ok_arc, _err = _verify_archive_integrity_safe(path, path.name)
    return ok_arc


def _download_with_cache(
    cache_dir: Path,
    cache_filename: str,
    url: str,
    label: str,
    log: Callable[[str], None],
    downloader: Callable[..., int],
    expected_sha256: Optional[str] = None,
) -> Optional[Path]:
    safe_name = _safe_cache_filename(cache_filename)
    cache_resolved = cache_dir.resolve()
    out_path = (cache_resolved / safe_name).resolve()
    if out_path.parent != cache_resolved:
        raise ValueError(f"Refused cache filename escaping cache_dir: {cache_filename!r}")
    if _is_valid_cached_archive(out_path, expected_sha256=expected_sha256):
        log(f"[DOWNLOAD] Using verified cache for {label}: {out_path.name}")
        return out_path
    try:
        log(f"[DOWNLOAD] Downloading {label} -> {safe_name}...")
        try:
            n = downloader(url, out_path, expected_sha256=expected_sha256)
        except TypeError:
            n = downloader(url, out_path)
        sha_note = " (SHA-256 verified)" if (expected_sha256 or KNOWN_SHA256.get(safe_name.lower())) else ""
        log(f"[DOWNLOAD] Saved {out_path.name} ({n:,} bytes){sha_note}")
        return out_path
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        log(f"[WARN] Download failed for {label}: {exc}")
        return None


def auto_download_packages(
    cache_dir: Path,
    include_xell: bool = True,
    xell_variant: str = "both",
    include_nand_dumper: bool = True,
    log: Optional[Callable[[str], None]] = None,
    fetcher: Optional[Callable[[str], Any]] = None,
    downloader: Optional[Callable[..., int]] = None,
) -> Dict[str, Optional[Path]]:
    if log is None:
        log = lambda _m: None
    if fetcher is None:
        fetcher = _http_get_json_any
    if downloader is None:
        downloader = _http_download_file

    cache_dir.mkdir(parents=True, exist_ok=True)
    result: Dict[str, Optional[Path]] = {
        "badavatar": None,
        "xeunshackle": None,
        "xell_launch": None,
        "xell_official": None,
        "nand_dumper_ro": None,
    }

    # 1) ABadAvatar
    avatar_attempts = [
        (
            "ABadAvatar 1.3 (bibarub)",
            BADAVATAR_PRIMARY_REPO,
            ("usb", "avatar", "1.3", "badavatar"),
            ("hdd", "mu0", "intmu", "memory", "source"),
            ("avatar",),
        ),
        (
            "ABadAvatar (shutterbug2000)",
            BADAVATAR_FALLBACK_REPO,
            ("abadavatar", "avatar", "beta"),
            ("source",),
            (),
        ),
    ]
    for label, repo, prefs, avoids, reqs in avatar_attempts:
        log(f"[DOWNLOAD] Checking {label} ({repo})...")
        try:
            found = find_best_github_asset(
                repo,
                prefer_keywords=prefs,
                avoid_keywords=avoids,
                require_any_keyword=reqs,
                fetcher=fetcher,
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
            log(f"[WARN] Could not query {label}: {exc}")
            found = None
        if found:
            tag, asset_name, dl_url, digest = found
            got = _download_with_cache(
                cache_dir, f"badavatar__{asset_name}", dl_url, f"{label} ({tag})", log, downloader, expected_sha256=digest
            )
            if got is not None:
                result["badavatar"] = got
                break

    if result["badavatar"] is None:
        result["badavatar"] = _download_with_cache(
            cache_dir,
            "badavatar__ABadAvatar-publicbeta1.0.zip",
            BADAVATAR_FALLBACK_DIRECT_URL,
            "ABadAvatar vPB1.0 (direct fallback)",
            log,
            downloader,
        )

    # 2) XeUnshackle
    log(f"[DOWNLOAD] Checking XeUnshackle ({XEUNSHACKLE_REPO})...")
    try:
        found_xu = find_best_github_asset(
            XEUNSHACKLE_REPO,
            prefer_keywords=("xeunshackle", "unshackle", "beta"),
            avoid_keywords=("source",),
            fetcher=fetcher,
        )
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        log(f"[WARN] Could not query XeUnshackle: {exc}")
        found_xu = None

    if found_xu:
        tag, asset_name, dl_url, digest = found_xu
        result["xeunshackle"] = _download_with_cache(
            cache_dir, asset_name, dl_url, f"XeUnshackle ({tag})", log, downloader, expected_sha256=digest
        )

    if result["xeunshackle"] is None:
        result["xeunshackle"] = _download_with_cache(
            cache_dir,
            "XeUnshackle-BETA-v1_03.zip",
            XEUNSHACKLE_FALLBACK_DIRECT_URL,
            "XeUnshackle v1.03 (pinned SHA-256)",
            log,
            downloader,
        )

    # 3) XeLL Launch + XeLL Reloaded (needed for garlic-queue to boot xenon.elf)
    if include_xell:
        log(f"[DOWNLOAD] Checking XeLL Launch ({XELL_WINCHESTER_REPO})...")
        try:
            found_xl = find_best_github_asset(
                XELL_WINCHESTER_REPO,
                prefer_keywords=("xelllaunch", "xell", "0.993"),
                avoid_keywords=("source",),
                fetcher=fetcher,
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
            log(f"[WARN] Could not query {XELL_WINCHESTER_REPO}: {exc}")
            found_xl = None

        if found_xl:
            tag, asset_name, dl_url, digest = found_xl
            result["xell_launch"] = _download_with_cache(
                cache_dir, f"xelllaunch__{asset_name}", dl_url, f"XeLL Launch ({tag})", log, downloader, expected_sha256=digest
            )
        if result["xell_launch"] is None:
            result["xell_launch"] = _download_with_cache(
                cache_dir,
                "xelllaunch__xelllaunch-v0.993-d4f08b4.zip",
                XELL_WINCHESTER_DIRECT_URL,
                "XeLL Launch v0.993-d4f08b4 (direct)",
                log,
                downloader,
            )

        if xell_variant in ("official_0993", "both"):
            log(f"[DOWNLOAD] Checking official XeLL Reloaded v0.993 ({XELL_OFFICIAL_REPO})...")
            try:
                found_xo = find_best_github_asset(
                    XELL_OFFICIAL_REPO,
                    prefer_keywords=("xell_reloaded", "2stages", "0.993"),
                    avoid_keywords=("source",),
                    fetcher=fetcher,
                )
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
                log(f"[WARN] Could not query {XELL_OFFICIAL_REPO}: {exc}")
                found_xo = None

            if found_xo:
                tag, asset_name, dl_url, digest = found_xo
                result["xell_official"] = _download_with_cache(
                    cache_dir, f"xellofficial__{asset_name}", dl_url, f"XeLL Reloaded ({tag})", log, downloader, expected_sha256=digest
                )
            if result["xell_official"] is None:
                result["xell_official"] = _download_with_cache(
                    cache_dir,
                    "xellofficial__XeLL_Reloaded-2stages-v0.993.tar.gz",
                    XELL_OFFICIAL_DIRECT_URL,
                    "XeLL Reloaded v0.993 (direct)",
                    log,
                    downloader,
                )

    # 4) Simple 360 NAND Flasher v1.5b Read-Only (BadUpdate Edition)
    if include_nand_dumper:
        log(f"[DOWNLOAD] Checking Simple 360 NAND Flasher Read-Only ({NAND_FLASHER_RO_REPO})...")
        try:
            found_nf = find_best_github_asset(
                NAND_FLASHER_RO_REPO,
                prefer_keywords=("read-only", "nand-flasher", "simple-360"),
                avoid_keywords=("source",),
                require_any_keyword=("read-only", "nand"),
                fetcher=fetcher,
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
            log(f"[WARN] Could not query {NAND_FLASHER_RO_REPO}: {exc}")
            found_nf = None

        if found_nf:
            tag, asset_name, dl_url, digest = found_nf
            result["nand_dumper_ro"] = _download_with_cache(
                cache_dir, f"nandflasher_ro__{asset_name}", dl_url, f"Simple 360 NAND Flasher RO ({tag})", log, downloader, expected_sha256=digest
            )
        if result["nand_dumper_ro"] is None:
            result["nand_dumper_ro"] = _download_with_cache(
                cache_dir,
                "nandflasher_ro__simple-360-nand-flasher-v1.5b-read-only.zip",
                NAND_FLASHER_RO_DIRECT_URL,
                "Simple 360 NAND Flasher v1.5b Read-Only (direct)",
                log,
                downloader,
            )

    return result


def validate_xell_bin_header(header: bytes, size_bytes: int, label: str) -> Tuple[bool, str]:
    """
    Sanity-check a XeLL Reloaded binary (xell.bin / xell-2f.bin):
      - Size must be between 16 KiB and 4 MiB (real 2-stage XeLL images are ~256 KiB).
      - Must NOT be an HTML error page, plain ASCII text, ZIP, GZIP, ELF, or XEX file.
    """
    if size_bytes < 16 * 1024 or size_bytes > 4 * 1024 * 1024:
        return False, f"Refused {label}: unexpected XeLL binary size ({size_bytes:,} bytes; expected 16 KiB..4 MiB)."
    if len(header) < 4:
        return False, f"Refused {label}: header too short."
    bad_magics = (b"XEX2", b"XEX1", b"\x7fELF", b"PK\x03\x04", b"\x1f\x8b", b"<!DO", b"<htm", b"<HTM", b"{\"")
    if any(header.startswith(m) for m in bad_magics):
        return False, f"Refused {label}: file starts with non-XeLL header {header[:4]!r}."
    return True, f"{label}: valid XeLL binary ({size_bytes:,} bytes)"


def validate_xex_magic_bytes(header: bytes, label: str) -> Tuple[bool, str]:
    """Verify Xbox 360 XEX1 / XEX2 magic header on staged .xex executables."""
    if len(header) < 4:
        return False, f"{label} is too small (< 4 bytes) to be a valid Xbox 360 XEX."
    if header[:4] in (b"XEX2", b"XEX1"):
        return True, f"{label}: valid {header[:4].decode('ascii')} executable"
    return (
        False,
        f"Refused {label}: magic bytes {header[:4]!r} are not XEX1/XEX2 "
        "(corrupt download, HTML error page, or non-Xbox 360 binary).",
    )


def validate_xenon_elf_file(path: Path) -> Tuple[bool, str]:
    """
    Validate a user-supplied garlic-queue xenon_oracle.elf32 / xenon.elf binary.
    XeLL Reloaded accepts:
      - Uncompressed 32-bit Big-Endian PowerPC ELF (\x7fELF, class=1, data=2, e_machine=0x0014)
      - Gzip-compressed ELF (\x1f\x8b)
    Explicitly catches 64-bit PowerPC ELF64 (xenon_oracle.elf) with an actionable hint.
    """
    if not path.exists():
        return False, f"xenon.elf path does not exist: {path}"
    if path.is_symlink():
        return False, f"Refused symlink xenon.elf: {path}"
    if not path.is_file():
        return False, f"xenon.elf path is not a regular file: {path}"
    try:
        sz = path.stat().st_size
        if sz < 20:
            return False, f"xenon.elf is too small ({sz} bytes) to be a valid binary."
        if sz > MAX_XENON_ELF_BYTES:
            return False, f"xenon.elf ({sz:,} bytes) exceeds {MAX_XENON_ELF_BYTES:,}-byte safety limit."
        with open(path, "rb") as f:
            hdr = f.read(52)
    except OSError as exc:
        return False, f"Cannot read xenon.elf ({path}): {exc}"

    is_gz = hdr[:2] == b"\x1f\x8b"
    elf_hdr = hdr
    if is_gz:
        try:
            with gzip.GzipFile(filename=str(path), mode="rb") as gzf:
                elf_hdr = gzf.read(52)
        except (OSError, EOFError, ValueError) as exc:
            return False, f"Refused {path.name}: corrupt gzip archive ({exc})."
        if len(elf_hdr) < 20:
            return False, f"Refused {path.name}: gzipped payload is too small to be a valid ELF."

    if elf_hdr[:4] == b"\x7fELF":
        elf_class = elf_hdr[4]
        elf_endian = elf_hdr[5]
        e_type = int.from_bytes(elf_hdr[16:18], "big")
        e_machine = int.from_bytes(elf_hdr[18:20], "big")
        if elf_class == 1 and elf_endian == 2 and e_machine == 20:
            if e_type != 2:
                return (
                    False,
                    f"Refused {path.name}: PowerPC ELF32 is not an executable (e_type={e_type}, expected ET_EXEC=2). "
                    "Do not stage an unlinked .o object file or shared library as xenon.elf.",
                )
            entry = int.from_bytes(elf_hdr[24:28], "big") if len(elf_hdr) >= 28 else 0
            kind_lbl = "gzipped ELF32" if is_gz else "ELF32"
            return True, f"Valid 32-bit Big-Endian PowerPC {kind_lbl} ({path.name} -> xenon.elf, entry 0x{entry:08x}, {sz:,} bytes)"
        if elf_class == 2 and elf_endian == 2 and e_machine == 21:
            return (
                False,
                f"Refused {path.name}: this is a 64-bit PowerPC ELF (ELF64, likely xenon_oracle.elf). "
                "XeLL Reloaded CANNOT run 64-bit ELF64 — select the 32-bit xenon_oracle.elf32 file instead "
                "(the builder automatically saves it as xenon.elf on the USB root).",
            )
        return (
            False,
            f"Refused {path.name}: ELF header is not 32-bit Big-Endian PowerPC "
            f"(class={elf_class}, endian={elf_endian}, machine={e_machine}). "
            "XeLL Reloaded requires a 32-bit Big-Endian PowerPC ELF32 (xenon_oracle.elf32) or gzipped ELF32.",
        )
    return False, f"Refused {path.name}: not a valid PowerPC ELF32 or gzipped PowerPC ELF32 file."


def _normalize_rel(raw: str) -> str:
    cleaned = raw.replace("\x00", "").replace("\\", "/")
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if parts and len(parts[0]) == 2 and parts[0][0].isalpha() and parts[0][1] == ":":
        parts = parts[1:]
    return "/".join(parts)


def _validate_rel_safety(rel: str) -> Optional[str]:
    norm = _normalize_rel(rel)
    if not norm:
        return "Empty relative destination path."
    parts = norm.split("/")
    for seg in parts:
        if seg in ("..", "."):
            return f"Blocked unsafe path traversal: {rel!r}"
        if FAT32_ILLEGAL_CHARS_RE.search(seg):
            return f"Blocked FAT32-illegal character in path segment {seg!r} ({rel!r})."
        if seg.endswith((" ", ".")):
            return f"Blocked FAT32-invalid trailing space/dot in {seg!r} ({rel!r})."
        stem = seg.split(".", 1)[0].lower()
        if stem in FAT32_RESERVED_NAMES:
            return f"Blocked reserved FAT32/Windows device filename {seg!r} ({rel!r})."

    leaf_low = parts[-1].lower()
    if leaf_low in ("updflash.bin", "updxell.bin"):
        return (
            f"Blocked risky NAND flash image {rel!r}: NAND flash files must never be "
            "staged onto a non-persistent ABadAvatar/BadUpdate USB stick."
        )
    if len(parts) == 1:
        if leaf_low in BLOCKED_ROOT_FILES:
            return (
                f"Blocked risky root file {parts[0]!r}: root NAND flash/boot images can "
                "flash NAND or hijack boot unintentionally."
            )
        if leaf_low == "default.xex":
            return (
                "Blocked stray root default.xex: under Bad Update / ABadAvatar, "
                "default.xex belongs inside BadUpdatePayload/ (root default.xex risks E71)."
            )
    return None


def _is_windows_system_drive(resolved: Path) -> bool:
    if os.name != "nt":
        return False
    drive = resolved.drive.upper()
    sys_drive = (os.environ.get("SystemDrive") or "C:").upper()
    return drive == sys_drive or drive == "C:"


def _windows_drive_info(root_str: str) -> Tuple[Optional[int], str, str]:
    if os.name != "nt":
        return None, "", ""
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        root = root_str if root_str.endswith("\\") else root_str + "\\"
        dtype = int(k32.GetDriveTypeW(root))
        vol_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        ok = k32.GetVolumeInformationW(
            root, vol_buf, len(vol_buf), None, None, None, fs_buf, len(fs_buf)
        )
        return dtype, (fs_buf.value if ok else ""), (vol_buf.value if ok else "")
    except Exception:
        return None, "", ""


def _unescape_proc_mount(raw: str) -> str:
    return (
        raw.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _linux_block_is_usb_or_removable(dev_path: str) -> bool:
    """
    Strictly verify a Linux /dev/... block device is a removable or USB-attached disk.
    Resolves /dev/disk/by-* symlinks and FAILS CLOSED (returns False) if /sys/block/<blk>
    cannot be verified (e.g., /dev/mapper/*, /dev/dm-*, /dev/loop*, RAID, or virtual devices).
    """
    if not dev_path.startswith("/dev/"):
        return False
    real_dev = os.path.realpath(dev_path)
    if not real_dev.startswith("/dev/"):
        return False
    name = Path(real_dev).name
    if name.startswith(("loop", "dm-", "md", "ram", "zram")):
        return False
    blk = re.sub(r"p\d+$", "", name) if re.search(r"(mmcblk\d+|nvme\d+n\d+)p\d+$", name) else re.sub(r"\d+$", "", name)
    sys_blk = Path("/sys/block") / blk
    if not sys_blk.exists():
        return False
    rem_file = sys_blk / "removable"
    with contextlib.suppress(OSError):
        if rem_file.exists() and rem_file.read_text().strip() == "1":
            return True
    with contextlib.suppress(OSError):
        if "/usb" in os.path.realpath(str(sys_blk)).lower():
            return True
    return False


def _wsl_windows_drive_check(drive_letter: str) -> Tuple[Optional[bool], str]:
    """
    On WSL 2, query Windows (read-only) to verify that /mnt/<letter> is a REMOVABLE FAT32 drive,
    preventing accidental writes to internal fixed NTFS drives like /mnt/d.
    Returns (is_safe_removable_fat32_or_None_on_probe_err, detail_msg).
    """
    letter = drive_letter.strip().rstrip(":").upper()
    if not re.fullmatch(r"[A-Z]", letter):
        return False, f"Invalid Windows drive letter: {drive_letter!r}"
    if letter == "C":
        return False, "Refused Windows system drive C:."
    ps = shutil.which("powershell.exe")
    if not ps:
        return None, "Cannot verify WSL /mnt drive type (powershell.exe unavailable)."
    script = (
        f"$d = Get-CimInstance Win32_LogicalDisk -Filter \"DeviceID='{letter}:'\"; "
        "if (-not $d) { Write-Output 'MISSING' } "
        "else { Write-Output ($d.DriveType.ToString() + '|' + [string]$d.FileSystem) }"
    )
    try:
        out = subprocess.check_output(
            [ps, "-NoProfile", "-NonInteractive", "-Command", script],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=6,
        ).strip()
    except Exception as exc:
        return None, f"Could not verify Windows drive {letter}: from WSL ({exc})."
    if not out or out == "MISSING" or "|" not in out:
        return False, f"Windows drive {letter}: not found or inaccessible."
    dtype_s, fs_s = out.split("|", 1)
    fs_u = fs_s.strip().upper()
    if dtype_s.strip() != "2":
        return False, f"Refused non-removable Windows drive {letter}: (DriveType={dtype_s.strip()})."
    if fs_u not in ("FAT32", "FAT"):
        return False, f"Refused Windows drive {letter}: formatted as {fs_u!r} (not FAT32)."
    return True, f"Verified removable FAT32 Windows drive {letter}:"


def _macos_volume_info(target: Path) -> Tuple[Optional[bool], Optional[bool], Optional[bool], str]:
    if platform.system().lower() != "darwin":
        return None, None, None, ""
    try:
        out = subprocess.check_output(
            ["diskutil", "info", str(target)], text=True, stderr=subprocess.DEVNULL, timeout=6
        )
    except Exception:
        return None, None, None, ""

    low = out.lower()
    is_ext = (
        ("removable media:" in low and "removable" in low)
        or ("device location:" in low and "external" in low)
        or ("protocol:" in low and "usb" in low)
    )
    is_fat32 = "ms-dos fat32" in low or "fat32" in low
    is_ro = "read-only volume:" in low and "yes" in low.split("read-only volume:", 1)[1].splitlines()[0]
    mnt = ""
    for line in out.splitlines():
        if line.strip().lower().startswith("mount point:"):
            mnt = line.split(":", 1)[1].strip()
            break
    return is_ext, is_fat32, is_ro, mnt


def _has_x360_name_txt(usb_root: Path) -> bool:
    with contextlib.suppress(OSError):
        return any(e.name.lower() == "name.txt" and e.is_file() for e in usb_root.iterdir())
    return False


def detect_fat32_usb_drives() -> List[DetectedUSB]:
    found: List[DetectedUSB] = []
    sys_name = platform.system().lower()

    if sys_name == "windows" or os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(512)
            length = ctypes.windll.kernel32.GetLogicalDriveStringsW(len(buf), buf)
            drives = [d for d in buf.value[:length].split("\x00") if d]
            for d in drives:
                p = Path(d)
                if _is_windows_system_drive(p):
                    continue
                dtype, fs_name, label = _windows_drive_info(d)
                if dtype != 2 or fs_name.upper() not in ("FAT32", "FAT"):
                    continue
                ok, _msg, free_b = validate_existing_fat32_usb(p, check_writable=False)
                if ok:
                    found.append(
                        DetectedUSB(
                            path=p,
                            label=label,
                            fs_type=fs_name.upper(),
                            free_bytes=free_b,
                            has_x360_name_txt=_has_x360_name_txt(p),
                        )
                    )
        except Exception:
            pass
        return found

    if sys_name == "darwin":
        vols = Path("/Volumes")
        if vols.is_dir():
            for entry in sorted(vols.iterdir(), key=lambda x: x.name.lower()):
                if entry.is_symlink() or not entry.is_dir():
                    continue
                is_ext, is_fat32, is_ro, _mnt = _macos_volume_info(entry)
                if not (is_ext and is_fat32) or is_ro:
                    continue
                ok, _msg, free_b = validate_existing_fat32_usb(entry, check_writable=False)
                if ok:
                    found.append(
                        DetectedUSB(
                            path=entry,
                            label=entry.name,
                            fs_type="FAT32",
                            free_bytes=free_b,
                            has_x360_name_txt=_has_x360_name_txt(entry),
                        )
                    )
        return found

    proc_mounts = Path("/proc/mounts")
    if proc_mounts.exists():
        seen_paths: set[str] = set()
        with contextlib.suppress(OSError):
            for line in proc_mounts.read_text(encoding="utf-8", errors="replace").splitlines():
                cols = line.split()
                if len(cols) < 4:
                    continue
                dev, mnt_raw, fstype, opts_raw = cols[0], cols[1], cols[2].lower(), cols[3]
                if "ro" in opts_raw.split(",") or fstype not in ("vfat", "fat", "fat32", "msdos", "drvfs", "9p"):
                    continue
                mnt = _unescape_proc_mount(mnt_raw)
                if mnt in seen_paths:
                    continue
                if fstype in ("drvfs", "9p"):
                    m_drv = re.match(r"^/mnt/([a-zA-Z])(?:/|$)", mnt)
                    if not m_drv or m_drv.group(1).upper() == "C":
                        continue
                    ok_wsl, _ = _wsl_windows_drive_check(m_drv.group(1))
                    if ok_wsl is not True:
                        continue
                elif not dev.startswith("/dev/") or not _linux_block_is_usb_or_removable(dev):
                    continue
                p = Path(mnt)
                ok, _msg, free_b = validate_existing_fat32_usb(p, check_writable=False)
                if ok:
                    seen_paths.add(mnt)
                    found.append(
                        DetectedUSB(
                            path=p,
                            label=p.name,
                            fs_type="FAT32",
                            free_bytes=free_b,
                            has_x360_name_txt=_has_x360_name_txt(p),
                        )
                    )
    return found


def validate_existing_fat32_usb(usb_path: Path, check_writable: bool = True) -> Tuple[bool, str, Optional[int]]:
    if not usb_path.exists():
        return False, f"USB path does not exist: {usb_path}", None
    if not usb_path.is_dir():
        return False, f"USB path is not a folder/drive: {usb_path}", None
    if usb_path.is_symlink():
        return False, f"Refused symlink USB path: {usb_path}", None

    resolved = usb_path.resolve()
    allow_tmpfs = os.environ.get("BADAVATAR_ALLOW_TMPFS") == "1"

    if os.name == "nt":
        if _is_windows_system_drive(resolved):
            return False, f"Refused Windows system drive {resolved}: select your removable FAT32 USB drive.", None
        anchor = Path(resolved.anchor)
        dtype, fs_name, _lbl = _windows_drive_info(str(anchor))
        if dtype is None:
            return False, f"Could not verify drive type for {anchor} (fail-closed): select a mounted removable FAT32 USB drive.", None
        if dtype != 2:
            return False, f"Refused non-removable drive {anchor}: select a removable FAT32 USB flash drive.", None
        if not fs_name:
            return False, f"Could not verify filesystem for {anchor} (fail-closed): ensure it is formatted as FAT32.", None
        if fs_name.upper() not in ("FAT32", "FAT"):
            return False, f"Drive {anchor} is formatted as {fs_name!r}, not FAT32. Format as FAT32 first.", None
        if resolved != anchor:
            return (
                False,
                f"Select the root of your USB drive ({anchor}), not a subfolder ({resolved}): "
                "Xbox 360 requires Content/ and BadUpdatePayload/ at the USB root.",
                None,
            )
    else:
        if resolved == Path(resolved.anchor):
            return False, f"Refused filesystem root {resolved}: pick your mounted FAT32 USB drive.", None

        res_posix = resolved.as_posix()
        low_posix = res_posix.lower()
        if low_posix == "/mnt/c" or low_posix.startswith("/mnt/c/"):
            return False, f"Refused Windows system drive path {resolved}: select your removable FAT32 USB drive.", None

        pseudo_roots = (
            "/proc", "/sys", "/dev", "/boot", "/etc", "/usr", "/var",
            "/bin", "/sbin", "/opt", "/srv", "/System", "/Library", "/Applications",
        )
        if any(res_posix == p or res_posix.startswith(p + "/") for p in pseudo_roots):
            return False, f"Refused system/virtual directory {resolved}: select your mounted FAT32 USB drive.", None
        if res_posix in ("/tmp", "/var/tmp") or (
            (res_posix.startswith("/tmp/") or res_posix.startswith("/var/tmp/")) and not allow_tmpfs
        ):
            return False, f"Refused temp directory {resolved}: select your mounted FAT32 USB drive.", None

        if platform.system().lower() == "darwin" and not allow_tmpfs:
            is_ext, is_fat32, is_ro, mnt = _macos_volume_info(resolved)
            if is_ext is None or is_fat32 is None or not mnt:
                return False, f"Could not verify macOS volume properties for {resolved} via diskutil (fail-closed).", None
            if is_ro:
                return False, f"Volume {resolved} is mounted read-only.", None
            if not is_ext:
                return False, f"Refused internal/non-removable macOS volume {resolved}: pick an external FAT32 USB drive.", None
            if not is_fat32:
                return False, f"Volume {resolved} is not formatted as MS-DOS (FAT32). Format as FAT32 first.", None
            if resolved != Path(mnt).resolve():
                return (
                    False,
                    f"Select the root of your USB drive ({mnt}), not a subfolder ({resolved}): "
                    "Xbox 360 requires Content/ and BadUpdatePayload/ at the USB root.",
                    None,
                )

    with contextlib.suppress(OSError):
        if resolved == Path.home().resolve():
            return False, f"Refused home directory {resolved}: select your FAT32 USB drive.", None

    try:
        entries = list(resolved.iterdir())
    except OSError as exc:
        return False, f"Cannot read USB folder {resolved}: {exc}", None

    for entry in entries:
        low = entry.name.lower()
        if low in DANGEROUS_USB_MARKERS or low.endswith(".efi"):
            return (
                False,
                f"Refused target {resolved}: found OS/EFI boot marker {entry.name!r}. "
                "Verify you selected your Xbox 360 FAT32 USB stick, not an OS/installer drive.",
                None,
            )
        if low in BLOCKED_ROOT_FILES:
            return (
                False,
                f"Refused target {resolved}: risky NAND/boot file {entry.name!r} is already on the USB root. "
                "Remove it first so XeLL cannot flash NAND or hijack boot accidentally.",
                None,
            )
        if low == "default.xex":
            return (
                False,
                f"Refused target {resolved}: stray default.xex found at USB root (E71 hazard under Bad Update/ABadAvatar). "
                "Remove root default.xex first (XeUnshackle belongs inside BadUpdatePayload/).",
                None,
            )

    proc_mounts = Path("/proc/mounts")
    if proc_mounts.exists():
        try:
            mount_text = proc_mounts.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return False, f"Could not read /proc/mounts to verify USB safety (fail-closed): {exc}", None

        best_mount = ""
        best_dev = ""
        best_fstype = ""
        best_opts: List[str] = []
        target_str = str(resolved).rstrip("/") or "/"
        for line in mount_text.splitlines():
            cols = line.split()
            if len(cols) < 4:
                continue
            mnt = _unescape_proc_mount(cols[1])
            mnt_clean = mnt.rstrip("/") or "/"
            if target_str == mnt_clean or target_str.startswith((mnt_clean if mnt_clean == "/" else mnt_clean + "/")):
                # >= ensures the topmost (last) mount wins when autofs + vfat share the same mountpoint
                if len(mnt_clean) >= len(best_mount):
                    best_mount = mnt_clean
                    best_dev = cols[0]
                    best_fstype = cols[2].lower()
                    best_opts = cols[3].split(",")

        if not best_mount:
            return False, f"Could not resolve mount entry for {resolved} in /proc/mounts (fail-closed).", None
        if "ro" in best_opts:
            return False, f"USB mount {best_mount} is read-only. Remount writable and retry.", None
        allowed_fs = {"vfat", "fat", "fat32", "msdos", "drvfs", "9p"}
        if allow_tmpfs:
            allowed_fs.add("tmpfs")
        if not best_fstype or best_fstype not in allowed_fs:
            return (
                False,
                f"Mount {best_mount} uses filesystem {best_fstype!r} instead of FAT32. "
                "Format the USB stick as FAT32 first (e.g., on the Xbox 360 under Settings -> System -> Storage).",
                None,
            )
        if not allow_tmpfs:
            if best_fstype in ("drvfs", "9p"):
                # WSL 2 Windows mount: verify the underlying Windows drive is removable FAT32 (blocks /mnt/d NTFS etc.)
                m_drv = re.match(r"^/mnt/([a-zA-Z])(?:/|$)", best_mount)
                if not m_drv:
                    return False, f"Refused unverified WSL mount {best_mount}: use a mounted removable FAT32 USB drive.", None
                ok_wsl, wsl_msg = _wsl_windows_drive_check(m_drv.group(1))
                if ok_wsl is not True:
                    return False, f"{wsl_msg} (fail-closed).", None
            elif not best_dev.startswith("/dev/") or not _linux_block_is_usb_or_removable(best_dev):
                return False, f"Refused non-removable or non-block mount {best_mount} ({best_dev}): select your USB drive.", None
            if target_str != best_mount:
                return (
                    False,
                    f"Select the root of your USB drive ({best_mount}), not a subfolder ({resolved}): "
                    "Xbox 360 requires Content/ and BadUpdatePayload/ at the USB root.",
                    None,
                )
            try:
                if os.stat(resolved).st_dev != os.stat(best_mount).st_dev:
                    return False, f"Device number mismatch at {resolved} vs mount {best_mount}.", None
            except OSError as exc:
                return False, f"Could not stat {resolved} for mount verification: {exc}", None

    if check_writable:
        probe = resolved / f".badavatar_probe_{os.getpid()}_{secrets.token_hex(4)}.tmp"
        pfd = -1
        try:
            pflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                pflags |= os.O_NOFOLLOW
            pfd = os.open(probe, pflags, 0o600)
            with os.fdopen(pfd, "wb") as f:
                pfd = -1
                f.write(b"ok")
                f.flush()
                os.fsync(f.fileno())
            probe.unlink(missing_ok=True)
        except OSError as exc:
            if pfd >= 0:
                with contextlib.suppress(OSError):
                    os.close(pfd)
            with contextlib.suppress(OSError):
                if probe.exists() and not probe.is_symlink():
                    probe.unlink()
            return False, f"USB path {resolved} is not writable: {exc}", None

    free_bytes: Optional[int] = None
    with contextlib.suppress(OSError):
        free_bytes = int(shutil.disk_usage(resolved).free)

    mode_txt = "writable FAT32 USB target" if check_writable else "FAT32 USB target (read-only check)"
    return True, f"Verified {mode_txt}: {resolved}", free_bytes


def format_usb_preview(usb_path: Path) -> str:
    """Summarize the target USB drive (path, free space, top-level items) for confirmation prompts."""
    resolved = usb_path.resolve()
    free_str = "unknown"
    with contextlib.suppress(OSError):
        du = shutil.disk_usage(resolved)
        free_str = f"{du.free / (1024 ** 3):.2f} GB free / {du.total / (1024 ** 3):.2f} GB total"
    top_items: List[str] = []
    with contextlib.suppress(OSError):
        for e in sorted(resolved.iterdir(), key=lambda x: x.name.lower())[:12]:
            top_items.append(e.name + ("/" if e.is_dir() else ""))
    items_str = ", ".join(top_items) if top_items else "(empty)"
    x360_hint = " (Xbox 360 name.txt detected)" if _has_x360_name_txt(resolved) else ""
    return f"Target USB: {resolved}{x360_hint}\nSpace: {free_str}\nCurrent top-level items: {items_str}"


def _should_skip_doc_or_source(rel: str) -> bool:
    low = rel.lower()
    parts = low.split("/")
    if "__macosx" in parts:
        return True
    base = parts[-1]
    if base.startswith(".") or base in ("thumbs.db", "desktop.ini"):
        return True
    if low.endswith(SKIP_EXTENSIONS):
        return True
    if base.startswith(("readme", "license", "changelog")):
        return True
    return False


def _read_source_entries(source_path: Path, warnings: List[str]) -> List[dict]:
    """
    Read file entries from a .zip, .tar*, OR extracted folder (skipping symlinks/devices).
    """
    entries: List[dict] = []
    if source_path.is_dir():
        root_res = source_path.resolve()
        for dirpath, dirnames, filenames in os.walk(root_res, followlinks=False):
            # Prune symlinked subdirectories so we never traverse outside source_path
            kept_dirs: List[str] = []
            for d in sorted(dirnames):
                dp = Path(dirpath) / d
                if dp.is_symlink():
                    warnings.append(f"Skipped symlink directory in folder {source_path.name!r}: {d}")
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fn in sorted(filenames):
                fp = Path(dirpath) / fn
                try:
                    st = os.lstat(fp)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    warnings.append(f"Skipped symlink in folder {source_path.name!r}: {fn}")
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                fp_res = fp.resolve()
                if root_res not in fp_res.parents:
                    warnings.append(f"Skipped out-of-tree file in folder {source_path.name!r}: {fn}")
                    continue
                rel = _normalize_rel(f"{source_path.name}/{fp_res.relative_to(root_res).as_posix()}")
                if not rel:
                    continue
                entries.append({
                    "norm": rel,
                    "size": int(st.st_size),
                    "archive_path": None,
                    "archive_member": None,
                    "archive_kind": None,
                    "source_path": fp_res,
                })
        return entries

    low = source_path.name.lower()
    if low.endswith((".7z", ".rar")):
        warnings.append(f"Skipped unsupported archive {source_path.name!r}: extract .7z/.rar into a folder first.")
        return entries

    if low.endswith(".zip"):
        try:
            with zipfile.ZipFile(source_path, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    unix_mode = (info.external_attr >> 16) & 0o170000
                    if unix_mode == 0o120000:
                        warnings.append(f"Skipped symlink inside ZIP {source_path.name!r}: {info.filename}")
                        continue
                    norm = _normalize_rel(info.filename)
                    if not norm:
                        continue
                    entries.append({
                        "norm": norm,
                        "size": int(info.file_size),
                        "archive_path": source_path,
                        "archive_member": info.filename,
                        "archive_kind": "zip",
                        "source_path": None,
                    })
        except (zipfile.BadZipFile, OSError) as exc:
            warnings.append(f"Could not read ZIP {source_path.name!r}: {exc}")
    elif low.endswith((".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar")):
        try:
            with tarfile.open(source_path, "r:*") as tf:
                for member in tf.getmembers():
                    if member.issym() or member.islnk() or member.isdev():
                        warnings.append(f"Skipped symlink/special entry inside TAR {source_path.name!r}: {member.name}")
                        continue
                    if not member.isfile():
                        continue
                    norm = _normalize_rel(member.name)
                    if not norm:
                        continue
                    entries.append({
                        "norm": norm,
                        "size": int(member.size),
                        "archive_path": source_path,
                        "archive_member": member.name,
                        "archive_kind": "tar",
                        "source_path": None,
                    })
        except (tarfile.TarError, OSError) as exc:
            warnings.append(f"Could not read TAR {source_path.name!r}: {exc}")
    return entries


def _unwrap_archive_paths(entries: List[dict], prefer_usb_variant: bool = True) -> List[Tuple[str, dict]]:
    working = [(e["norm"], e) for e in entries if not _should_skip_doc_or_source(e["norm"])]
    if not working:
        return []

    root_anchors = {"badupdatepayload", "content", "apps", "$systemupdate"}
    while working:
        first_segs = {p.split("/", 1)[0] for p, _ in working}
        if len(first_segs) == 1:
            sole = next(iter(first_segs))
            if sole.lower() not in root_anchors and all("/" in p for p, _ in working):
                working = [(p.split("/", 1)[1], e) for p, e in working]
                continue
        break

    if prefer_usb_variant:
        top_low = {p.split("/", 1)[0].lower() for p, _ in working}
        usb_dirs = sorted(d for d in top_low if re.search(r"(?:^|[-_\s])(usb|usb0|retail[-_\s]?usb)(?:$|[-_\s])", d))
        non_usb_variants = [
            d for d in top_low if re.search(r"(?:^|[-_\s])(hdd|hdd1|mu|mu0|intmu|memory[-_\s]?unit)(?:$|[-_\s])", d)
        ]
        if usb_dirs and non_usb_variants:
            chosen = usb_dirs[0]
            working = [
                (p.split("/", 1)[1], e)
                for p, e in working
                if p.split("/", 1)[0].lower() == chosen and "/" in p
            ]
            # Strip any additional single wrapper folder inside the chosen USB variant
            while working:
                first_segs = {p.split("/", 1)[0] for p, _ in working}
                if len(first_segs) == 1:
                    sole = next(iter(first_segs))
                    if sole.lower() not in root_anchors and all("/" in p for p, _ in working):
                        working = [(p.split("/", 1)[1], e) for p, e in working]
                        continue
                break

    return working


def _read_entry_prefix(ent: dict, max_bytes: int = 64) -> Optional[bytes]:
    sp: Optional[Path] = ent.get("source_path")
    if sp is not None:
        try:
            with open(sp, "rb") as f:
                return f.read(max_bytes)
        except OSError:
            return None
    ap: Optional[Path] = ent.get("archive_path")
    member: Optional[str] = ent.get("archive_member")
    kind: Optional[str] = ent.get("archive_kind")
    if ap is None or member is None:
        return None
    try:
        if kind == "zip":
            with zipfile.ZipFile(ap, "r") as zf:
                with zf.open(member, "r") as zf_in:
                    return zf_in.read(max_bytes)
        if kind == "tar":
            with tarfile.open(ap, "r:*") as tf:
                f = tf.extractfile(member)
                if f is not None:
                    with f:
                        return f.read(max_bytes)
    except Exception:
        return None
    return None


def _read_entry_bytes_small(ent: dict, max_bytes: int = 2 * 1024 * 1024) -> Optional[bytes]:
    if ent.get("size", 0) > max_bytes:
        return None
    return _read_entry_prefix(ent, max_bytes=max_bytes)


def configure_launch_ini(
    raw_bytes: bytes,
    strip_debug_plugins: bool = True,
    default_launch_xex: Optional[str] = None,
    but_x_xex: Optional[str] = None,
    but_y_xex: Optional[str] = None,
) -> bytes:
    """
    Safely configure DashLaunch launch.ini with CRLF (\\r\\n):
      - Deduplicates repeated keys inside the target section (no stale duplicate Default= or liveblock= lines).
      - Removes any stray Default= mistakenly placed under [Paths] so [QuickLaunchButtons] is authoritative.
      - Under [QuickLaunchButtons]: sets Default = ... and BUT_X = ... (Hold RB still boots stock NXE dashboard).
      - Under [Plugins]: blanks xbdm.xex / JRPC2.xex lines when strip_debug_plugins=True.
      - Under [Settings]: enforces liveblock = true and livestrong = true.
    """
    text = raw_bytes.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    blocks: List[Tuple[Optional[str], List[str]]] = []
    cur_sec: Optional[str] = None
    cur_lines: List[str] = []
    for line in lines:
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if m:
            blocks.append((cur_sec, cur_lines))
            cur_sec = m.group(1).strip()
            cur_lines = [line]
        else:
            cur_lines.append(line)
    blocks.append((cur_sec, cur_lines))

    def _set_in_section(sec_name: str, key: str, value: str) -> None:
        key_re = re.compile(rf"^\s*{re.escape(key)}\s*=.*$", re.IGNORECASE)
        matching = [(idx, slines) for idx, (sec, slines) in enumerate(blocks) if sec is not None and sec.lower() == sec_name.lower()]
        if not matching:
            blocks.append((sec_name, [f"[{sec_name}]", f"{key} = {value}"]))
            return
        # Update the first matching section and strip any duplicate keys from ALL matching sections
        first_done = False
        for _bidx, slines in matching:
            new_slines: List[str] = [slines[0]]
            for line in slines[1:]:
                if key_re.match(line):
                    if not first_done:
                        new_slines.append(f"{key} = {value}")
                        first_done = True
                else:
                    new_slines.append(line)
            slines[:] = new_slines
        if not first_done:
            matching[0][1].append(f"{key} = {value}")

    # Remove stray Default = under [Paths] if setting Default under [QuickLaunchButtons]
    if default_launch_xex:
        default_re = re.compile(r"^\s*Default\s*=.*$", re.IGNORECASE)
        for sec, slines in blocks:
            if sec is not None and sec.lower() == "paths":
                slines[:] = [slines[0]] + [ln for ln in slines[1:] if not default_re.match(ln)]

    if strip_debug_plugins:
        for sec, slines in blocks:
            if sec is not None and sec.lower() == "plugins":
                for idx in range(1, len(slines)):
                    m_p = re.match(r"^(\s*plugin\d+\s*=\s*)(.*)$", slines[idx], re.IGNORECASE)
                    if m_p:
                        val_low = m_p.group(2).strip().lower()
                        if any(dbg in val_low for dbg in OPTIONAL_DEBUG_PLUGINS):
                            slines[idx] = m_p.group(1).rstrip()

    if default_launch_xex:
        _set_in_section("QuickLaunchButtons", "Default", default_launch_xex)
    if but_x_xex:
        _set_in_section("QuickLaunchButtons", "BUT_X", but_x_xex)
    if but_y_xex:
        _set_in_section("QuickLaunchButtons", "BUT_Y", but_y_xex)

    _set_in_section("Settings", "liveblock", "true")
    _set_in_section("Settings", "livestrong", "true")

    out_lines: List[str] = []
    for _sec, slines in blocks:
        out_lines.extend(slines)
    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    return ("\r\n".join(out_lines) + "\r\n").encode("utf-8")


def _stage_badavatar_archive(
    archive_path: Path, warnings: List[str], errors: List[str]
) -> List[PlannedCopy]:
    raw_entries = _read_source_entries(archive_path, warnings)
    unwrapped = _unwrap_archive_paths(raw_entries, prefer_usb_variant=True)
    copies: List[PlannedCopy] = []
    for rel, ent in unwrapped:
        err = _validate_rel_safety(rel)
        if err:
            errors.append(f"[{archive_path.name}] {err}")
            continue
        if rel.lower().endswith(".xex"):
            hdr = _read_entry_prefix(ent, 16) or b""
            ok_xex, xex_msg = validate_xex_magic_bytes(hdr, f"{archive_path.name}:{rel}")
            if not ok_xex:
                errors.append(xex_msg)
                continue
        copies.append(
            PlannedCopy(
                rel_dest=rel,
                size_bytes=ent["size"],
                role="badavatar",
                archive_path=ent["archive_path"],
                archive_member=ent["archive_member"],
                archive_kind=ent["archive_kind"],
                source_path=ent["source_path"],
            )
        )
    return copies


def _stage_xeunshackle_archive(
    archive_path: Path,
    include_debug_plugins: bool,
    default_launch_xex: Optional[str],
    but_x_xex: Optional[str],
    but_y_xex: Optional[str],
    warnings: List[str],
    errors: List[str],
) -> List[PlannedCopy]:
    raw_entries = _read_source_entries(archive_path, warnings)
    unwrapped = _unwrap_archive_paths(raw_entries, prefer_usb_variant=True)
    copies: List[PlannedCopy] = []
    found_default_xex = False
    found_launch_ini = False

    has_nested_default = any(rel.lower() == "badupdatepayload/default.xex" for rel, _ in unwrapped)

    for rel, ent in unwrapped:
        low = rel.lower()
        base = low.rsplit("/", 1)[-1]

        if not include_debug_plugins and base in OPTIONAL_DEBUG_PLUGINS:
            continue

        mapped = rel
        if low == "badupdatepayload/default.xex":
            mapped = "BadUpdatePayload/default.xex"
            found_default_xex = True
        elif base == "default.xex" and not has_nested_default:
            mapped = "BadUpdatePayload/default.xex"
            found_default_xex = True
        elif base == "badstorage.xex.dll" and "/" not in rel:
            mapped = "BadUpdatePayload/BadStorage.xex.dll"

        err = _validate_rel_safety(mapped)
        if err:
            errors.append(f"[{archive_path.name}] {err}")
            continue

        # Verify XEX1/XEX2 magic on every .xex executable in XeUnshackle
        if mapped.lower().endswith(".xex"):
            hdr = _read_entry_prefix(ent, 16) or b""
            ok_xex, xex_msg = validate_xex_magic_bytes(hdr, f"{archive_path.name}:{mapped}")
            if not ok_xex:
                errors.append(xex_msg)
                continue

        if mapped.lower() == "launch.ini":
            found_launch_ini = True
            raw_ini = _read_entry_bytes_small(ent) or b""
            clean_ini = configure_launch_ini(
                raw_ini,
                strip_debug_plugins=not include_debug_plugins,
                default_launch_xex=default_launch_xex,
                but_x_xex=but_x_xex,
                but_y_xex=but_y_xex,
            )
            copies.append(
                PlannedCopy(
                    rel_dest="launch.ini",
                    size_bytes=len(clean_ini),
                    role="xeunshackle",
                    inline_bytes=clean_ini,
                )
            )
            continue

        copies.append(
            PlannedCopy(
                rel_dest=mapped,
                size_bytes=ent["size"],
                role="xeunshackle",
                archive_path=ent["archive_path"],
                archive_member=ent["archive_member"],
                archive_kind=ent["archive_kind"],
                source_path=ent["source_path"],
            )
        )

    if not found_default_xex:
        errors.append(
            f"XeUnshackle archive {archive_path.name!r} does not contain a compiled BadUpdatePayload/default.xex "
            "(it may be raw source code instead of a compiled release)."
        )

    if not found_launch_ini and (default_launch_xex or but_x_xex or but_y_xex):
        clean_ini = configure_launch_ini(
            b"",
            strip_debug_plugins=not include_debug_plugins,
            default_launch_xex=default_launch_xex,
            but_x_xex=but_x_xex,
            but_y_xex=but_y_xex,
        )
        copies.append(
            PlannedCopy(
                rel_dest="launch.ini",
                size_bytes=len(clean_ini),
                role="xeunshackle",
                inline_bytes=clean_ini,
            )
        )

    return copies


def _stage_xell_launch(
    xell_launch_archive: Path,
    xell_official_archive: Optional[Path],
    board_profile: MotherboardProfile,
    warnings: List[str],
    errors: List[str],
) -> Tuple[List[PlannedCopy], Optional[str], Optional[str]]:
    """
    Strictly stage the exact motherboard-matched XeLL Launch + XeLL Reloaded package(s) (FAIL-CLOSED):
      - official_0993 (Xenon/Zephyr/Opus/Falcon/Jasper/Trinity/Corona):
          Apps/XeLL Launch/default.xex + Free60Project v0.993 xell-2f.bin -> xell.bin
          (NEVER silently substitutes Winchester xell.bin, which fails on Jasper v3!)
      - winchester_d4f08b4 (Late 360 E Winchester):
          Apps/XeLL Launch/default.xex + alex-free v0.993-d4f08b4 Winchester xell.bin
      - both (Universal Safe / Unsure):
          Apps/XeLL Launch/ (official v0.993 -> Default)
          AND Apps/XeLL Launch (Winchester)/ (Winchester v0.993-d4f08b4 -> Hold Y)
    Returns (copies, default_xex_usb_path, alt_winchester_xex_usb_path).
    """
    copies: List[PlannedCopy] = []
    xl_entries = _read_source_entries(xell_launch_archive, warnings)
    default_ent: Optional[dict] = None
    winch_bin_ent: Optional[dict] = None

    for ent in xl_entries:
        if _should_skip_doc_or_source(ent["norm"]):
            continue
        base = ent["norm"].rsplit("/", 1)[-1].lower()
        if base == "default.xex" and default_ent is None:
            default_ent = ent
        elif base in ("xell.bin", "xell-2f.bin") and winch_bin_ent is None:
            winch_bin_ent = ent

    if default_ent is None:
        errors.append(f"XeLL Launch archive {xell_launch_archive.name!r} is missing default.xex.")
        return [], None, None

    hdr = _read_entry_prefix(default_ent, 16) or b""
    ok_xex, xex_msg = validate_xex_magic_bytes(hdr, f"{xell_launch_archive.name}:default.xex")
    if not ok_xex:
        errors.append(xex_msg)
        return [], None, None

    official_bin_ent: Optional[dict] = None
    if board_profile.xell_variant in ("official_0993", "both"):
        if xell_official_archive is not None:
            off_entries = _read_source_entries(xell_official_archive, warnings)
            for ent in off_entries:
                if ent["norm"].rsplit("/", 1)[-1].lower() == "xell-2f.bin":
                    official_bin_ent = ent
                    break

    def _add_xell_dir(folder_name: str, bin_ent: dict, label_tag: str) -> bool:
        bin_hdr = _read_entry_prefix(bin_ent, 16) or b""
        ok_b, msg_b = validate_xell_bin_header(bin_hdr, int(bin_ent["size"]), f"{label_tag}:{folder_name}/xell.bin")
        if not ok_b:
            errors.append(msg_b)
            return False
        copies.append(
            PlannedCopy(
                rel_dest=f"Apps/{folder_name}/default.xex",
                size_bytes=default_ent["size"],
                role="xell_launch",
                archive_path=default_ent["archive_path"],
                archive_member=default_ent["archive_member"],
                archive_kind=default_ent["archive_kind"],
                source_path=default_ent["source_path"],
            )
        )
        copies.append(
            PlannedCopy(
                rel_dest=f"Apps/{folder_name}/xell.bin",
                size_bytes=bin_ent["size"],
                role="xell_launch",
                archive_path=bin_ent["archive_path"],
                archive_member=bin_ent["archive_member"],
                archive_kind=bin_ent["archive_kind"],
                source_path=bin_ent["source_path"],
            )
        )
        return True

    if board_profile.xell_variant == "winchester_d4f08b4":
        if winch_bin_ent is None:
            errors.append(
                f"Board {board_profile.id!r} requires Winchester XeLL Reloaded (alex-free v0.993-d4f08b4), "
                f"but xell.bin was not found in {xell_launch_archive.name!r} (fail-closed)."
            )
            return [], None, None
        if not _add_xell_dir("XeLL Launch", winch_bin_ent, xell_launch_archive.name):
            return [], None, None
        return copies, "Usb:\\Apps\\XeLL Launch\\default.xex", None

    if board_profile.xell_variant == "official_0993":
        if official_bin_ent is None:
            errors.append(
                f"Board {board_profile.id!r} requires official Free60Project XeLL Reloaded v0.993 (xell-2f.bin), "
                "which was not downloaded or found in cache. Refusing to substitute the Winchester build (fail-closed)."
            )
            return [], None, None
        src_lbl = xell_official_archive.name if xell_official_archive is not None else "xell-official"
        if not _add_xell_dir("XeLL Launch", official_bin_ent, src_lbl):
            return [], None, None
        return copies, "Usb:\\Apps\\XeLL Launch\\default.xex", None

    # Universal Safe Mode ("both"): stage official v0.993 as Default AND Winchester on Hold Y
    if official_bin_ent is None or winch_bin_ent is None:
        missing_parts = []
        if official_bin_ent is None:
            missing_parts.append("official Free60Project v0.993 xell-2f.bin")
        if winch_bin_ent is None:
            missing_parts.append("alex-free Winchester v0.993-d4f08b4 xell.bin")
        errors.append(
            f"Universal Safe mode ('auto') requires both XeLL builds so every motherboard works; missing: {', '.join(missing_parts)}. "
            "Check internet access or specify your exact motherboard with --board <xenon|zephyr|opus|falcon|jasper|trinity|corona|winchester>."
        )
        return [], None, None

    src_lbl = xell_official_archive.name if xell_official_archive is not None else "xell-official"
    if not _add_xell_dir("XeLL Launch", official_bin_ent, src_lbl):
        return [], None, None
    if not _add_xell_dir("XeLL Launch (Winchester)", winch_bin_ent, xell_launch_archive.name):
        return [], None, None
    return (
        copies,
        "Usb:\\Apps\\XeLL Launch\\default.xex",
        "Usb:\\Apps\\XeLL Launch (Winchester)\\default.xex",
    )


def _stage_nand_dumper_ro(
    archive_path: Path, warnings: List[str], errors: List[str]
) -> Tuple[List[PlannedCopy], Optional[str]]:
    raw_entries = _read_source_entries(archive_path, warnings)
    unwrapped = _unwrap_archive_paths(raw_entries, prefer_usb_variant=True)
    copies: List[PlannedCopy] = []
    entry_xex: Optional[str] = None

    for rel, ent in unwrapped:
        dest = f"Apps/Simple 360 NAND Flasher/{rel}"
        err = _validate_rel_safety(dest)
        if err:
            errors.append(f"[{archive_path.name}] {err}")
            continue
        low_base = rel.rsplit("/", 1)[-1].lower()
        if low_base.endswith(".xex"):
            hdr = _read_entry_prefix(ent, 16) or b""
            ok_xex, xex_msg = validate_xex_magic_bytes(hdr, f"{archive_path.name}:{rel}")
            if not ok_xex:
                errors.append(xex_msg)
                continue
        copies.append(
            PlannedCopy(
                rel_dest=dest,
                size_bytes=ent["size"],
                role="nand_dumper_ro",
                archive_path=ent["archive_path"],
                archive_member=ent["archive_member"],
                archive_kind=ent["archive_kind"],
                source_path=ent["source_path"],
            )
        )
        if low_base == "default.xex":
            entry_xex = "Usb:\\" + dest.replace("/", "\\")
        elif low_base.endswith(".xex") and entry_xex is None:
            entry_xex = "Usb:\\" + dest.replace("/", "\\")

    if not copies or entry_xex is None:
        warnings.append(f"Read-Only NAND Flasher archive {archive_path.name!r} had no valid .xex executable; skipped.")
        return [], None
    return copies, entry_xex


def _stage_system_update_if_present(
    sysupdate_path: Optional[Path], warnings: List[str], errors: List[str]
) -> List[PlannedCopy]:
    if sysupdate_path is None:
        return []
    raw_entries = _read_source_entries(sysupdate_path, warnings)
    copies: List[PlannedCopy] = []
    for ent in raw_entries:
        parts = ent["norm"].split("/")
        idx = next((i for i, p in enumerate(parts) if p.lower() == "$systemupdate"), -1)
        if idx < 0 or idx + 1 >= len(parts):
            continue
        dest = "$SystemUpdate/" + "/".join(parts[idx + 1 :])
        err = _validate_rel_safety(dest)
        if err:
            errors.append(f"[{sysupdate_path.name}] {err}")
            continue
        copies.append(
            PlannedCopy(
                rel_dest=dest,
                size_bytes=ent["size"],
                role="system_update",
                archive_path=ent["archive_path"],
                archive_member=ent["archive_member"],
                archive_kind=ent["archive_kind"],
                source_path=ent["source_path"],
            )
        )
    if not copies:
        warnings.append(f"No $SystemUpdate/ folder found inside {sysupdate_path.name!r}; skipped.")
    return copies


def _find_local_sources_in_dir(
    search_dir: Path,
    warnings: List[str],
    needed_roles: Optional[Iterable[str]] = None,
) -> Dict[str, Optional[Path]]:
    """
    Scan cache_dir for both verified archives (.zip / .tar*) AND extracted folders,
    while explicitly warning on unsupported .7z / .rar files.
    """
    found: Dict[str, Optional[Path]] = {
        "badavatar": None,
        "xeunshackle": None,
        "xell_launch": None,
        "xell_official": None,
        "nand_dumper_ro": None,
        "system_update": None,
    }
    if not search_dir.exists() or not search_dir.is_dir():
        return found

    raw_items: List[Tuple[float, Path]] = []
    for p in search_dir.iterdir():
        if p.is_symlink() or p.name.startswith("."):
            continue
        try:
            raw_items.append((p.stat().st_mtime, p))
        except OSError:
            continue
    raw_items.sort(key=lambda pair: pair[0], reverse=True)

    need_set = set(needed_roles) if needed_roles is not None else set(found.keys())
    if not need_set:
        return found

    for _mtime, item in raw_items:
        if all(found[r] is not None for r in need_set if r in found):
            break
        low = item.name.lower()
        if item.is_file() and low.endswith((".7z", ".rar")):
            warnings.append(f"Unsupported archive in cache ({item.name!r}): extract .7z/.rar into a folder first.")
            continue
        is_arc = item.is_file() and low.endswith((".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar"))
        if not (is_arc or item.is_dir()):
            continue

        is_sysupd = "systemupdate" in low or (
            "17559" in low and not any(k in low for k in ("avatar", "badupdate", "unshackle", "xell", "nand"))
        )
        compact = re.sub(r"[\s_-]+", "", low)
        matched_role: Optional[str] = None
        if is_sysupd:
            matched_role = "system_update"
        elif "unshackle" in compact:
            matched_role = "xeunshackle"
        elif "xelllaunch" in compact or "d4f08b4" in low:
            matched_role = "xell_launch"
        elif "xellofficial" in compact or ("xellreloaded" in compact and "winchester" not in low and "d4f08b4" not in low):
            matched_role = "xell_official"
        elif "nandflasherro" in compact or ("nand" in low and "readonly" in compact):
            matched_role = "nand_dumper_ro"
        elif "avatar" in compact or "badupdate" in compact:
            matched_role = "badavatar"

        if matched_role is None or matched_role not in need_set or found[matched_role] is not None:
            continue
        # Only run ZIP/TAR integrity validation on archives we actually need!
        if is_arc and not _is_valid_cached_archive(item):
            continue
        found[matched_role] = item
    return found


def _check_plan_collisions(copies: List[PlannedCopy]) -> List[str]:
    issues: List[str] = []
    file_paths = {c.rel_dest.lower() for c in copies}
    for fp in sorted(file_paths):
        parts = fp.split("/")
        for i in range(1, len(parts)):
            anc = "/".join(parts[:i])
            if anc in file_paths:
                issues.append(f"Path collision in plan: {anc!r} is both a file and a parent directory of {fp!r}.")
    return issues


def build_plan(
    usb_root: Path,
    cache_dir: Optional[Path] = None,
    auto_download: bool = True,
    include_xell: bool = True,
    auto_boot_xell: bool = True,
    include_nand_dumper: bool = True,
    include_debug_plugins: bool = False,
    board: str = "auto",
    x360_e_winchester: bool = False,
    xenon_elf_path: Optional[Path] = None,
    system_update_path: Optional[Path] = None,
    check_writable: bool = True,
    log: Optional[Callable[[str], None]] = None,
    fetcher: Optional[Callable[[str], Any]] = None,
    downloader: Optional[Callable[..., int]] = None,
) -> BuildPlan:
    if log is None:
        log = lambda _m: None

    work_dir = cache_dir if cache_dir is not None else default_cache_dir()
    plan = BuildPlan(usb_root=usb_root, cache_dir=work_dir)

    try:
        profile = resolve_motherboard(board=board, x360_e_winchester=x360_e_winchester)
    except ValueError as exc:
        plan.errors.append(str(exc))
        return plan
    plan.board_id = profile.id
    log(f"[BOARD] {profile.display_name} -> XeLL profile: {profile.xell_variant}")
    log(f"[BOARD] {profile.notes}")

    ok, msg, free_bytes = validate_existing_fat32_usb(usb_root, check_writable=check_writable)
    if not ok:
        plan.errors.append(msg)
        return plan
    log(f"[USB] {msg}")

    if xenon_elf_path is not None:
        ok_elf, elf_msg = validate_xenon_elf_file(xenon_elf_path)
        if not ok_elf:
            plan.errors.append(elf_msg)
            return plan
        log(f"[ORACLE] {elf_msg}")

    arcs: Dict[str, Optional[Path]] = {
        "badavatar": None,
        "xeunshackle": None,
        "xell_launch": None,
        "xell_official": None,
        "nand_dumper_ro": None,
        "system_update": system_update_path,
    }
    if auto_download:
        try:
            dl = auto_download_packages(
                work_dir,
                include_xell=include_xell,
                xell_variant=profile.xell_variant,
                include_nand_dumper=include_nand_dumper,
                log=log,
                fetcher=fetcher,
                downloader=downloader,
            )
            arcs.update(dl)
        finally:
            clean_temp_downloads(work_dir)

    wanted_roles = ["badavatar", "xeunshackle", "system_update"]
    if include_xell:
        wanted_roles.append("xell_launch")
        if profile.xell_variant in ("official_0993", "both"):
            wanted_roles.append("xell_official")
    if include_nand_dumper:
        wanted_roles.append("nand_dumper_ro")
    missing_roles = [r for r in wanted_roles if arcs[r] is None]
    if missing_roles:
        local_arcs = _find_local_sources_in_dir(work_dir, plan.warnings, needed_roles=missing_roles)
        for k in missing_roles:
            if arcs[k] is None:
                arcs[k] = local_arcs.get(k)

    if arcs["badavatar"] is None:
        plan.errors.append(
            "Could not obtain ABadAvatar release archive. Check your internet connection "
            f"(downloads from {BADAVATAR_PRIMARY_REPO} / {BADAVATAR_FALLBACK_REPO}) or place an "
            f"ABadAvatar .zip or extracted folder into {work_dir}."
        )
    if arcs["xeunshackle"] is None:
        plan.errors.append(
            "Could not obtain XeUnshackle release archive. Check your internet connection "
            f"(downloads from {XEUNSHACKLE_REPO}) or place XeUnshackle-BETA-v1_03.zip into {work_dir}."
        )
    if include_xell and arcs["xell_launch"] is None:
        plan.errors.append(
            "Could not obtain XeLL Launch archive (needed for garlic-queue to boot xenon.elf). "
            f"Check your internet connection ({XELL_WINCHESTER_REPO}) or disable XeLL Launch."
        )

    if plan.errors:
        return plan

    badavatar_arc = arcs["badavatar"]
    xeunshackle_arc = arcs["xeunshackle"]
    assert badavatar_arc is not None and xeunshackle_arc is not None

    plan.badavatar_source = badavatar_arc.name
    plan.xeunshackle_source = xeunshackle_arc.name

    xell_copies: List[PlannedCopy] = []
    xell_default_usb: Optional[str] = None
    xell_winch_but_y_usb: Optional[str] = None
    if include_xell and arcs["xell_launch"] is not None:
        xell_copies, xell_default_usb, xell_winch_but_y_usb = _stage_xell_launch(
            arcs["xell_launch"],
            arcs["xell_official"],
            board_profile=profile,
            warnings=plan.warnings,
            errors=plan.errors,
        )
        if xell_copies:
            if profile.xell_variant == "winchester_d4f08b4":
                plan.xell_source = f"{arcs['xell_launch'].name} (Winchester ONLY)"
            elif profile.xell_variant == "official_0993":
                off_name = arcs["xell_official"].name if arcs["xell_official"] else "official-v0.993"
                plan.xell_source = f"{arcs['xell_launch'].name} + {off_name} ({profile.id})"
            else:
                off_name = arcs["xell_official"].name if arcs["xell_official"] else "official-v0.993"
                plan.xell_source = f"BOTH: Default={off_name} (Xenon..Corona) + Hold Y={arcs['xell_launch'].name} (Winchester)"

    nand_copies: List[PlannedCopy] = []
    nand_xex_usb_path: Optional[str] = None
    if include_nand_dumper and arcs["nand_dumper_ro"] is not None:
        nand_copies, nand_xex_usb_path = _stage_nand_dumper_ro(
            arcs["nand_dumper_ro"], plan.warnings, plan.errors
        )
        if nand_copies:
            plan.nand_dumper_source = arcs["nand_dumper_ro"].name
    elif include_nand_dumper:
        plan.warnings.append(
            "Could not download Read-Only Simple 360 NAND Flasher; continuing without NAND dumper."
        )

    sysupdate_copies = _stage_system_update_if_present(arcs["system_update"], plan.warnings, plan.errors)
    if sysupdate_copies and arcs["system_update"] is not None:
        plan.system_update_source = arcs["system_update"].name

    default_launch_xex: Optional[str] = None
    if auto_boot_xell and xell_default_usb:
        default_launch_xex = xell_default_usb
        plan.auto_boot_xell = True
    elif auto_boot_xell and not xell_copies:
        plan.warnings.append("Auto-boot XeLL Launch requested, but XeLL Launch is not staged; leaving Default blank.")

    raw_copies: List[PlannedCopy] = []
    raw_copies.extend(sysupdate_copies)
    raw_copies.extend(_stage_badavatar_archive(badavatar_arc, plan.warnings, plan.errors))
    raw_copies.extend(
        _stage_xeunshackle_archive(
            xeunshackle_arc,
            include_debug_plugins=include_debug_plugins,
            default_launch_xex=default_launch_xex,
            but_x_xex=nand_xex_usb_path,
            but_y_xex=xell_winch_but_y_usb,
            warnings=plan.warnings,
            errors=plan.errors,
        )
    )
    raw_copies.extend(xell_copies)
    raw_copies.extend(nand_copies)

    if xenon_elf_path is not None:
        raw_copies.append(
            PlannedCopy(
                rel_dest="xenon.elf",
                size_bytes=xenon_elf_path.stat().st_size,
                role="xenon_elf",
                source_path=xenon_elf_path,
            )
        )
        plan.xenon_elf_staged = True

    # Transparent case-insensitive deduplication (critical for FAT32!)
    deduped: Dict[str, PlannedCopy] = {}
    for c in raw_copies:
        key = c.rel_dest.lower()
        if key in deduped:
            prev = deduped[key]
            if prev.role == "badavatar" and c.role == "xeunshackle":
                log(f"[OVERRIDE] {c.rel_dest}: XeUnshackle replaces ABadAvatar placeholder")
            else:
                plan.warnings.append(f"Overriding {prev.rel_dest} ({prev.role}) with {c.rel_dest} ({c.role}).")
        deduped[key] = c
    plan.copies = list(deduped.values())

    plan.errors.extend(_check_plan_collisions(plan.copies))

    dests_low = {c.rel_dest.lower() for c in plan.copies}
    if not any(d.startswith("content/") for d in dests_low):
        plan.errors.append(
            f"ABadAvatar archive {badavatar_arc.name!r} did not contain a Content/ folder."
        )
    if "badupdatepayload/default.xex" not in dests_low:
        plan.errors.append("Planned USB layout is missing BadUpdatePayload/default.xex (XeUnshackle).")

    if len(plan.copies) > MAX_PLANNED_FILES:
        plan.errors.append(
            f"Planned file count ({len(plan.copies):,}) exceeds safety cap ({MAX_PLANNED_FILES:,} files)."
        )

    if plan.total_bytes > MAX_EXTRACTED_TOTAL_BYTES:
        plan.errors.append(
            f"Planned payload ({plan.total_bytes:,} bytes) exceeds extraction safety cap "
            f"({MAX_EXTRACTED_TOTAL_BYTES:,} bytes)."
        )

    max_single = max((max(0, c.size_bytes) for c in plan.copies), default=0)
    needed_with_headroom = plan.total_bytes + max_single + FAT32_FREE_HEADROOM_BYTES
    if free_bytes is not None and needed_with_headroom > free_bytes:
        plan.errors.append(
            f"Not enough free space on USB drive ({needed_with_headroom:,} bytes needed including atomic write "
            f"headroom vs. {free_bytes:,} bytes free)."
        )

    if xell_copies and not plan.xenon_elf_staged:
        existing_xenon = next(
            (e for e in usb_root.resolve().iterdir() if e.name.lower() == "xenon.elf"),
            None,
        )
        if existing_xenon is None:
            plan.warnings.append(
                "XeLL Launch is staged, but xenon.elf is not on the USB yet. Pick xenon_oracle.elf32 "
                "(from console-oracle/x360/) or copy it as xenon.elf onto the USB root so XeLL boots the oracle."
            )
        else:
            ok_ex, ex_msg = validate_xenon_elf_file(existing_xenon)
            if not ok_ex:
                plan.errors.append(f"Existing xenon.elf already on USB is invalid: {ex_msg}")

    seen_w: set[str] = set()
    clean_w: List[str] = []
    for w in plan.warnings:
        if w not in seen_w:
            seen_w.add(w)
            clean_w.append(w)
    plan.warnings = clean_w

    return plan


def _open_parent_dir_fd_posix(usb_resolved: Path, dir_parts: List[str]) -> int:
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    cur_fd = os.open(usb_resolved, dir_flags)
    try:
        for seg in dir_parts:
            try:
                os.mkdir(seg, 0o755, dir_fd=cur_fd)
            except FileExistsError:
                pass
            nxt_fd = os.open(seg, dir_flags, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt_fd
        return cur_fd
    except Exception:
        with contextlib.suppress(OSError):
            os.close(cur_fd)
        raise


def _write_stream_to_usb(
    usb_root: Path,
    rel_dest: str,
    stream: BinaryIO,
    max_file_bytes: int = MAX_EXTRACTED_FILE_BYTES,
) -> Tuple[int, str]:
    """
    Atomically stream data to a FAT32 USB file, returning (bytes_written, sha256_hex).
    - Writes to a same-directory temporary .part file, fsyncs it, then atomically replaces
      the target (and fsyncs the parent directory on POSIX).
    - On POSIX, walks every directory segment using dir_fd + O_DIRECTORY | O_NOFOLLOW so
      symlinks anywhere on the stick can NEVER redirect writes or unlinks outside the USB.
    """
    require_usb_writes_cleared()
    norm = _normalize_rel(rel_dest)
    parts = norm.split("/")
    usb_resolved = usb_root.resolve()
    fname = parts[-1]
    tmp_name = f".ba_{os.getpid()}_{secrets.token_hex(4)}.tmp"
    hasher = hashlib.sha256()

    if os.name == "posix" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
        parent_fd = _open_parent_dir_fd_posix(usb_resolved, parts[:-1])
        tmp_created = False
        fd = -1
        try:
            # Refuse if target name already exists as a directory or symlink inside parent_fd
            with contextlib.suppress(FileNotFoundError):
                st = os.lstat(fname, dir_fd=parent_fd)
                if stat.S_ISDIR(st.st_mode):
                    raise ValueError(f"Refused to overwrite directory with file on USB stick: {rel_dest}")
                if stat.S_ISLNK(st.st_mode):
                    raise ValueError(f"Refused to overwrite symlink on USB stick: {rel_dest}")

            file_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
            fd = os.open(tmp_name, file_flags, 0o644, dir_fd=parent_fd)
            tmp_created = True
            total = 0
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                while True:
                    chunk = stream.read(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_file_bytes:
                        raise ValueError(
                            f"File {rel_dest!r} exceeded extraction safety cap ({max_file_bytes:,} bytes)."
                        )
                    hasher.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(tmp_name, fname, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            tmp_created = False
            with contextlib.suppress(OSError):
                os.fsync(parent_fd)
            return total, hasher.hexdigest().lower()
        except Exception:
            if tmp_created:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name, dir_fd=parent_fd)
            raise
        finally:
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)
            with contextlib.suppress(OSError):
                os.close(parent_fd)

    # Windows / non-dir_fd fallback: verify no ancestor is a symlink before writing
    cur = usb_resolved
    for seg in parts[:-1]:
        cur = cur / seg
        if cur.is_symlink():
            raise ValueError(f"Refused symlink directory on USB stick: {cur}")
        cur.mkdir(exist_ok=True)
    target = cur / fname
    if target.is_symlink():
        raise ValueError(f"Refused to overwrite symlink on USB stick: {target}")
    if target.exists() and target.is_dir():
        raise ValueError(f"Refused to overwrite directory with file on USB stick: {target}")
    tmp_path = cur / tmp_name
    total = 0
    try:
        with open(tmp_path, "wb") as handle:
            while True:
                chunk = stream.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_file_bytes:
                    raise ValueError(
                        f"File {rel_dest!r} exceeded extraction safety cap ({max_file_bytes:,} bytes)."
                    )
                hasher.update(chunk)
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.replace(target)
        return total, hasher.hexdigest().lower()
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def verify_written_files(
    usb_root: Path,
    expected_map: Dict[str, Tuple[int, str]],
) -> Tuple[bool, List[str]]:
    """
    Read-back verify every staged file on the FAT32 USB:
    checks existence, regular-file type, byte size, SHA-256 digest, and XEX/ELF32 header.
    """
    issues: List[str] = []
    usb_resolved = usb_root.resolve()
    for rel, (exp_size, exp_sha) in expected_map.items():
        raw_target = usb_resolved / _normalize_rel(rel)
        if raw_target.is_symlink():
            issues.append(f"Refused symlink on USB after copy: {rel}")
            continue
        target = raw_target.resolve()
        if usb_resolved not in target.parents or not target.is_file():
            issues.append(f"Missing or invalid file on USB after copy: {rel}")
            continue
        try:
            actual = target.stat().st_size
            if actual != exp_size:
                issues.append(f"Size mismatch for {rel}: expected {exp_size} bytes, got {actual} bytes")
                continue
            h = hashlib.sha256()
            head16 = b""
            with _open_read_nofollow(target) as f:
                while True:
                    buf = f.read(1 << 20)
                    if not buf:
                        break
                    if len(head16) < 16:
                        head16 += buf[: 16 - len(head16)]
                    h.update(buf)
            got_sha = h.hexdigest().lower()
            if got_sha != exp_sha:
                issues.append(f"SHA-256 read-back mismatch for {rel} (possible bad USB flash drive): {got_sha} != {exp_sha}")
                continue
            if rel.lower().endswith(".xex"):
                ok_xex, msg_xex = validate_xex_magic_bytes(head16[:8], rel)
                if not ok_xex:
                    issues.append(msg_xex)
            elif rel.lower().endswith("/xell.bin"):
                ok_xb, msg_xb = validate_xell_bin_header(head16, actual, rel)
                if not ok_xb:
                    issues.append(msg_xb)
            elif rel.lower() == "xenon.elf":
                ok_elf, msg_elf = validate_xenon_elf_file(target)
                if not ok_elf:
                    issues.append(msg_elf)
        except (OSError, ValueError) as exc:
            issues.append(f"Could not verify {rel}: {exc}")
    return (len(issues) == 0), issues


def audit_usb_stick(usb_root: Path) -> Tuple[bool, List[str], List[str], List[str]]:
    """
    Read-only pre-flight audit of a prepared Xbox 360 FAT32 USB stick (writes NOTHING).
    Strictly refuses symlinks and path-traversal entries on every inspected folder/file.
    Returns (all_ok, ok_lines, warn_lines, error_lines).
    """
    ok_lines: List[str] = []
    warn_lines: List[str] = []
    err_lines: List[str] = []

    ok_usb, usb_msg, free_b = validate_existing_fat32_usb(usb_root, check_writable=False)
    if not ok_usb:
        err_lines.append(usb_msg)
        return False, ok_lines, warn_lines, err_lines
    ok_lines.append(usb_msg)
    if free_b is not None:
        ok_lines.append(f"Free space on USB: {free_b / (1024 ** 3):.2f} GB")

    resolved = usb_root.resolve()
    if _has_x360_name_txt(resolved):
        ok_lines.append("Found Xbox 360 name.txt on USB root.")

    def _find_child(parent: Path, target_lower: str) -> Optional[Path]:
        with contextlib.suppress(OSError):
            for e in parent.iterdir():
                if e.name.lower() == target_lower:
                    return e
        return None

    # Check Content/
    content_dir = _find_child(resolved, "content")
    if content_dir is None:
        err_lines.append("Missing Content/ folder at USB root (needed for ABadAvatar exploit profile).")
    elif content_dir.is_symlink() or not content_dir.is_dir():
        err_lines.append("Refused Content/ on USB root: symlink or non-directory.")
    else:
        content_files = []
        for _dp, _dns, _fns in os.walk(content_dir, followlinks=False):
            _dns[:] = [d for d in _dns if not (Path(_dp) / d).is_symlink()]
            for _fn in _fns:
                _fp = Path(_dp) / _fn
                if _fp.is_symlink():
                    warn_lines.append(f"Symlink found inside Content/: {_fn}")
                elif _fp.is_file():
                    content_files.append(_fp)
        if not content_files:
            err_lines.append("Content/ folder is empty.")
        else:
            ok_lines.append(f"Content/ present ({len(content_files)} file(s)).")

    # Check BadUpdatePayload/default.xex (XeUnshackle)
    bup_dir = _find_child(resolved, "badupdatepayload")
    if bup_dir is None:
        err_lines.append("Missing BadUpdatePayload/ folder at USB root.")
    elif bup_dir.is_symlink() or not bup_dir.is_dir():
        err_lines.append("Refused BadUpdatePayload/ on USB root: symlink or non-directory.")
    else:
        xex = _find_child(bup_dir, "default.xex")
        if xex is None:
            err_lines.append("Missing BadUpdatePayload/default.xex (XeUnshackle).")
        elif xex.is_symlink() or not xex.is_file():
            err_lines.append("Refused BadUpdatePayload/default.xex: symlink or non-file.")
        else:
            try:
                with open(xex, "rb") as _xf:
                    _hdr = _xf.read(8)
                ok_xex, msg_xex = validate_xex_magic_bytes(_hdr, "BadUpdatePayload/default.xex")
            except OSError as exc:
                ok_xex, msg_xex = False, f"Could not read BadUpdatePayload/default.xex: {exc}"
            if ok_xex:
                ok_lines.append(f"{msg_xex} ({xex.stat().st_size:,} bytes)")
            else:
                err_lines.append(msg_xex)
        dll = _find_child(bup_dir, "badstorage.xex.dll")
        if dll is not None and not dll.is_symlink() and dll.is_file():
            ok_lines.append(f"BadUpdatePayload/{dll.name} present ({dll.stat().st_size:,} bytes).")

    # Check Apps/XeLL Launch/ (and optional Apps/XeLL Launch (Winchester)/) + warn on any flash images in Apps/
    apps_entry = _find_child(resolved, "apps")
    apps_dir: Optional[Path] = None
    if apps_entry is not None:
        if apps_entry.is_symlink() or not apps_entry.is_dir():
            err_lines.append("Refused Apps/ on USB root: symlink or non-directory.")
        else:
            apps_dir = apps_entry

    if apps_dir is not None:
        for _dp, _dns, _fns in os.walk(apps_dir, followlinks=False):
            _dns[:] = [d for d in _dns if not (Path(_dp) / d).is_symlink()]
            for _fn in _fns:
                if _fn.lower() in ("updflash.bin", "updxell.bin"):
                    warn_lines.append(
                        f"Risky NAND flash file found inside Apps/: {_fn} — remove it unless intentionally flashing an RGH/JTAG console."
                    )

    xell_dirs = (
        [
            e for e in sorted(apps_dir.iterdir(), key=lambda x: x.name.lower())
            if not e.is_symlink() and e.is_dir() and e.name.lower().startswith("xell launch")
        ]
        if apps_dir
        else []
    )
    if not xell_dirs:
        warn_lines.append("Apps/XeLL Launch/ not found (required for garlic-queue to boot xenon.elf).")
    else:
        for xell_dir in xell_dirs:
            rel_dir = f"Apps/{xell_dir.name}"
            xl_xex = _find_child(xell_dir, "default.xex")
            xl_bin = _find_child(xell_dir, "xell.bin")
            if xl_xex is None:
                err_lines.append(f"{rel_dir}/default.xex is missing.")
            elif xl_xex.is_symlink() or not xl_xex.is_file():
                err_lines.append(f"Refused {rel_dir}/default.xex: symlink or non-file.")
            else:
                try:
                    with open(xl_xex, "rb") as _xf:
                        _hdr = _xf.read(8)
                    ok_xex, msg_xex = validate_xex_magic_bytes(_hdr, f"{rel_dir}/default.xex")
                except OSError as exc:
                    ok_xex, msg_xex = False, f"Could not read {rel_dir}/default.xex: {exc}"
                (ok_lines if ok_xex else err_lines).append(msg_xex)
            if xl_bin is None:
                err_lines.append(f"{rel_dir}/xell.bin is missing.")
            elif xl_bin.is_symlink() or not xl_bin.is_file():
                err_lines.append(f"Refused {rel_dir}/xell.bin: symlink or non-file.")
            else:
                try:
                    with open(xl_bin, "rb") as _bf:
                        ok_b, msg_b = validate_xell_bin_header(_bf.read(16), xl_bin.stat().st_size, f"{rel_dir}/xell.bin")
                except OSError as exc:
                    ok_b, msg_b = False, f"Could not read {rel_dir}/xell.bin: {exc}"
                (ok_lines if ok_b else err_lines).append(msg_b)

    # Check xenon.elf at USB root (catching symlinks, broken symlinks, and directories!)
    xenon = _find_child(resolved, "xenon.elf")
    if xenon is None:
        warn_lines.append(
            "xenon.elf is not at USB root yet (copy console-oracle/x360/xenon_oracle.elf32 as xenon.elf for garlic-queue)."
        )
    else:
        ok_elf, msg_elf = validate_xenon_elf_file(xenon)
        (ok_lines if ok_elf else err_lines).append(msg_elf)

    # Check for leftover temp files on USB root
    leftover_tmps = [
        e.name for e in resolved.iterdir()
        if not e.is_symlink() and e.is_file() and (e.name.startswith(".ba_") or e.name.startswith(".badavatar_probe_"))
    ]
    if leftover_tmps:
        warn_lines.append(f"Leftover temporary file(s) on USB root (safe to delete): {', '.join(leftover_tmps)}")

    # Check Apps/Simple 360 NAND Flasher/ if present
    nand_dir = _find_child(apps_dir, "simple 360 nand flasher") if apps_dir else None
    if nand_dir is not None:
        if nand_dir.is_symlink() or not nand_dir.is_dir():
            err_lines.append("Refused Apps/Simple 360 NAND Flasher/: symlink or non-directory.")
        else:
            nand_xexs = [
                f for f in nand_dir.iterdir()
                if not f.is_symlink() and f.is_file() and f.name.lower().endswith(".xex")
            ]
            if not nand_xexs:
                warn_lines.append("Apps/Simple 360 NAND Flasher/ exists but has no .xex executable.")
            else:
                for nx in nand_xexs:
                    try:
                        with open(nx, "rb") as _nf:
                            ok_nx, msg_nx = validate_xex_magic_bytes(_nf.read(8), f"Apps/Simple 360 NAND Flasher/{nx.name}")
                    except OSError as exc:
                        ok_nx, msg_nx = False, f"Could not read Apps/Simple 360 NAND Flasher/{nx.name}: {exc}"
                    (ok_lines if ok_nx else err_lines).append(msg_nx)

    # Check launch.ini consistency & target paths (refusing symlinks & path traversal!)
    ini = _find_child(resolved, "launch.ini")
    if ini is None:
        warn_lines.append("launch.ini not found at USB root.")
    elif ini.is_symlink() or not ini.is_file():
        err_lines.append("Refused launch.ini on USB root: symlink or non-file.")
    else:
        try:
            ini_sz = ini.stat().st_size
            if ini_sz > 256 * 1024:
                err_lines.append(f"Refused oversized launch.ini ({ini_sz:,} bytes > 256 KiB safety limit).")
                raw = b""
            elif ini_sz == 0:
                warn_lines.append("launch.ini is empty (0 bytes) — liveblock, livestrong, and auto-boot are not configured.")
                raw = b""
            else:
                with _open_read_nofollow(ini) as _if:
                    raw = _if.read(256 * 1024)
        except (OSError, ValueError) as exc:
            err_lines.append(f"Could not read launch.ini safely: {exc}")
            raw = b""
    if ini is not None and not ini.is_symlink() and ini.is_file() and raw:
        if raw.startswith(b"\xef\xbb\xbf"):
            warn_lines.append("launch.ini starts with a UTF-8 BOM (DashLaunch may fail to read the first [Section]).")
        if b"\r\n" not in raw and b"\n" in raw:
            warn_lines.append("launch.ini uses LF instead of Windows CRLF (\\r\\n) line endings.")
        txt = raw.decode("utf-8-sig", errors="replace")
        if not re.search(r"(?im)^\s*liveblock\s*=\s*true\b", txt):
            warn_lines.append("launch.ini does not enforce uncommented liveblock = true.")
        else:
            ok_lines.append("launch.ini enforces liveblock = true.")
        if not re.search(r"(?im)^\s*livestrong\s*=\s*true\b", txt):
            warn_lines.append("launch.ini does not enforce uncommented livestrong = true.")
        else:
            ok_lines.append("launch.ini enforces livestrong = true.")
        if re.search(r"(?im)^\s*\[QuickLaunchButtons\]", txt):
            ok_lines.append("launch.ini contains [QuickLaunchButtons] section.")
        else:
            warn_lines.append("launch.ini is missing [QuickLaunchButtons] section (DashLaunch ignores Default under [Paths]).")
        for key in ("default", "but_a", "but_b", "but_x", "but_y", "but_lb", "but_rb", "plugin1", "plugin2", "plugin3", "plugin4", "plugin5"):
            for m in re.finditer(rf"(?im)^\s*{key}\s*=\s*(Usb:\\[^\r\n;]+)", txt):
                usb_rel = m.group(1).strip()[5:].replace("\\", "/")
                rel_err = _validate_rel_safety(usb_rel)
                if rel_err:
                    err_lines.append(f"launch.ini {key} has unsafe path Usb:\\{usb_rel.replace('/', chr(92))}: {rel_err}")
                    continue
                cur = resolved
                found_path = True
                symlink_hit = False
                for seg in [s for s in _normalize_rel(usb_rel).split("/") if s]:
                    nxt = _find_child(cur, seg.lower()) if (not cur.is_symlink() and cur.is_dir()) else None
                    if nxt is None:
                        found_path = False
                        break
                    if nxt.is_symlink():
                        symlink_hit = True
                        break
                    cur = nxt
                if symlink_hit:
                    err_lines.append(f"launch.ini {key} points through a symlink on USB: Usb:\\{usb_rel.replace('/', chr(92))}")
                elif found_path and not cur.is_symlink() and cur.is_file():
                    ok_lines.append(f"launch.ini {key} -> Usb:\\{usb_rel.replace('/', chr(92))} (verified on USB)")
                else:
                    err_lines.append(f"launch.ini {key} points to missing file on USB: Usb:\\{usb_rel.replace('/', chr(92))}")

    return (len(err_lines) == 0), ok_lines, warn_lines, err_lines

def probe_x360_oracle_lan(base_url: str, timeout: float = 4.0) -> Tuple[bool, str]:
    """
    Read-only LAN health probe for a running Xbox 360 xenon.elf oracle.
    Strictly restricted to private RFC 1918 IPv4 / loopback addresses, no proxy, no redirects,
    and sends NO API key (queries GET / start page only).
    """
    url = base_url.strip()
    if "://" not in url:
        url = f"http://{url}"
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        port = parsed.port if parsed.port is not None else 8080
    except ValueError as exc:
        return False, f"Invalid oracle address {base_url!r}: {exc}"
    if not (1 <= port <= 65535):
        return False, f"Invalid oracle port {port}: must be 1..65535."
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False, f"Refused host {host!r}: provide a private LAN IPv4 address (e.g. 192.168.1.60:8080)."
    if not (addr.is_loopback or any(addr in net for net in RFC1918_NETS)):
        return False, f"Refused non-RFC1918 host {host!r}: oracle probes only contact private LAN addresses."

    target = f"http://{host}:{port}/"
    req = urllib.request.Request(target, headers={"User-Agent": GITHUB_API_UA})
    try:
        with _LAN_OPENER.open(req, timeout=timeout) as resp:
            body = resp.read(65536)
            if b"<title>Instruction oracle</title>" in body:
                return True, f"ONLINE: Xbox 360 Instruction Oracle reachable at {target} (HTTP {resp.status})"
            return False, f"Host {target} answered HTTP {resp.status}, but did not return the Instruction Oracle page."
    except Exception as exc:
        return False, f"Oracle unreachable at {target}: {exc} (Remember: libxenon requires wired Ethernet.)"


def execute_plan(
    plan: BuildPlan,
    dry_run: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, List[str]]:
    if not dry_run:
        require_usb_writes_cleared()
    if log is None:
        log = lambda _m: None

    if plan.errors:
        for err in plan.errors:
            log(f"[ERROR] {err}")
        return False, []

    # Re-validate USB right before writing to defend against TOCTOU (USB unplugged/swapped during confirm/download)
    ok_now, msg_now, _free_now = validate_existing_fat32_usb(plan.usb_root, check_writable=not dry_run)
    if not ok_now:
        log(f"[ERROR] Pre-write USB safety check failed: {msg_now}")
        return False, []

    log(
        f"[PLAN] {len(plan.copies)} file(s) ({plan.total_bytes:,} bytes) | "
        f"ABadAvatar: {plan.badavatar_source} | XeUnshackle: {plan.xeunshackle_source}"
    )
    if plan.xell_source:
        log(f"[PLAN] XeLL Launch: {plan.xell_source} | Auto-boot: {'ON' if plan.auto_boot_xell else 'OFF'}")
    if plan.nand_dumper_source:
        log(f"[PLAN] Read-Only NAND Dumper (Hold X): {plan.nand_dumper_source}")
    if plan.system_update_source:
        log(f"[PLAN] Offline $SystemUpdate: {plan.system_update_source}")

    written: List[str] = []
    expected_meta: Dict[str, Tuple[int, str]] = {}
    running_total = 0
    usb_resolved = plan.usb_root.resolve()

    with contextlib.ExitStack() as stack:
        zip_handles: Dict[Path, zipfile.ZipFile] = {}
        tar_handles: Dict[Path, tarfile.TarFile] = {}

        if not dry_run and any(c.rel_dest.lower() == "launch.ini" for c in plan.copies):
            existing_ini = next(
                (e for e in usb_resolved.iterdir() if e.name.lower() == "launch.ini" and e.is_file() and not e.is_symlink()),
                None,
            )
            has_backup = any(e.name.lower() == "launch.ini.bak" for e in usb_resolved.iterdir())
            if existing_ini is not None and not has_backup:
                with contextlib.suppress(OSError, ValueError), _open_read_nofollow(existing_ini) as src_ini:
                    _write_stream_to_usb(usb_resolved, "launch.ini.bak", src_ini, max_file_bytes=256 * 1024)
                    log(f"[BACKUP] Backed up existing {existing_ini.name} -> launch.ini.bak")

        for item in plan.copies:
            err = _validate_rel_safety(item.rel_dest)
            if err:
                log(f"[ERROR] {err}")
                return False, written

            target = (usb_resolved / item.rel_dest).resolve()
            if usb_resolved not in target.parents:
                log(f"[ERROR] Destination escaped USB root: {item.rel_dest}")
                return False, written

            if dry_run:
                log(f"[DRY-RUN] [{item.role}] {item.rel_dest} ({item.size_bytes:,} bytes)")
                written.append(item.rel_dest)
                continue

            try:
                remaining = MAX_EXTRACTED_TOTAL_BYTES - running_total
                cap = min(MAX_EXTRACTED_FILE_BYTES, max(0, remaining))
                if item.inline_bytes is not None:
                    n, sha = _write_stream_to_usb(usb_resolved, item.rel_dest, io.BytesIO(item.inline_bytes), max_file_bytes=cap)
                elif item.source_path is not None:
                    with _open_read_nofollow(item.source_path) as sf:
                        n, sha = _write_stream_to_usb(usb_resolved, item.rel_dest, sf, max_file_bytes=cap)
                elif item.archive_path is not None and item.archive_member is not None:
                    ap = item.archive_path
                    member = item.archive_member
                    if item.archive_kind == "zip":
                        zf = zip_handles.get(ap)
                        if zf is None:
                            zf = stack.enter_context(zipfile.ZipFile(ap, "r"))
                            zip_handles[ap] = zf
                        with zf.open(member, "r") as zstream:
                            n, sha = _write_stream_to_usb(usb_resolved, item.rel_dest, zstream, max_file_bytes=cap)
                    elif item.archive_kind == "tar":
                        tf = tar_handles.get(ap)
                        if tf is None:
                            tf = stack.enter_context(tarfile.open(ap, "r:*"))
                            tar_handles[ap] = tf
                        extracted = tf.extractfile(member)
                        if extracted is None:
                            log(f"[WARN] Could not extract {member!r} from {ap.name}")
                            continue
                        with extracted:
                            n, sha = _write_stream_to_usb(usb_resolved, item.rel_dest, extracted, max_file_bytes=cap)
                    else:
                        raise ValueError(f"Unsupported archive kind: {item.archive_kind!r}")
                else:
                    raise ValueError(f"No data source for {item.rel_dest}")

                running_total += n
                written.append(item.rel_dest)
                expected_meta[item.rel_dest] = (n, sha)
                log(f"[OK] [{item.role}] {item.rel_dest} ({n:,} bytes)")
            except (OSError, ValueError, KeyError, zipfile.BadZipFile, tarfile.TarError) as exc:
                log(f"[ERROR] Failed writing {item.rel_dest}: {exc}")
                return False, written

    if not dry_run:
        ok_v, issues = verify_written_files(plan.usb_root, expected_meta)
        if not ok_v:
            for issue in issues:
                log(f"[ERROR] {issue}")
            return False, written
        log(f"[VERIFIED] All {len(written)} file(s) + SHA-256 read-back + XEX/ELF headers confirmed on FAT32 USB.")
        log(
            "[DONE] Safely EJECT/UNMOUNT your USB stick before unplugging! "
            "On Xbox 360 (17559): unplug Ethernet, forget Wi-Fi, unplug Kinect if attached, set Auto-Off=Disable "
            "and Auto Sign-In=Off, stay at Sign-In screen (do NOT sign into exploit profile!). "
            "Never share screenshots of CPUKey/DVDKey. After XeUnshackle: Hold X = Read-Only NAND dump, "
            "Hold RB = stock dashboard, Hold Y = Winchester XeLL (if Universal/Auto mode), or press nothing = XeLL Launch -> XeLL Reloaded -> xenon.elf "
            "(then plug WIRED Ethernet into your private LAN for garlic-queue --on x360)."
        )

    return True, written


def launch_gui(
    default_usb: str = "",
    default_cache: str = "",
    default_xenon_elf: str = "",
    default_board: str = "auto",
    default_360e: bool = False,
) -> int:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, scrolledtext, ttk
    except Exception as exc:
        print(f"GUI unavailable ({exc}). Run with CLI: --usb /path/to/FAT32_USB", file=sys.stderr)
        return 1

    root = tk.Tk()
    root.title(f"{APP_NAME} v{VERSION}")
    root.geometry("900x760")
    root.minsize(780, 620)

    # Warm, eye-friendly dark theme (low-glare slate palette matching the PS3 & Xbox 360 TV UIs)
    DARK_BG = "#11161E"
    DARK_CARD = "#171E28"
    DARK_FIELD = "#0D1218"
    DARK_BTN = "#222C3A"
    DARK_BTN_HOV = "#2D3B4E"
    DARK_ACCENT = "#28507A"
    DARK_ACCENT_HOV = "#326496"
    DARK_BORDER = "#2B3646"
    DARK_FG = "#D8E1EC"
    DARK_MUTED = "#8B99AA"
    DARK_GREEN = "#6BC497"
    DARK_CYAN = "#76B9F0"
    DARK_AMBER = "#E2B96F"
    DARK_RED = "#E07A7A"

    root.configure(bg=DARK_BG)
    style = ttk.Style(root)
    with contextlib.suppress(Exception):
        style.theme_use("clam")
    style.configure(".", background=DARK_BG, foreground=DARK_FG, fieldbackground=DARK_FIELD, bordercolor=DARK_BORDER)
    style.configure("TFrame", background=DARK_BG)
    style.configure("Card.TFrame", background=DARK_CARD)
    style.configure("TLabel", background=DARK_BG, foreground=DARK_FG)
    style.configure("Muted.TLabel", background=DARK_BG, foreground=DARK_MUTED)
    style.configure("Card.TLabel", background=DARK_CARD, foreground=DARK_FG)
    style.configure("CardMuted.TLabel", background=DARK_CARD, foreground=DARK_MUTED)
    style.configure("TLabelframe", background=DARK_CARD, bordercolor=DARK_BORDER, relief="solid")
    style.configure("TLabelframe.Label", background=DARK_CARD, foreground=DARK_CYAN, font=("TkDefaultFont", 9, "bold"))
    style.configure("TCheckbutton", background=DARK_BG, foreground=DARK_FG, indicatorcolor=DARK_FIELD)
    style.map("TCheckbutton", background=[("active", DARK_BG)], indicatorcolor=[("selected", DARK_GREEN)])
    style.configure("Card.TCheckbutton", background=DARK_CARD, foreground=DARK_FG, indicatorcolor=DARK_FIELD)
    style.map("Card.TCheckbutton", background=[("active", DARK_CARD)], indicatorcolor=[("selected", DARK_GREEN)])
    style.configure("TButton", background=DARK_BTN, foreground=DARK_FG, bordercolor=DARK_BORDER, padding=(10, 5))
    style.map("TButton", background=[("active", DARK_BTN_HOV), ("disabled", "#181E27")], foreground=[("disabled", "#5A6575")])
    style.configure("Accent.TButton", background=DARK_ACCENT, foreground="#E8F0F8", bordercolor=DARK_CYAN, padding=(12, 5))
    style.map("Accent.TButton", background=[("active", DARK_ACCENT_HOV), ("disabled", "#1C2938")], foreground=[("disabled", "#67788C")])
    style.configure("TEntry", fieldbackground=DARK_FIELD, foreground=DARK_FG, insertcolor=DARK_FG, bordercolor=DARK_BORDER)
    style.configure("TCombobox", fieldbackground=DARK_FIELD, background=DARK_BTN, foreground=DARK_FG, arrowcolor=DARK_FG, bordercolor=DARK_BORDER)
    style.map("TCombobox", fieldbackground=[("readonly", DARK_FIELD)], foreground=[("readonly", DARK_FG)])
    style.configure("TProgressbar", background=DARK_GREEN, troughcolor=DARK_FIELD, bordercolor=DARK_BORDER)
    root.option_add("*TCombobox*Listbox.background", DARK_FIELD)
    root.option_add("*TCombobox*Listbox.foreground", DARK_FG)
    root.option_add("*TCombobox*Listbox.selectBackground", DARK_ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#E8F0F8")

    usb_var = tk.StringVar(value=default_usb)
    elf_var = tk.StringVar(value=default_xenon_elf)
    probe_var = tk.StringVar(value="192.168.1.60:8080")
    detected_map: Dict[str, Path] = {}
    autodl_var = tk.BooleanVar(value=True)
    xell_var = tk.BooleanVar(value=True)
    autoxell_var = tk.BooleanVar(value=True)
    nand_ro_var = tk.BooleanVar(value=True)
    board_choices = [p.display_name for p in MOTHERBOARD_PROFILES.values()]
    board_display_to_id = {p.display_name: p.id for p in MOTHERBOARD_PROFILES.values()}
    try:
        _init_prof = resolve_motherboard(board=default_board, x360_e_winchester=default_360e)
    except ValueError:
        _init_prof = MOTHERBOARD_PROFILES["auto"]
    board_var = tk.StringVar(value=_init_prof.display_name)
    debug_plugins_var = tk.BooleanVar(value=False)
    show_adv_var = tk.BooleanVar(value=False)
    status_var = tk.StringVar(value="Step 1: Plug in your FAT32 USB drive and click Refresh USBs (never formats or wipes).")

    log_q: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
    busy_state = {"active": False}
    pad = {"padx": 10, "pady": 4}

    def on_close() -> None:
        if busy_state["active"]:
            messagebox.showwarning(
                "Operation In Progress",
                "A USB write or verification is currently running. Wait for it to finish so your FAT32 USB is not left half-written.",
            )
            return
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)

    # Top friendly welcome / safety banner
    hdr_frm = ttk.Frame(root)
    hdr_frm.pack(fill="x", padx=12, pady=(8, 2))
    ttk.Label(
        hdr_frm,
        text="Xbox 360 One-Click FAT32 USB Builder & Verifier",
        font=("TkDefaultFont", 12, "bold"),
    ).pack(side="left")
    ttk.Label(
        hdr_frm,
        style="Muted.TLabel",
        text=f"v{VERSION}  |  Safe: Never Formats or Wipes",
    ).pack(side="right")

    # Step 1: USB drive
    frm_usb = ttk.LabelFrame(root, text="Step 1: Select Your FAT32 USB Drive Root")
    frm_usb.pack(fill="x", **pad)
    frm_usb.columnconfigure(0, weight=1)

    usb_combo = ttk.Combobox(frm_usb, textvariable=usb_var, width=64)
    usb_combo.grid(row=0, column=0, padx=6, pady=5, sticky="ew")

    def refresh_drives() -> None:
        detected_map.clear()
        drives = detect_fat32_usb_drives()
        labels: List[str] = []
        for d in drives:
            disp = d.display()
            detected_map[disp] = d.path
            labels.append(disp)
        usb_combo["values"] = labels
        if labels:
            if not usb_var.get().strip():
                usb_var.set(labels[0])
            status_var.set(f"Found {len(labels)} removable FAT32 USB drive(s). Ready to preview, build, or verify.")
        else:
            status_var.set("No removable FAT32 USB detected yet. Format on Xbox 360 first, plug into PC, then click Refresh USBs.")

    ttk.Button(frm_usb, text="Refresh USBs", command=refresh_drives).grid(row=0, column=1, padx=4, pady=5)
    ttk.Button(
        frm_usb,
        text="Browse...",
        command=lambda: usb_var.set(filedialog.askdirectory(title="Select FAT32 USB Drive Root") or usb_var.get()),
    ).grid(row=0, column=2, padx=6, pady=5)
    ttk.Label(
        frm_usb,
        style="CardMuted.TLabel",
        text="Tip: Format your USB on the Xbox 360 first (Settings -> System -> Storage -> Y -> Format -> Yes). Existing files stay untouched.",
    ).grid(row=1, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 5))

    # Step 2: Motherboard selection (with plain-English hint)
    frm_board = ttk.LabelFrame(root, text="Step 2: Choose Your Xbox 360 Motherboard (Unsure? Leave on Universal Safe!)")
    frm_board.pack(fill="x", **pad)
    frm_board.columnconfigure(1, weight=1)

    ttk.Label(frm_board, text="Motherboard:", style="Card.TLabel").grid(row=0, column=0, padx=(8, 4), pady=5, sticky="w")
    board_combo = ttk.Combobox(frm_board, textvariable=board_var, values=board_choices, state="readonly", width=62)
    board_combo.grid(row=0, column=1, padx=6, pady=5, sticky="ew")

    board_hint_var = tk.StringVar(value=MOTHERBOARD_PROFILES["auto"].identify_hint)
    board_pkg_var = tk.StringVar(value=MOTHERBOARD_PROFILES["auto"].notes)
    ttk.Label(frm_board, textvariable=board_hint_var, style="CardMuted.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 2))
    ttk.Label(frm_board, textvariable=board_pkg_var, style="Card.TLabel").grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 5))

    def _on_board_change(_evt=None) -> None:
        bid = board_display_to_id.get(board_var.get(), "auto")
        board_hint_var.set(f"How to identify: {MOTHERBOARD_PROFILES[bid].identify_hint}")
        board_pkg_var.set(f"Staged package: {MOTHERBOARD_PROFILES[bid].notes}")

    board_combo.bind("<<ComboboxSelected>>", _on_board_change)
    _on_board_change()

    # Step 3: Optional garlic-queue oracle binary
    frm_elf = ttk.LabelFrame(root, text="Step 3 (Optional): Add garlic-queue Xbox 360 Oracle Binary (xenon_oracle.elf32 -> xenon.elf)")
    frm_elf.pack(fill="x", **pad)
    frm_elf.columnconfigure(0, weight=1)

    ttk.Entry(frm_elf, textvariable=elf_var, width=64).grid(row=0, column=0, padx=6, pady=5, sticky="ew")
    ttk.Button(
        frm_elf,
        text="Pick .elf32...",
        command=lambda: elf_var.set(
            filedialog.askopenfilename(
                title="Select garlic-queue xenon_oracle.elf32 (or xenon.elf)",
                filetypes=[("Xbox 360 ELF32 binary", "*.elf32 *.elf"), ("All files", "*.*")],
            )
            or elf_var.get()
        ),
    ).grid(row=0, column=1, padx=4, pady=5)
    ttk.Button(frm_elf, text="Clear", command=lambda: elf_var.set("")).grid(row=0, column=2, padx=(0, 6), pady=5)
    ttk.Label(
        frm_elf,
        style="CardMuted.TLabel",
        text="Select the 32-bit xenon_oracle.elf32 from console-oracle/x360/ (NOT 64-bit xenon_oracle.elf). Auto-saved as xenon.elf at USB root.",
    ).grid(row=1, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 5))

    # Collapsible Advanced Options (kept tucked away so beginners have a clean default screen)
    adv_toggle_frm = ttk.Frame(root)
    adv_toggle_frm.pack(fill="x", padx=10, pady=(2, 0))
    frm_adv = ttk.LabelFrame(root, text="Advanced Options (Safe Defaults Already Enabled)")

    def _toggle_adv() -> None:
        if show_adv_var.get():
            frm_adv.pack(fill="x", **pad, after=adv_toggle_frm)
        else:
            frm_adv.pack_forget()

    ttk.Checkbutton(
        adv_toggle_frm,
        text="Show Advanced Options (Offline cache, XeLL auto-boot, NAND dumper, xbdm/JRPC2)",
        variable=show_adv_var,
        command=_toggle_adv,
    ).pack(side="left")

    row1 = ttk.Frame(frm_adv, style="Card.TFrame")
    row1.pack(fill="x", padx=6, pady=2)
    ttk.Checkbutton(row1, style="Card.TCheckbutton", text="Auto-download latest verified releases from GitHub", variable=autodl_var).pack(side="left", padx=6)
    autoxell_chk = ttk.Checkbutton(row1, style="Card.TCheckbutton", text="Auto-boot XeLL after XeUnshackle", variable=autoxell_var)

    def _sync_xell_opts() -> None:
        if xell_var.get():
            autoxell_chk.state(["!disabled"])
        else:
            autoxell_var.set(False)
            autoxell_chk.state(["disabled"])

    ttk.Checkbutton(
        row1,
        style="Card.TCheckbutton",
        text="Include XeLL Launch + XeLL Reloaded",
        variable=xell_var,
        command=_sync_xell_opts,
    ).pack(side="left", padx=6)
    autoxell_chk.pack(side="left", padx=6)

    row2 = ttk.Frame(frm_adv, style="Card.TFrame")
    row2.pack(fill="x", padx=6, pady=2)
    ttk.Checkbutton(row2, style="Card.TCheckbutton", text="Include Read-Only NAND Dumper (Hold X)", variable=nand_ro_var).pack(side="left", padx=6)
    ttk.Checkbutton(row2, style="Card.TCheckbutton", text="Include debug plugins (xbdm / JRPC2)", variable=debug_plugins_var).pack(side="left", padx=6)

    # Primary Action Bar
    bar = ttk.Frame(root)
    bar.pack(fill="x", padx=10, pady=6)

    def _selected_usb() -> Optional[Path]:
        raw_choice = usb_var.get().strip().strip('"').strip("'")
        if not raw_choice:
            messagebox.showwarning("Select USB Drive", "Plug in your FAT32 USB drive and click Refresh USBs (or Browse...).")
            return None
        return detected_map.get(raw_choice, Path(raw_choice).expanduser())

    def show_quick_guide() -> None:
        messagebox.showinfo(
            "Xbox 360 Quick Start & Controller Guide",
            "1) Prep Console (Dashboard 2.0.17559.0):\n"
            "   - Unplug Ethernet & forget Wi-Fi networks before running ABadAvatar.\n"
            "   - Unplug Kinect if attached (improves exploit reliability).\n"
            "   - Set Auto-Off = Disable and Auto Sign-In = Off.\n"
            "   - Tip: If ABadAvatar stalls repeatedly, set Console Language to English\n"
            "     and rebuild cleanly so Content/ and BadUpdatePayload/ match v1.3-beta.\n\n"
            "2) Boot With This USB Stick:\n"
            "   - Safely EJECT the USB from your PC and plug into Xbox 360.\n"
            "   - Power on and WAIT at the Sign-In screen (do NOT sign into the exploit profile!).\n\n"
            "3) Controller Shortcuts After XeUnshackle Runs:\n"
            "   - Hold X  : Simple 360 NAND Flasher Read-Only (safe backup, cannot write NAND).\n"
            "   - Hold Y  : Winchester XeLL Reloaded (when built with Universal Safe / Auto).\n"
            "   - Hold RB : Return to the stock NXE dashboard.\n"
            "   - Hold nothing : Auto-boot XeLL Launch -> XeLL Reloaded -> xenon.elf.\n\n"
            "4) Connect garlic-queue:\n"
            "   - Once XeLL / the Xbox 360 Oracle screen appears, plug in WIRED Ethernet\n"
            "     to your private home LAN (libxenon has no Wi-Fi) and use --on x360.\n"
            "   - Never share screenshots of your CPU Key or DVD Key!",
        )

    # Progress & Status Bar
    prog_frm = ttk.Frame(root)
    prog_frm.pack(fill="x", padx=10, pady=(0, 4))
    ttk.Label(prog_frm, textvariable=status_var).pack(side="left", fill="x", expand=True)
    pbar = ttk.Progressbar(prog_frm, mode="indeterminate", length=180)
    pbar.pack(side="right", padx=(8, 0))

    log_box = scrolledtext.ScrolledText(
        root,
        height=14,
        state="disabled",
        wrap="word",
        bg=DARK_FIELD,
        fg=DARK_FG,
        insertbackground=DARK_FG,
        selectbackground=DARK_ACCENT,
        selectforeground="#E8F0F8",
        relief="solid",
        bd=1,
        highlightthickness=1,
        highlightbackground=DARK_BORDER,
        highlightcolor=DARK_CYAN,
        font=("TkFixedFont", 9),
    )
    log_box.tag_configure("ok", foreground=DARK_GREEN)
    log_box.tag_configure("info", foreground=DARK_CYAN)
    log_box.tag_configure("warn", foreground=DARK_AMBER)
    log_box.tag_configure("err", foreground=DARK_RED)
    log_box.tag_configure("muted", foreground=DARK_MUTED)
    log_box.pack(fill="both", expand=True, padx=10, pady=(0, 6))

    # Bottom LAN oracle probe bar
    frm_probe = ttk.LabelFrame(root, text="Optional: Test Running Xbox 360 Oracle on Your Private LAN (Wired Ethernet)")
    frm_probe.pack(fill="x", padx=10, pady=(0, 8))
    ttk.Label(frm_probe, text="Xbox 360 IP:Port:", style="Card.TLabel").pack(side="left", padx=(8, 4), pady=4)
    ttk.Entry(frm_probe, textvariable=probe_var, width=24).pack(side="left", padx=4, pady=4)

    def copy_log() -> None:
        txt = log_box.get("1.0", "end").strip()
        if not txt:
            return
        root.clipboard_clear()
        root.clipboard_append(txt)
        status_var.set("Log copied to clipboard.")

    def save_log_file() -> None:
        txt = log_box.get("1.0", "end").strip()
        if not txt:
            return
        dest_str = filedialog.asksaveasfilename(
            title="Save Builder Log",
            defaultextension=".log",
            initialfile="x360_usb_builder.log",
            filetypes=[("Log files", "*.log *.txt"), ("All files", "*.*")],
        )
        if not dest_str:
            return
        dest_p = Path(dest_str)
        if dest_p.is_symlink():
            messagebox.showerror("Refused Symlink", f"Refused to write log through symlink: {dest_p}")
            return
        try:
            dest_p.write_text(txt + "\n", encoding="utf-8")
            status_var.set(f"Saved log to {dest_p.name}")
        except OSError as exc:
            messagebox.showerror("Save Log Failed", str(exc))

    def append_log(line: str) -> None:
        tag = "muted"
        if line.startswith(("[OK]", "[VERIFIED]", "[DONE]")):
            tag = "ok"
        elif line.startswith(("[ERROR]",)):
            tag = "err"
        elif line.startswith(("[WARN]", "[OVERRIDE]")):
            tag = "warn"
        elif line.startswith(("[DOWNLOAD]", "[PLAN]", "[BOARD]", "[USB]", "[ORACLE]", "[AUDIT]", "[PROBE]", "[DRY-RUN]", "[BACKUP]")):
            tag = "info"
        log_box.configure(state="normal")
        log_box.insert("end", line + "\n", tag)
        log_box.see("end")
        log_box.configure(state="disabled")

    def clear_log() -> None:
        log_box.configure(state="normal")
        log_box.delete("1.0", "end")
        log_box.configure(state="disabled")

    def _set_busy(active: bool, label: str = "") -> None:
        busy_state["active"] = active
        state_flag = ["disabled"] if active else ["!disabled"]
        for btn in (build_btn, preview_btn, verify_btn, probe_btn):
            btn.state(state_flag)
        if active:
            pbar.start(12)
            if label:
                status_var.set(label)
        else:
            pbar.stop()

    def poll_queue() -> None:
        try:
            while True:
                kind, payload = log_q.get_nowait()
                if kind == "log":
                    append_log(str(payload))
                elif kind == "status":
                    status_var.set(str(payload))
                elif kind == "done":
                    ok, title, msg_text = payload
                    _set_busy(False)
                    status_var.set(title if ok else f"{title} — check log below.")
                    if ok:
                        messagebox.showinfo(title, msg_text)
                    else:
                        messagebox.showerror(title, msg_text)
        except queue.Empty:
            pass
        root.after(100, poll_queue)

    def on_verify() -> None:
        usb_path = _selected_usb()
        if usb_path is None:
            return
        clear_log()
        _set_busy(True, "Auditing FAT32 USB stick (read-only)...")

        def worker() -> None:
            try:
                log_q.put(("log", f"[AUDIT] Read-only pre-flight audit of {usb_path}..."))
                ok, oks, warns, errs = audit_usb_stick(usb_path)
                for m in oks:
                    log_q.put(("log", f"[OK] {m}"))
                for m in warns:
                    log_q.put(("log", f"[WARN] {m}"))
                for m in errs:
                    log_q.put(("log", f"[ERROR] {m}"))
                log_q.put((
                    "done",
                    (
                        ok,
                        "USB Audit Passed" if ok else "USB Audit Found Issues",
                        "All core FAT32 USB checks passed (read-only audit)." if ok else "\n".join(errs),
                    ),
                ))
            except Exception as exc:
                log_q.put(("log", f"[ERROR] Unexpected audit error: {exc}"))
                log_q.put(("done", (False, "USB Audit Error", str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    def on_probe() -> None:
        addr = probe_var.get().strip()
        clear_log()
        _set_busy(True, f"Checking Xbox 360 oracle at {addr}...")

        def worker() -> None:
            try:
                log_q.put(("log", f"[PROBE] Checking {addr} (private LAN only, no key sent)..."))
                ok, msg = probe_x360_oracle_lan(addr)
                log_q.put(("log", f"[{'OK' if ok else 'WARN'}] {msg}"))
                log_q.put(("done", (ok, "Oracle Reachable" if ok else "Oracle Not Reachable", msg)))
            except Exception as exc:
                log_q.put(("log", f"[ERROR] Unexpected probe error: {exc}"))
                log_q.put(("done", (False, "Probe Error", str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    def _run_build(is_dry: bool) -> None:
        usb_path = _selected_usb()
        if usb_path is None:
            return
        raw_elf = elf_var.get().strip().strip('"').strip("'")
        elf_path = Path(raw_elf).expanduser() if raw_elf else None

        ok_usb, usb_msg, _free = validate_existing_fat32_usb(usb_path, check_writable=not is_dry)
        if not ok_usb:
            messagebox.showerror("Unsafe or Invalid USB Target", usb_msg)
            return
        if elf_path is not None:
            ok_elf, elf_msg = validate_xenon_elf_file(elf_path)
            if not ok_elf:
                messagebox.showerror("Invalid xenon.elf Binary", elf_msg)
                return

        board_id = board_display_to_id.get(board_var.get(), "auto")
        if not is_dry:
            preview = format_usb_preview(usb_path)
            confirmed = messagebox.askyesno(
                "Confirm Write to FAT32 USB",
                f"{preview}\n"
                f"Motherboard Profile: {MOTHERBOARD_PROFILES[board_id].display_name}\n\n"
                "Download and stage ABadAvatar + XeUnshackle + XeLL Launch + Read-Only NAND Dumper here?\n"
                "Nothing else on the stick will be formatted or deleted.",
            )
            if not confirmed:
                return

        clear_log()
        _set_busy(True, "Previewing planned USB files..." if is_dry else "Downloading, staging & verifying FAT32 USB...")
        cache_path = Path(default_cache).expanduser() if default_cache else default_cache_dir()

        def worker() -> None:
            def qlog(m: str) -> None:
                log_q.put(("log", m))

            try:
                plan = build_plan(
                    usb_root=usb_path,
                    cache_dir=cache_path,
                    auto_download=bool(autodl_var.get()),
                    include_xell=bool(xell_var.get()),
                    auto_boot_xell=bool(autoxell_var.get()),
                    include_nand_dumper=bool(nand_ro_var.get()),
                    include_debug_plugins=bool(debug_plugins_var.get()),
                    board=board_id,
                    xenon_elf_path=elf_path,
                    check_writable=not is_dry,
                    log=qlog,
                )
                for w in plan.warnings:
                    qlog(f"[WARN] {w}")
                if plan.errors:
                    for e in plan.errors:
                        qlog(f"[ERROR] {e}")
                    log_q.put(("done", (False, "Build Stopped", "\n".join(plan.errors))))
                    return

                ok, _written = execute_plan(plan, dry_run=is_dry, log=qlog)
                log_q.put((
                    "done",
                    (
                        ok,
                        "Preview Complete" if is_dry else ("USB Ready!" if ok else "Build Failed"),
                        (
                            "Dry-run preview complete (zero files were written to USB)."
                            if is_dry
                            else "FAT32 USB is ready & SHA-256 verified!\n\n"
                            "Safely EJECT your USB drive before moving it to your Xbox 360."
                        )
                        if ok
                        else "Write or verification failed; see log.",
                    ),
                ))
            except Exception as exc:
                qlog(f"[ERROR] Unexpected build error: {exc}")
                log_q.put(("done", (False, "Build Error", str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    build_btn = ttk.Button(bar, text="1-Click Build Xbox 360 USB", style="Accent.TButton", command=lambda: _run_build(False))
    build_btn.pack(side="left", padx=4)
    preview_btn = ttk.Button(bar, text="Preview (Safe Dry Run)", command=lambda: _run_build(True))
    preview_btn.pack(side="left", padx=4)
    verify_btn = ttk.Button(bar, text="Verify USB (Read-Only)", command=on_verify)
    verify_btn.pack(side="left", padx=4)
    ttk.Button(bar, text="Quick Guide & Controls", command=show_quick_guide).pack(side="left", padx=4)
    ttk.Button(bar, text="Save Log...", command=save_log_file).pack(side="right", padx=4)
    ttk.Button(bar, text="Copy Log", command=copy_log).pack(side="right", padx=4)

    probe_btn = ttk.Button(frm_probe, text="Test LAN Oracle", command=on_probe)
    probe_btn.pack(side="left", padx=4, pady=4)

    refresh_drives()
    append_log("Welcome! 1) Pick your FAT32 USB  2) Choose your motherboard (or leave Universal Safe)  3) Click 1-Click Build.")
    append_log("Tip: Click 'Preview (Safe Dry Run)' anytime to inspect every file without writing a byte.")
    root.after(100, poll_queue)
    root.mainloop()
    return 0

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} v{VERSION} — Standalone FAT32 USB builder & pre-flight verifier (no garlic-queue dependency)."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument("--usb", type=str, default="", help="Path to already-formatted FAT32 USB drive root (e.g. E:\\ or /media/<user>/XBOX360)")
    parser.add_argument("--cache", type=str, default="", help="Optional download/cache folder for release zips or extracted folders")
    parser.add_argument("--xenon-elf", type=str, default="", help="Optional path to garlic-queue xenon_oracle.elf32 (auto-renamed to xenon.elf)")
    parser.add_argument("--system-update", type=str, default="", help="Optional path to offline 17559 $SystemUpdate zip/folder")
    parser.add_argument("--list-usb", action="store_true", help="List detected removable FAT32 USB drives and exit")
    parser.add_argument("--verify", action="store_true", help="Run a read-only pre-flight audit on --usb without writing anything")
    parser.add_argument("--probe-oracle", type=str, default="", help="Check if an Xbox 360 xenon.elf oracle answers on private LAN (e.g. 192.168.1.60:8080)")
    parser.add_argument("--no-download", action="store_true", help="Offline mode: use only archives/folders already inside --cache")
    parser.add_argument("--no-xell", action="store_true", help="Skip XeLL Launch + XeLL Reloaded")
    parser.add_argument("--no-auto-boot-xell", action="store_true", help="Do not set launch.ini Default to XeLL Launch")
    parser.add_argument("--no-nand-dumper", action="store_true", help="Skip Read-Only Simple 360 NAND Flasher")
    parser.add_argument("--include-debug-plugins", action="store_true", help="Also copy xbdm.xex / JRPC2.xex from XeUnshackle")
    parser.add_argument(
        "--board",
        type=str,
        default="auto",
        help=(
            "Target Xbox 360 motherboard: auto (universal safe, stages both XeLL builds), "
            "xenon, zephyr, opus, falcon, jasper, trinity, corona, or winchester (default: auto)"
        ),
    )
    parser.add_argument("--list-boards", action="store_true", help="Print Xbox 360 motherboard identification & package table and exit")
    parser.add_argument("--360e", dest="x360_e", action="store_true", help="Shortcut for --board winchester (late Xbox 360 E Winchester)")
    parser.add_argument("--dry-run", action="store_true", help="Preview every file without writing to USB")
    parser.add_argument("--yes", "-y", action="store_true", help="Skip interactive confirmation prompt in CLI mode")
    parser.add_argument("--gui", action="store_true", help="Launch the one-click desktop GUI")
    args = parser.parse_args(argv)

    if args.list_boards:
        for prof in MOTHERBOARD_PROFILES.values():
            print(f"{prof.id:11s} | {prof.display_name}")
            print(f"            | Identify: {prof.identify_hint}")
            print(f"            | Package : {prof.notes}")
        return 0

    if args.probe_oracle:
        ok, msg = probe_x360_oracle_lan(args.probe_oracle)
        print(f"[{'OK' if ok else 'ERROR'}] {msg}")
        return 0 if ok else 1

    if args.list_usb:
        drives = detect_fat32_usb_drives()
        if not drives:
            print("No removable FAT32 USB drives detected automatically. Format your USB as FAT32 and mount it first.")
            return 0
        for d in drives:
            print(d.display())
        return 0

    if args.verify:
        if not args.usb:
            parser.error("--verify requires --usb /path/to/FAT32_USB_ROOT")
        ok, oks, warns, errs = audit_usb_stick(Path(args.usb).expanduser())
        for m in oks:
            print(f"[OK] {m}")
        for m in warns:
            print(f"[WARN] {m}")
        for m in errs:
            print(f"[ERROR] {m}", file=sys.stderr)
        return 0 if ok else 1

    if args.gui or not args.usb:
        return launch_gui(
            default_usb=args.usb,
            default_cache=args.cache,
            default_xenon_elf=args.xenon_elf,
            default_board=args.board,
            default_360e=args.x360_e,
        )

    usb_path = Path(args.usb).expanduser()
    cache_path = Path(args.cache).expanduser() if args.cache else default_cache_dir()
    elf_path = Path(args.xenon_elf).expanduser() if args.xenon_elf else None
    sysupd_path = Path(args.system_update).expanduser() if args.system_update else None

    plan = build_plan(
        usb_root=usb_path,
        cache_dir=cache_path,
        auto_download=not args.no_download,
        include_xell=not args.no_xell,
        auto_boot_xell=not args.no_auto_boot_xell,
        include_nand_dumper=not args.no_nand_dumper,
        include_debug_plugins=args.include_debug_plugins,
        board=args.board,
        x360_e_winchester=args.x360_e,
        xenon_elf_path=elf_path,
        system_update_path=sysupd_path,
        check_writable=not args.dry_run,
        log=print,
    )
    for w in plan.warnings:
        print(f"[WARN] {w}")
    if plan.errors:
        for e in plan.errors:
            print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    if not args.dry_run and not args.yes:
        if not sys.stdin.isatty():
            print(
                "[ERROR] Non-interactive shell detected without --yes or --dry-run (fail-closed). "
                "Preview with --dry-run, then re-run with --yes to confirm writing to the USB stick.",
                file=sys.stderr,
            )
            return 1
        print(format_usb_preview(usb_path))
        ans = input(
            f"Write {len(plan.copies)} file(s) ({plan.total_bytes:,} bytes) to {usb_path.resolve()}? [y/N]: "
        ).strip().lower()
        if ans not in ("y", "yes"):
            print("Cancelled.")
            return 0

    ok, _written = execute_plan(plan, dry_run=args.dry_run, log=print)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
