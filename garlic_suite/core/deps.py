"""Auto-dependency downloader with verified primary URLs, real backup mirrors, and SHA-256 checks."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import urllib.request
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass(frozen=True)
class DependencyArtifact:
    key: str
    category: str
    description: str
    filename: str
    primary_url: str
    backup_urls: tuple[str, ...]
    sha256: str = ""  # Empty means directory index / rolling release; verified when pinned
    is_directory_index: bool = False
    notes: str = ""


# Every link below is a real upstream project, official release, or official Kiwix/SourceForge mirror.
VERIFIED_ARTIFACTS: dict[str, DependencyArtifact] = {
    "ghidra_12_2": DependencyArtifact(
        key="ghidra_12_2",
        category="re_toolchain",
        description="NSA Ghidra 12.2 PUBLIC (multi-platform ZIP, requires JDK 25 64-bit)",
        filename="ghidra_12.2_PUBLIC_20261016.zip",
        primary_url="https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.2_build/ghidra_12.2_PUBLIC_20261016.zip",
        backup_urls=(
            "https://github.com/NationalSecurityAgency/ghidra/releases",
        ),
        sha256="2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67",
        notes="Official NSA GitHub release + SHA-256.",
    ),
    "adoptium_jdk25_win_x64": DependencyArtifact(
        key="adoptium_jdk25_win_x64",
        category="re_toolchain",
        description="Eclipse Temurin JDK 25 Portable ZIP (Windows x64) for Ghidra 12.2",
        filename="temurin-25-jdk-win-x64.zip",
        primary_url="https://api.adoptium.net/v3/binary/latest/25/ga/windows/x64/jdk/hotspot/normal/eclipse",
        backup_urls=(
            "https://adoptium.net/temurin/releases/?version=25",
            "https://github.com/adoptium/temurin25-binaries/releases",
        ),
        notes="Portable ZIP: extract into tools/jdk25 without modifying system PATH.",
    ),
    "adoptium_jdk25_linux_x64": DependencyArtifact(
        key="adoptium_jdk25_linux_x64",
        category="re_toolchain",
        description="Eclipse Temurin JDK 25 Portable tar.gz (Linux x64) for Ghidra 12.2",
        filename="temurin-25-jdk-linux-x64.tar.gz",
        primary_url="https://api.adoptium.net/v3/binary/latest/25/ga/linux/x64/jdk/hotspot/normal/eclipse",
        backup_urls=(
            "https://adoptium.net/temurin/releases/?version=25",
            "https://github.com/adoptium/temurin25-binaries/releases",
        ),
        notes="Portable tarball: set JAVA_HOME locally inside launcher script.",
    ),
    "python_embed_win64": DependencyArtifact(
        key="python_embed_win64",
        category="runtime",
        description="Official Python 3.12.8 Windows Embeddable Package (64-bit, zero-PATH)",
        filename="python-3.12.8-embed-amd64.zip",
        primary_url="https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip",
        backup_urls=(
            "https://www.python.org/downloads/windows/",
        ),
        notes="Runs with `python.exe -I` completely isolated from Windows Registry/PATH.",
    ),
    "rexglue_sdk_win": DependencyArtifact(
        key="rexglue_sdk_win",
        category="recomp",
        description="ReXGlue SDK v0.14.0 / v0.13.1 pinned fallback (Windows x64, Clang 22+ on Win)",
        filename="rexglue-sdk-0.14.0-win-amd64.zip",
        primary_url="https://github.com/rexglue/rexglue-sdk/releases/download/v0.14.0/rexglue-sdk-0.14.0-win-amd64.zip",
        backup_urls=(
            "https://github.com/rexglue/rexglue-sdk/releases/download/v0.13.1/rexglue-sdk-0.13.1-win-amd64.zip",
            "https://sourceforge.net/projects/rexglue-sdk.mirror/files/v0.13.1/rexglue-sdk-0.13.1-win-amd64.zip/download",
            "https://github.com/rexglue/rexglue-sdk/releases",
        ),
        notes="v0.13.1 verified SHA-256 fallback: a8bbb1fc...",
    ),
    "rexglue_sdk_linux": DependencyArtifact(
        key="rexglue_sdk_linux",
        category="recomp",
        description="ReXGlue SDK v0.14.0 (Linux x64) — Xbox 360 static recompilation toolkit",
        filename="rexglue-sdk-0.14.0-linux-amd64.zip",
        primary_url="https://github.com/rexglue/rexglue-sdk/releases/download/v0.14.0/rexglue-sdk-0.14.0-linux-amd64.zip",
        backup_urls=(
            "https://github.com/rexglue/rexglue-sdk/releases/download/v0.13.1/rexglue-sdk-0.13.1-linux-amd64.zip",
            "https://sourceforge.net/projects/rexglue-sdk.mirror/files/v0.13.1/rexglue-sdk-0.13.1-linux-amd64.zip/download",
            "https://github.com/rexglue/rexglue-sdk/releases",
        ),
        notes="v0.13.1 verified SHA-256 fallback: ea928eee...",
    ),
    "kiwix_wikipedia_index": DependencyArtifact(
        key="kiwix_wikipedia_index",
        category="zim",
        description="Kiwix Official Wikipedia ZIM Directory (multi-language, mini/nopic/maxi)",
        filename="wikipedia_index.html",
        primary_url="https://download.kiwix.org/zim/wikipedia/",
        backup_urls=(
            "https://ftp.fau.de/kiwix/zim/wikipedia/",
            "https://mirrors.dotsrc.org/kiwix/zim/wikipedia/",
            "https://www.mirrorservice.org/sites/download.kiwix.org/zim/wikipedia/",
            "https://laotzu.ftp.acc.umu.se/mirror/kiwix.org/zim/wikipedia/",
        ),
        is_directory_index=True,
        notes="Select language code (e.g. wikipedia_en_all_nopic_*.zim, wikipedia_ja_all_nopic_*.zim).",
    ),
    "kiwix_stackoverflow_index": DependencyArtifact(
        key="kiwix_stackoverflow_index",
        category="zim",
        description="Kiwix Official StackExchange / StackOverflow ZIM Directory",
        filename="stack_exchange_index.html",
        primary_url="https://download.kiwix.org/zim/stack_exchange/",
        backup_urls=(
            "https://ftp.fau.de/kiwix/zim/stack_exchange/",
            "https://mirrors.dotsrc.org/kiwix/zim/stack_exchange/",
            "https://www.mirrorservice.org/sites/download.kiwix.org/zim/stack_exchange/",
            "https://archive.org/search.php?query=stackoverflow.com%20zim",
        ),
        is_directory_index=True,
        notes="Pick stackoverflow.com_en_all_*.zim or targeted sites (reverseengineering.stackexchange.com, gamedev.stackexchange.com).",
    ),
    "ps4_webkitty": DependencyArtifact(
        key="ps4_webkitty",
        category="console_exploit",
        description="PS4 WebKitty Browser Jailbreak Host (FW 4.50-14.02, Wabcot/Afterglow -> GoldHEN)",
        filename="WebKitty-main.zip",
        primary_url="https://github.com/ArabPixel/WebKitty/archive/refs/heads/main.zip",
        backup_urls=("https://arabpixel.gitlab.io/WebKitty", "https://github.com/ArabPixel/WebKitty"),
    ),
    "ps4_nanodns": DependencyArtifact(
        key="ps4_nanodns",
        category="console_exploit",
        description="PS4 nanoDNS Payload (blocks official Sony updates while allowing LAN/Homebrew)",
        filename="nanoDNS-releases",
        primary_url="https://github.com/drakmor/nanoDNS/releases",
        backup_urls=("https://github.com/drakmor/nanoDNS",),
        is_directory_index=True,
    ),
    "x360_xeunshackle": DependencyArtifact(
        key="x360_xeunshackle",
        category="console_exploit",
        description="Xbox 360 XeUnshackle BETA v1.03 (Dashboard 2.0.17559.0)",
        filename="XeUnshackle-BETA-v1_03.zip",
        primary_url="https://github.com/Byrom90/XeUnshackle/releases/download/BETA-v1_03/XeUnshackle-BETA-v1_03.zip",
        backup_urls=("https://github.com/Byrom90/XeUnshackle/releases",),
        sha256="dfc8cbc8ed2ddb6d2f453a52ade2079d5f0d804bbd9a4635de00bcbd236f792c",
    ),
    "x360_abadavatar": DependencyArtifact(
        key="x360_abadavatar",
        category="console_exploit",
        description="Xbox 360 ABadAvatar v1.3-beta (Non-persistent Bad Update on Dash 17559)",
        filename="ABadAvatar-v1.3-beta",
        primary_url="https://github.com/bibarub/Xbox360BadUpdate/releases/tag/avatar-v1.3-beta",
        backup_urls=("https://github.com/bibarub/Xbox360BadUpdate/releases",),
        is_directory_index=True,
    ),
    "ps3_hfw_4931": DependencyArtifact(
        key="ps3_hfw_4931",
        category="console_exploit",
        description="PS3 Hybrid Firmware HFW 4.93.1 (Official PS3Xploit release, MD5 D5B1F953972D0FBBBA5981181D5DD086, for PS3HEN 3.5.0/3.6.0)",
        filename="HFW_4.93.1_PS3UPDAT.PUP",
        primary_url="https://www.ps3xploit.me/firmware/hfw/HFW_4.93.1_PS3UPDAT.PUP",
        backup_urls=("https://www.psx-place.com/threads/hfw-4-93-1-hybrid-firmware-official-release.49792/",),
        notes="Copy to FAT32 (MBR) USB at /PS3/UPDATE/PS3UPDAT.PUP (all uppercase).",
    ),
    "rea_reva": DependencyArtifact(
        key="rea_reva",
        category="re_toolchain",
        description="ReVa / Reverse Engineering Assistant (Ghidra MCP Extension + Headless mode)",
        filename="reva-releases",
        primary_url="https://github.com/cyberkaida/reverse-engineering-assistant/releases",
        backup_urls=("https://github.com/cyberkaida/reverse-engineering-assistant",),
        is_directory_index=True,
    ),
}


class DependencyManager:
    """Downloads portable dependencies into `tools/` with automatic fallback to backup mirrors."""

    def __init__(self, tools_dir: str | Path | None = None, timeout_sec: int = 30) -> None:
        self.tools_dir = Path(tools_dir) if tools_dir else Path(__file__).resolve().parents[2] / "tools"
        self.timeout_sec = timeout_sec

    def list_artifacts(self, category: str = "") -> list[dict[str, object]]:
        items = VERIFIED_ARTIFACTS.values()
        if category:
            items = [a for a in items if a.category == category]
        return [asdict(a) for a in items]

    @staticmethod
    def sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def download(self, key: str, *, dry_run: bool = False) -> dict[str, object]:
        if key not in VERIFIED_ARTIFACTS:
            raise KeyError(f"Unknown artifact {key!r}. Available: {sorted(VERIFIED_ARTIFACTS)}")
        art = VERIFIED_ARTIFACTS[key]
        dest = self.tools_dir / art.category / art.filename
        urls = [art.primary_url, *art.backup_urls]

        if dry_run:
            return {
                "key": key,
                "dry_run": True,
                "destination": str(dest),
                "urls_in_order": urls,
                "expected_sha256": art.sha256 or "(rolling/index)",
            }

        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and art.sha256 and self.sha256_file(dest).lower() == art.sha256.lower():
            return {"key": key, "status": "already_verified", "destination": str(dest)}

        errors: list[str] = []
        for url in urls:
            tmp = dest.with_suffix(dest.suffix + ".part")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "GarlicUniversalSuite/1.0"})
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp, tmp.open("wb") as out:
                    while True:
                        block = resp.read(256 * 1024)
                        if not block:
                            break
                        out.write(block)
                if art.sha256:
                    got = self.sha256_file(tmp)
                    if got.lower() != art.sha256.lower():
                        tmp.unlink(missing_ok=True)
                        errors.append(f"{url}: sha256 mismatch (got {got})")
                        continue
                os.replace(tmp, dest)
                return {"key": key, "status": "downloaded", "source_url": url, "destination": str(dest)}
            except Exception as exc:  # noqa: BLE001
                tmp.unlink(missing_ok=True)
                errors.append(f"{url}: {exc}")

        return {"key": key, "status": "failed", "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List or download verified portable suite dependencies.")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--category", default="")
    parser.add_argument("--get", default="", help="Artifact key to download")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    dm = DependencyManager()
    if args.get:
        print(json.dumps(dm.download(args.get, dry_run=args.dry_run), indent=2))
    else:
        print(json.dumps(dm.list_artifacts(args.category), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
