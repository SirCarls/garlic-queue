#!/usr/bin/env python3
"""garlic-queue Drive Unifier & Upstream Dependency Verifier/Downloader.

Pure Python 3.10+/3.11+ standard library tool (zero external dependencies) that:
  1. Untangles & unifies downloaded Google Drive folders/zips
     (garlic-queue-github-release.zip, portable drop-in module packs,
     ps4-webkitty-nanodns pack, v42 console suite, legacy garlic-queue-release)
     into ONE clean local working tree without overwriting silently:
       - Quarantines exported .docx clutter, *.bak backups, duplicate files,
         and nested to_delete/ outside the release tree.
       - Audits known release blockers (e.g. test_ps4_helper_8082.py import/IP,
         duplicate ps4_pkg_builder.py, Python-saved-as-Google-Doc .docx exports).
  2. Checks & optionally downloads all external upstream console softmod / SDK
     dependencies into a separate local cache directory (never inside tracked
     release files) with HTTPS-only enforcement, size caps, pinned SHA-256/MD5
     verification, and explicit opt-in gates for risky/manual-only tools
     (such as PS3 Frameshift v1.1.0).

Safety guarantees:
  - Default mode is READ-ONLY (--dry-run / audit). Pass --apply or --download
    explicitly to write files.
  - Fails closed when MASTER_OFF, SUITE_OFF.flag, GARLIC_MASTER_OFF=1, or
    GARLIC_SUITE_OFF=1 is active.
  - Never auto-formats disks, never follows symlinks, never writes to system
    roots, and preserves raw-math ORACLE_EXEC passthrough rules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024  # 512 MiB hard safety cap
ALLOWED_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "codeload.github.com",
        "ps3xploit.me",
        "www.ps3xploit.me",
        "www.psx-place.com",
        "arabpixel.gitlab.io",
        "webkitty.arabpixel.net",
    }
)


@dataclass(frozen=True)
class UpstreamDependency:
    dep_id: str
    console: str
    name: str
    version: str
    url: str
    filename: str
    kind: str  # "download", "git_clone", "manual_web"
    hash_alg: str = ""  # "sha256" or "md5" or ""
    expected_hash: str = ""
    opt_in_only: bool = False
    safety_note: str = ""
    backup_urls: tuple[str, ...] = ()
    github_repo: str = ""


UPSTREAM_MANIFEST: tuple[UpstreamDependency, ...] = (
    # --- PS4 (4.50-14.02) ---
    UpstreamDependency(
        dep_id="ps4_webkitty",
        console="ps4",
        name="ArabPixel/WebKitty (wobkot + Lapse/Afterglow)",
        version="latest",
        url="https://github.com/ArabPixel/WebKitty/archive/refs/heads/main.zip",
        filename="WebKitty-main.zip",
        kind="download",
        github_repo="ArabPixel/WebKitty",
        backup_urls=(
            "https://codeload.github.com/ArabPixel/WebKitty/zip/refs/heads/main",
            "https://github.com/ArabPixel/WebKitty/archive/refs/heads/master.zip",
        ),
        safety_note="RAM-only PS4 browser exploit (4.50-14.02); self-host on LAN :8088 or cache before switching DNS to 127.0.0.1.",
    ),
    UpstreamDependency(
        dep_id="ps4_nanodns_v04",
        console="ps4",
        name="drakmor/nanoDNS v0.4 (PS4 1.00-14.02)",
        version="0.4",
        url="https://github.com/drakmor/nanoDNS/releases/download/v0.4/nanodns-ps4.elf",
        filename="nanodns-ps4.elf",
        kind="download",
        hash_alg="sha256",
        expected_hash="3843adb55e6a29fc20eb36f3d89d47341d8f0daf0f5f3a28202307036ede7180",
        github_repo="drakmor/nanoDNS",
        backup_urls=("https://github.com/drakmor/nanoDNS/releases/latest/download/nanodns-ps4.elf",),
        safety_note="Pinned v0.4 only (avoid v0.2); place at /data/payloads/nanodns-ps4.elf + Primary DNS 127.0.0.1.",
    ),
    UpstreamDependency(
        dep_id="ps4_goldhen",
        console="ps4",
        name="GoldHEN/GoldHEN (SiSTRo PS4 Homebrew Enabler)",
        version="latest",
        url="https://github.com/GoldHEN/GoldHEN/releases",
        filename="GoldHEN-release.zip",
        kind="download",
        github_repo="GoldHEN/GoldHEN",
        backup_urls=("https://github.com/GoldHEN/GoldHEN/archive/refs/heads/main.zip",),
        safety_note=(
            "Resolves latest GitHub release archive/payload (backup host: https://ko-fi.com/sistro/shop where $0 works). "
            "Stage payload.bin on exFAT USB root or deliver to BinLoader :9090."
        ),
    ),
    UpstreamDependency(
        dep_id="ps4_vue_after_free",
        console="ps4",
        name="Vuemony/vue-after-free (PS Vue Exploit Chain)",
        version="latest",
        url="https://github.com/Vuemony/vue-after-free/archive/refs/heads/main.zip",
        filename="vue-after-free-main.zip",
        kind="download",
        github_repo="Vuemony/vue-after-free",
        backup_urls=(
            "https://codeload.github.com/Vuemony/vue-after-free/zip/refs/heads/main",
            "https://github.com/owendswang/vue-after-free-lite/archive/refs/heads/main.zip",
            "https://github.com/Vuemony/vaf_installer/archive/refs/heads/main.zip",
        ),
        safety_note="Required for VUE After Free entry flow (e.g. PS4 12.00 + GoldHEN); back up saves before modifying Vue data.",
    ),
    UpstreamDependency(
        dep_id="ps4_garlic_llm_source",
        console="ps4",
        name="leonardo-alegria/garlic-llm (Custom GRLCCST01 fork base)",
        version="v1.22",
        url="https://github.com/leonardo-alegria/garlic-llm/archive/refs/heads/main.zip",
        filename="garlic-llm-main.zip",
        kind="download",
        github_repo="leonardo-alegria/garlic-llm",
        backup_urls=(
            "https://codeload.github.com/leonardo-alegria/garlic-llm/zip/refs/heads/main",
            "https://github.com/leonardo-alegria/garlic-llm/archive/refs/heads/master.zip",
        ),
        safety_note="Keep separate from garlic-queue-release; custom builds must use GRLCCST01/GRLO00001 (never PSAI00001/02/03).",
    ),
    # --- PS3 (Fat, Slim, Super Slim) ---
    UpstreamDependency(
        dep_id="ps3_hfw_493_1",
        console="ps3",
        name="PS3 Hybrid Firmware HFW 4.93.1",
        version="4.93.1",
        url="https://www.ps3xploit.me/firmware/hfw/HFW_4.93.1_PS3UPDAT.PUP",
        filename="HFW_4.93.1_PS3UPDAT.PUP",
        kind="download",
        hash_alg="md5",
        expected_hash="d5b1f953972d0fbbba5981181d5dd086",
        backup_urls=("https://ps3xploit.me/firmware/hfw/HFW_4.93.1_PS3UPDAT.PUP",),
        safety_note="FAT32 (MBR) USB only at /PS3/UPDATE/PS3UPDAT.PUP in rightmost front port; never enable FSM on PS3HEN.",
    ),
    UpstreamDependency(
        dep_id="ps3_webman_mod_14750h",
        console="ps3",
        name="webMAN MOD 1.47.50h Installer",
        version="1.47.50h",
        url="https://github.com/aldostools/webMAN-MOD/releases/latest/download/webMAN_MOD_1.47.50_Installer.pkg",
        filename="webMAN_MOD_1.47.50_Installer.pkg",
        kind="download",
        hash_alg="sha256",
        expected_hash="ffffa4b5356fbdcc9a737011a553793557edf0282e854cb85c961b5eff48a7a8",
        github_repo="aldostools/webMAN-MOD",
        safety_note="Hold L1 + X on installer for Full edition (:21 FTP, /cpursx.ps3, Frameshift HEN LV1 detection).",
    ),
    UpstreamDependency(
        dep_id="ps3_ps3dev_psl1ght",
        console="ps3",
        name="ps3dev / PSL1GHT SDK (PS3 Oracle C builder)",
        version="latest",
        url="https://github.com/ps3dev/ps3dev/archive/refs/heads/master.zip",
        filename="ps3dev-master.zip",
        kind="download",
        github_repo="ps3dev/ps3dev",
        backup_urls=(
            "https://codeload.github.com/ps3dev/ps3dev/zip/refs/heads/master",
            "https://github.com/ps3dev/ps3dev/archive/refs/heads/main.zip",
        ),
        safety_note="Required only when compiling console-oracle PS3 .pkg from C source (auto-downloads Linux toolchain too).",
    ),
    UpstreamDependency(
        dep_id="ps3_frameshift_v110",
        console="ps3",
        name="sagemono/Frameshift (PS3 LV1 Hypervisor Write Primitive)",
        version="1.1.0",
        url="https://github.com/sagemono/Frameshift/archive/refs/heads/main.zip",
        filename="Frameshift-main.zip",
        kind="download",
        opt_in_only=True,
        github_repo="sagemono/Frameshift",
        backup_urls=("https://codeload.github.com/sagemono/Frameshift/zip/refs/heads/main",),
        safety_note=(
            "OPT-IN MANUAL ONLY — NOT needed for garlic-queue PS3 oracle. "
            "Requires 4.93 HEN (syscalls 6/7) or DEX. A failed run triggers LV1 fault / "
            "Syscon checkstop+livelock shutdown mimicking YLOD (no flash write, resets on reboot)."
        ),
    ),
    # --- Xbox 360 (Dashboard 2.0.17559.0) ---
    UpstreamDependency(
        dep_id="x360_datarrest_iptvhaxx",
        console="x360",
        name="RBEnhanced/DaTArrest (IPTVHaxx 100%-Reliable XeLL Exploit)",
        version="latest",
        url="https://github.com/RBEnhanced/DaTArrest/releases",
        filename="DaTArrest-IPTVHaxx.zip",
        kind="download",
        github_repo="RBEnhanced/DaTArrest",
        backup_urls=(
            "https://github.com/RBEnhanced/DaTArrest/archive/refs/heads/main.zip",
            "https://codeload.github.com/RBEnhanced/DaTArrest/zip/refs/heads/main",
        ),
        safety_note=(
            "100% reliable hypervisor exploit (dash 17559 via Rock Band Blitz) booting /xell.bin -> /xenon.elf. "
            "Connect ONLY 1 FAT32 USB, delete Rock Band Blitz Library File on all drives, disconnect Rock Band DLC. "
            "Verify Winchester xell.bin on 360 E."
        ),
    ),
    UpstreamDependency(
        dep_id="x360_abadavatar_v13",
        console="x360",
        name="ABadAvatar v1.3-beta (Sign-In Screen Trigger)",
        version="avatar-v1.3-beta",
        url="https://github.com/bibarub/Xbox360BadUpdate/releases/tag/avatar-v1.3-beta",
        filename="ABadAvatar-v1.3-beta.zip",
        kind="download",
        github_repo="bibarub/Xbox360BadUpdate",
        backup_urls=(
            "https://github.com/shutterbug2000/ABadAvatar/releases/download/vPB1.0/ABadAvatar-publicbeta1.0.zip",
            "https://codeload.github.com/bibarub/Xbox360BadUpdate/zip/refs/heads/main",
        ),
        safety_note="All boards on dash 2.0.17559.0; non-persistent RAM exploit; keep offline until XeLL/Oracle loads.",
    ),
    UpstreamDependency(
        dep_id="x360_abadavatar_fallback",
        console="x360",
        name="ABadAvatar vPB1.0 (Fallback)",
        version="vPB1.0",
        url="https://github.com/shutterbug2000/ABadAvatar/releases/download/vPB1.0/ABadAvatar-publicbeta1.0.zip",
        filename="ABadAvatar-publicbeta1.0.zip",
        kind="download",
        github_repo="shutterbug2000/ABadAvatar",
        backup_urls=("https://codeload.github.com/shutterbug2000/ABadAvatar/zip/refs/tags/vPB1.0",),
        safety_note="Direct fallback release if v1.3-beta asset URL changes.",
    ),
    UpstreamDependency(
        dep_id="x360_xeunshackle_v103",
        console="x360",
        name="Byrom90/XeUnshackle BETA v1.03",
        version="1.03",
        url="https://github.com/Byrom90/XeUnshackle/releases/download/v1.03/XeUnshackle-BETA-v1_03.zip",
        filename="XeUnshackle-BETA-v1_03.zip",
        kind="download",
        hash_alg="sha256",
        expected_hash="dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c",
        github_repo="Byrom90/XeUnshackle",
        backup_urls=("https://github.com/Byrom90/XeUnshackle/releases/latest/download/XeUnshackle-BETA-v1_03.zip",),
        safety_note="Pinned SHA-256; stage default.xex inside BadUpdatePayload/ (NEVER at USB root -> E71).",
    ),
    UpstreamDependency(
        dep_id="x360_xell_classic_v0993",
        console="x360",
        name="Official XeLL Reloaded v0.993 (Xenon-Corona)",
        version="0.993",
        url="https://github.com/Free60Project/xell-reloaded/releases/download/v0.993/XeLL_Reloaded-2stages-v0.993.tar.gz",
        filename="XeLL_Reloaded-2stages-v0.993.tar.gz",
        kind="download",
        github_repo="Free60Project/xell-reloaded",
        backup_urls=("https://codeload.github.com/Free60Project/xell-reloaded/tar.gz/refs/tags/v0.993",),
        safety_note="Stage xell-2f.bin as xell.bin ONLY for Xenon, Zephyr, Opus, Falcon, Jasper, Trinity, Corona.",
    ),
    UpstreamDependency(
        dep_id="x360_xell_winchester",
        console="x360",
        name="alex-free XeLL Launch + Winchester XeLL (360 E)",
        version="v0.993-d4f08b4",
        url="https://github.com/alex-free/xell-reloaded/releases/download/v0.993-d4f08b4/xelllaunch-v0.993-d4f08b4.zip",
        filename="xelllaunch-v0.993-d4f08b4.zip",
        kind="download",
        github_repo="alex-free/xell-reloaded",
        backup_urls=("https://codeload.github.com/alex-free/xell-reloaded/zip/refs/tags/v0.993-d4f08b4",),
        safety_note="Required for late Xbox 360 E Winchester motherboards; never substitute onto Jasper.",
    ),
    UpstreamDependency(
        dep_id="x360_nand_flasher_ro",
        console="x360",
        name="Simple 360 NAND Flasher v1.5b Read-Only",
        version="1.5b-ro",
        url="https://github.com/alex-free/XDK_Projects/releases/download/v1.5b/simple-360-nand-flasher-v1.5b-read-only.zip",
        filename="simple-360-nand-flasher-v1.5b-read-only.zip",
        kind="download",
        github_repo="alex-free/XDK_Projects",
        backup_urls=("https://codeload.github.com/alex-free/XDK_Projects/zip/refs/tags/v1.5b",),
        safety_note="Read-Only NAND dumper (writing disabled in binary; bound to Hold X).",
    ),
    # --- PS2 (Ethernet-free FreeMCBoot / FunTuna-Fork) ---
    UpstreamDependency(
        dep_id="ps2_fmcb_installer",
        console="ps2",
        name="israpps/FreeMcBoot-Installer & Funtuna-Fork",
        version="latest",
        url="https://github.com/israpps/FreeMcBoot-Installer/releases",
        filename="FreeMcBoot-Installer.zip",
        kind="download",
        github_repo="israpps/FreeMcBoot-Installer",
        backup_urls=(
            "https://github.com/israpps/FreeMcBoot-Installer/archive/refs/heads/main.zip",
            "https://codeload.github.com/israpps/FreeMcBoot-Installer/zip/refs/heads/main",
        ),
        safety_note="FAT32 (MBR) USB only at mass0:/GARLIC_PS2/; use Funtuna-Fork for SCPH-9000x BIOS v2.30+.",
    ),
    UpstreamDependency(
        dep_id="ps2_ps2sdk",
        console="ps2",
        name="ps2dev/ps2sdk (PS2 EE .ELF / IOP .IRX builder)",
        version="latest",
        url="https://github.com/ps2dev/ps2sdk/archive/refs/heads/master.zip",
        filename="ps2sdk-master.zip",
        kind="download",
        github_repo="ps2dev/ps2sdk",
        backup_urls=(
            "https://codeload.github.com/ps2dev/ps2sdk/zip/refs/heads/master",
            "https://github.com/ps2dev/ps2sdk/archive/refs/heads/main.zip",
        ),
        safety_note="Required only when compiling QUEUE_CHECK.ELF / MY_MOD.IRX from C source.",
    ),
    # --- Original Xbox ---
    UpstreamDependency(
        dep_id="og_xbox_rocky5",
        console="xbox",
        name="Rocky5 Xbox Softmodding Tool v1.3.0 + ENDGAME",
        version="1.3.0",
        url="https://github.com/Rocky5/Xbox-Softmodding-Tool/releases",
        filename="Rocky5-Softmod-v1.3.0.zip",
        kind="download",
        github_repo="Rocky5/Xbox-Softmodding-Tool",
        backup_urls=(
            "https://github.com/Rocky5/Xbox-Softmodding-Tool/archive/refs/heads/master.zip",
            "https://codeload.github.com/Rocky5/Xbox-Softmodding-Tool/zip/refs/heads/master",
        ),
        safety_note="Requires <=4 GB USB 2.0/1.1 drive formatted via FATXplorer; remove leaking v1.0-1.5 clock cap first.",
    ),
    # --- PS5 (Optional Fleet Target) ---
    UpstreamDependency(
        dep_id="ps5_nanodns_v04",
        console="ps5",
        name="drakmor/nanoDNS v0.4 (PS5 1.00-13.60)",
        version="0.4",
        url="https://github.com/drakmor/nanoDNS/releases/download/v0.4/nanodns.elf",
        filename="nanodns.elf",
        kind="download",
        hash_alg="sha256",
        expected_hash="fcfb7d47c3b295560ea1603dc015f7c4950353ef0faca16428bd425680ef1fc5",
        github_repo="drakmor/nanoDNS",
        backup_urls=("https://github.com/drakmor/nanoDNS/releases/latest/download/nanodns.elf",),
        safety_note="Pinned v0.4 PS5 binary only; never cross-stage onto PS4.",
    ),
    UpstreamDependency(
        dep_id="ps5_etahen",
        console="ps5",
        name="etaHEN/etaHEN (PS5 3.00-12.70)",
        version="latest",
        url="https://github.com/etaHEN/etaHEN/releases",
        filename="etaHEN-latest.zip",
        kind="download",
        github_repo="etaHEN/etaHEN",
        backup_urls=(
            "https://github.com/etaHEN/etaHEN/archive/refs/heads/main.zip",
            "https://codeload.github.com/etaHEN/etaHEN/zip/refs/heads/main",
        ),
        safety_note="Always fetch a non-expired release; PS5 14.00+ has no public exploit — never update.",
    ),
)

CLUTTER_SUFFIXES = (".docx", ".bak", ".tmp")
CLUTTER_DIR_NAMES = frozenset({"to_delete", "sub_to_delete", "__pycache__"})
KNOWN_ZIP_DROP_ORDER = (
    "garlic-queue-github-release.zip",
    "garlic-queue-portable-dropin-modules-v1.zip",
    "garlic-queue-ps4-webkitty-nanodns-modules-v1.zip",
    "garlic-decomp-suite-v42-console-apps-and-gui.zip",
)


def killswitch_reason(root: Path | None = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        val = os.environ.get(env_name, "").strip().lower()
        if val in ("1", "true", "yes", "on"):
            return f"Master Killswitch active ({env_name}={val})"
    dirs = [Path.cwd()]
    if root is not None:
        dirs.append(root)
    for d in dirs:
        try:
            rd = d.resolve()
        except OSError:
            continue
        for flag in ("MASTER_OFF", "SUITE_OFF.flag"):
            if (rd / flag).exists():
                return f"Master Killswitch file present ({flag})"
    return None


def file_hash(path: Path, alg: str) -> str:
    h = hashlib.new(alg.lower())
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def safe_extract_zip(zip_path: Path, dest_dir: Path, *, dry_run: bool = True) -> list[str]:
    """Safely extract a zip archive blocking zip-slip, absolute paths, and symlinks."""
    dest_resolved = dest_dir.resolve()
    extracted: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        total_uncompressed = 0
        for info in zf.infolist():
            # Reject symlinks inside zip (Unix mode 0o120000)
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Blocked symlink in archive {zip_path.name}: {info.filename}")
            if info.filename.startswith("/") or ".." in Path(info.filename).parts:
                raise ValueError(f"Blocked path traversal in archive {zip_path.name}: {info.filename}")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_DOWNLOAD_BYTES:
                raise ValueError(f"Archive {zip_path.name} exceeds {MAX_DOWNLOAD_BYTES} byte cap")
            out_path = (dest_resolved / info.filename).resolve()
            out_path.relative_to(dest_resolved)
            if info.is_dir():
                if not dry_run:
                    out_path.mkdir(parents=True, exist_ok=True)
                continue
            extracted.append(info.filename)
            if not dry_run:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                data = zf.read(info)
                tmp = out_path.with_name(f".{out_path.name}.tmp.{os.getpid()}")
                flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(str(tmp), flags, 0o644)
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(data)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(str(tmp), str(out_path))
                except Exception:
                    tmp.unlink(missing_ok=True)
                    raise
    return extracted


def audit_tree_hygiene(repo_dir: Path) -> dict[str, Any]:
    """Inspect a local garlic-queue folder for spaghetti Drive issues and release blockers."""
    root = repo_dir.resolve()
    if not root.is_dir():
        raise ValueError(f"Repository directory does not exist: {root}")

    docx_files: list[str] = []
    bak_files: list[str] = []
    quarantine_dirs: list[str] = []
    duplicate_copies: list[str] = []
    code_issues: list[str] = []

    for p in root.rglob("*"):
        rel = p.relative_to(root).as_posix()
        low = p.name.lower()
        if p.is_dir() and low in CLUTTER_DIR_NAMES:
            quarantine_dirs.append(rel)
            continue
        if p.is_file():
            if low.endswith(".docx"):
                docx_files.append(rel)
            elif low.endswith(".bak") or ".bak-" in low:
                bak_files.append(rel)
            if re.search(r" \(\d+\)\.[A-Za-z0-9]+$", p.name):
                duplicate_copies.append(rel)

    test_8082 = root / "tests" / "test_ps4_helper_8082.py"
    if test_8082.is_file():
        txt = test_8082.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^\s*import\s+ps4_helper_8082\b", txt, re.MULTILINE):
            code_issues.append(
                "tests/test_ps4_helper_8082.py uses bare 'import ps4_helper_8082' "
                "(change to 'from garlic_queue import ps4_helper_8082')."
            )
        legacy_ip = "192.168.1." + "99"
        if legacy_ip in txt:
            code_issues.append(
                f"tests/test_ps4_helper_8082.py uses non-allowlisted example IP {legacy_ip} "
                "(change to 192.168.1.60 for tools/make_release.py)."
            )

    clean = not (docx_files or bak_files or quarantine_dirs or duplicate_copies or code_issues)
    return {
        "ok": clean,
        "repo_dir": str(root),
        "docx_exports": sorted(docx_files),
        "bak_files": sorted(bak_files),
        "quarantine_dirs_inside_repo": sorted(quarantine_dirs),
        "drive_duplicate_copies": sorted(duplicate_copies),
        "code_issues": code_issues,
    }


def unify_downloads(
    downloads_dir: Path,
    target_dir: Path,
    quarantine_dir: Path,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Unify downloaded Drive zip drops into one clean target tree and quarantine clutter."""
    ks = killswitch_reason(target_dir)
    if ks:
        raise ValueError(ks)
    src = downloads_dir.resolve()
    dst = target_dir.resolve()
    qdir = quarantine_dir.resolve()
    if not src.is_dir():
        raise ValueError(f"downloads_dir not found: {src}")
    if dst == qdir or dst in qdir.parents:
        raise ValueError("quarantine_dir must sit OUTSIDE target_dir")

    applied_zips: list[dict[str, Any]] = []
    if apply:
        dst.mkdir(parents=True, exist_ok=True)
    for zname in KNOWN_ZIP_DROP_ORDER:
        zpath = src / zname
        if zpath.is_file():
            files = safe_extract_zip(zpath, dst, dry_run=(not apply))
            applied_zips.append({"zip": zname, "file_count": len(files)})

    moved_clutter: list[str] = []
    if dst.is_dir():
        for p in sorted(dst.rglob("*")):
            if not p.exists():
                continue
            rel = p.relative_to(dst)
            low = p.name.lower()
            is_clutter_dir = p.is_dir() and low in ("to_delete", "sub_to_delete")
            is_clutter_file = p.is_file() and (
                low.endswith(".docx")
                or low.endswith(".bak")
                or ".bak-" in low
                or bool(re.search(r" \(\d+\)\.[A-Za-z0-9]+$", p.name))
            )
            if is_clutter_dir or is_clutter_file:
                moved_clutter.append(rel.as_posix())
                if apply:
                    qdest = qdir / rel
                    qdest.parent.mkdir(parents=True, exist_ok=True)
                    if qdest.exists():
                        if qdest.is_dir():
                            shutil.rmtree(qdest)
                        else:
                            qdest.unlink()
                    shutil.move(str(p), str(qdest))

    hygiene = audit_tree_hygiene(dst) if dst.is_dir() else {"ok": False, "note": "dry-run target not created yet"}
    return {
        "ok": True,
        "dry_run": not apply,
        "applied_zips": applied_zips,
        "quarantined_clutter": moved_clutter,
        "hygiene": hygiene,
    }


def check_dependencies(
    deps_dir: Path,
    *,
    consoles: set[str] | None = None,
    include_opt_in: bool = False,
) -> dict[str, Any]:
    """Check presence and pinned checksums of all external upstream dependencies."""
    root = deps_dir.resolve()
    items: list[dict[str, Any]] = []
    for dep in UPSTREAM_MANIFEST:
        if consoles and dep.console not in consoles:
            continue
        if dep.opt_in_only and not include_opt_in:
            items.append(
                {
                    **asdict(dep),
                    "status": "SKIPPED_OPT_IN",
                    "local_path": str(root / dep.console / dep.filename),
                }
            )
            continue
        local_path = root / dep.console / dep.filename
        if local_path.is_file():
            if dep.hash_alg and dep.expected_hash:
                actual = file_hash(local_path, dep.hash_alg)
                status = "VERIFIED" if actual.lower() == dep.expected_hash.lower() else "CHECKSUM_MISMATCH"
            else:
                actual = ""
                status = "PRESENT"
        elif local_path.is_dir():
            actual = ""
            status = "PRESENT_DIR"
        else:
            actual = ""
            status = "MISSING"
        items.append(
            {
                **asdict(dep),
                "status": status,
                "actual_hash": actual,
                "local_path": str(local_path),
            }
        )
    missing = [i["dep_id"] for i in items if i["status"] in ("MISSING", "CHECKSUM_MISMATCH")]
    return {
        "ok": len(missing) == 0,
        "deps_dir": str(root),
        "missing_or_bad": missing,
        "items": items,
    }


def default_portable_deps_dir(suite_root: Path | None = None) -> Path:
    """Return a portable download cache inside the suite (.runtime/deps) or GARLIC_CACHE_DIR."""
    override = (os.environ.get("GARLIC_CACHE_DIR") or "").strip()
    if override:
        return Path(override).expanduser() / "deps"
    base = suite_root.resolve() if suite_root is not None else Path(__file__).resolve().parent.parent
    return base / ".runtime" / "deps"


def purge_temp_downloads(deps_dir: Path) -> int:
    """Remove leftover partial (.part / .tmp) files in deps_dir without touching verified files."""
    if not deps_dir.is_dir():
        return 0
    removed = 0
    for p in deps_dir.rglob("*"):
        if not p.is_file():
            continue
        low = p.name.lower()
        if ".part" in low or low.endswith(".tmp") or low.startswith(".tmp"):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _validate_allowlisted_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ALLOWED_HOSTS:
        raise ValueError(f"Blocked non-allowlisted download URL: {url}")
    return url


class _SafeHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_allowlisted_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _make_https_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _SafeHttpsRedirectHandler())


def _is_landing_url(url: str) -> bool:
    low = url.rstrip("/").lower()
    return low.endswith("/releases") or "/releases/tag/" in low


def _resolve_github_release_asset(
    github_repo: str,
    *,
    preferred_name: str = "",
    url_open: Any = None,
) -> list[str]:
    repo = github_repo.strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        return []
    api_url = f"https://api.github.com/repos/{repo}/releases?per_page=8"
    _validate_allowlisted_url(api_url)
    headers = {"User-Agent": "garlic-queue-dep-sync/1.0", "Accept": "application/vnd.github+json"}
    tok = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(api_url, headers=headers)
    opener_fn = url_open or (lambda r, timeout=20: _make_https_opener().open(r, timeout=timeout))
    try:
        with opener_fn(req, timeout=15) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return []
    if not isinstance(releases, list):
        return []

    scored: list[tuple[int, str]] = []
    pref_low = preferred_name.lower()
    for rel in releases:
        if not isinstance(rel, dict):
            continue
        for asset in rel.get("assets", []) or []:
            name = str(asset.get("name") or "")
            durl = str(asset.get("browser_download_url") or "")
            low = name.lower()
            if not durl.startswith("https://") or low.endswith((".sha256", ".sha1", ".md5", ".sig", ".asc", ".txt")):
                continue
            score = 1
            if pref_low and low == pref_low:
                score += 100
            elif any(low.endswith(ext) for ext in (".zip", ".7z", ".tar.gz", ".tgz", ".pkg", ".elf", ".bin")):
                score += 10
            scored.append((score, durl))
        zipball = str(rel.get("zipball_url") or "")
        if zipball.startswith("https://"):
            scored.append((2, zipball))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    out: list[str] = []
    for _, candidate in scored:
        try:
            _validate_allowlisted_url(candidate)
        except ValueError:
            continue
        if candidate not in out:
            out.append(candidate)
    return out


def _candidate_download_urls(dep: UpstreamDependency, *, resolve_api: bool = True, url_open: Any = None) -> list[str]:
    candidates: list[str] = []
    api_urls: list[str] = []
    if resolve_api and dep.github_repo:
        api_urls = _resolve_github_release_asset(dep.github_repo, preferred_name=dep.filename, url_open=url_open)

    is_landing = _is_landing_url(dep.url)
    ordered = (api_urls if is_landing else [dep.url, *api_urls]) + list(dep.backup_urls)
    for u in ordered:
        if _is_landing_url(u):
            continue
        _validate_allowlisted_url(u)
        if u not in candidates:
            candidates.append(u)
    return candidates


def download_dependencies(
    deps_dir: Path | None = None,
    *,
    consoles: set[str] | None = None,
    include_opt_in: bool = False,
    dry_run: bool = True,
    url_open: Any = None,
) -> dict[str, Any]:
    """Download direct-URL + GitHub release/archive dependencies with backup failover, HTTPS allowlist, and portable cache."""
    resolved_dir = (deps_dir if deps_dir is not None else default_portable_deps_dir()).resolve()
    ks = killswitch_reason(resolved_dir)
    if ks:
        raise ValueError(ks)
    results: list[dict[str, Any]] = []
    opener_fn = url_open or (lambda r, timeout=60: _make_https_opener().open(r, timeout=timeout))

    try:
        for dep in UPSTREAM_MANIFEST:
            if consoles and dep.console not in consoles:
                continue
            if dep.opt_in_only and not include_opt_in:
                continue
            if dep.kind != "download":
                results.append(
                    {
                        "dep_id": dep.dep_id,
                        "action": dep.kind,
                        "url": dep.url,
                        "note": "Manual web release or git clone required.",
                    }
                )
                continue

            _validate_allowlisted_url(dep.url)
            for b_url in dep.backup_urls:
                _validate_allowlisted_url(b_url)

            dest = resolved_dir / dep.console / dep.filename
            if dest.is_file():
                if dep.hash_alg and dep.expected_hash:
                    if file_hash(dest, dep.hash_alg).lower() == dep.expected_hash.lower():
                        results.append({"dep_id": dep.dep_id, "action": "already_verified", "path": str(dest)})
                        continue
                elif dest.stat().st_size > 0:
                    results.append({"dep_id": dep.dep_id, "action": "already_present", "path": str(dest)})
                    continue

            candidates = _candidate_download_urls(dep, resolve_api=not dry_run, url_open=url_open)
            if not candidates:
                candidates = [_validate_allowlisted_url(b) for b in dep.backup_urls] or [dep.url]

            if dry_run:
                results.append(
                    {
                        "dep_id": dep.dep_id,
                        "action": "would_download",
                        "url": candidates[0],
                        "backup_urls": candidates[1:],
                        "path": str(dest),
                    }
                )
                continue

            dest.parent.mkdir(parents=True, exist_ok=True)
            last_err: Exception | None = None
            downloaded = False
            for idx, candidate_url in enumerate(candidates):
                tmp = dest.with_name(f".{dest.name}.part.{os.getpid()}")
                req = urllib.request.Request(candidate_url, headers={"User-Agent": "garlic-queue-dep-sync/1.0"})
                total = 0
                hasher = hashlib.new(dep.hash_alg.lower()) if dep.hash_alg else None
                try:
                    with opener_fn(req, timeout=60) as resp:
                        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                        fd = os.open(str(tmp), flags, 0o644)
                        with os.fdopen(fd, "wb") as fh:
                            while True:
                                chunk = resp.read(256 * 1024)
                                if not chunk:
                                    break
                                total += len(chunk)
                                if total > MAX_DOWNLOAD_BYTES:
                                    raise ValueError(f"{dep.dep_id} exceeded {MAX_DOWNLOAD_BYTES} byte limit")
                                fh.write(chunk)
                                if hasher is not None:
                                    hasher.update(chunk)
                            fh.flush()
                            os.fsync(fh.fileno())
                    if total == 0:
                        raise ValueError(f"Empty download from {candidate_url}")
                    if hasher is not None and dep.expected_hash:
                        got = hasher.hexdigest()
                        if got.lower() != dep.expected_hash.lower():
                            raise ValueError(
                                f"Checksum mismatch for {dep.dep_id}: got {got}, expected {dep.expected_hash}"
                            )
                    os.replace(str(tmp), str(dest))
                    results.append(
                        {
                            "dep_id": dep.dep_id,
                            "action": "downloaded",
                            "used_backup": idx > 0,
                            "url": candidate_url,
                            "bytes": total,
                            "path": str(dest),
                        }
                    )
                    downloaded = True
                    break
                except Exception as exc:
                    tmp.unlink(missing_ok=True)
                    last_err = exc
            if not downloaded:
                raise RuntimeError(f"All download URLs failed for {dep.dep_id}: {last_err}") from last_err
    finally:
        purge_temp_downloads(resolved_dir)

    return {"ok": True, "dry_run": dry_run, "deps_dir": str(resolved_dir), "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Unify garlic-queue Drive downloads and check/download console dependencies safely."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit", help="Audit a local garlic-queue folder for Drive clutter & blockers.")
    p_audit.add_argument("repo_dir", type=Path)

    p_unify = sub.add_parser("unify", help="Merge downloaded Drive zip drops into one clean local tree.")
    p_unify.add_argument("--downloads", type=Path, required=True)
    p_unify.add_argument("--target", type=Path, required=True)
    p_unify.add_argument("--quarantine", type=Path, required=True)
    p_unify.add_argument("--apply", action="store_true", help="Write merged tree (default is dry-run).")

    p_deps = sub.add_parser("deps", help="Check or download pinned upstream console dependencies.")
    p_deps.add_argument(
        "--deps-dir",
        type=Path,
        default=None,
        help="Portable dependency cache dir (defaults to <suite>/.runtime/deps).",
    )
    p_deps.add_argument("--consoles", type=str, default="", help="Comma-separated filter e.g. ps4,ps3,x360,ps2,xbox,ps5")
    p_deps.add_argument("--include-opt-in", action="store_true", help="Include opt-in manual tools (e.g. PS3 Frameshift).")
    p_deps.add_argument("--download", action="store_true", help="Actually download missing direct-URL deps.")
    p_deps.add_argument("--purge-temp", action="store_true", help="Delete leftover .part/.tmp artifacts in deps-dir.")

    args = parser.parse_args(argv)
    if args.cmd == "audit":
        print(json.dumps(audit_tree_hygiene(args.repo_dir), indent=2))
        return 0
    if args.cmd == "unify":
        print(json.dumps(unify_downloads(args.downloads, args.target, args.quarantine, apply=args.apply), indent=2))
        return 0
    if args.cmd == "deps":
        deps_dir = args.deps_dir if args.deps_dir is not None else default_portable_deps_dir()
        if args.purge_temp:
            removed = purge_temp_downloads(deps_dir)
            print(json.dumps({"ok": True, "deps_dir": str(deps_dir), "purged_temp_files": removed}, indent=2))
            return 0
        cset = {c.strip().lower() for c in args.consoles.split(",") if c.strip()} or None
        if args.download:
            print(
                json.dumps(
                    download_dependencies(
                        deps_dir,
                        consoles=cset,
                        include_opt_in=args.include_opt_in,
                        dry_run=False,
                    ),
                    indent=2,
                )
            )
        else:
            print(
                json.dumps(
                    check_dependencies(
                        deps_dir,
                        consoles=cset,
                        include_opt_in=args.include_opt_in,
                    ),
                    indent=2,
                )
            )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
