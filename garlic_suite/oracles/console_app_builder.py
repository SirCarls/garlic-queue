"""Complete OOP Console & PC App Builder + Step-by-Step App Setup & FTP Instructions."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.oracles.ftp_client_manager import CONSOLE_FTP_GUIDES
from garlic_suite.oracles.remote_deploy import Xbox360BadUpdateVerifier


@dataclass(frozen=True)
class AppBuildRecipe:
    target_id: str
    display_name: str
    toolchain_name: str
    toolchain_binaries: tuple[str, ...]
    source_files: tuple[str, ...]
    output_artifact: str
    build_command: str
    binary_validation_rule: str
    app_runtime_port: int
    controls_summary: str
    ftp_console_id: str
    app_setup_steps: tuple[str, ...]


APP_BUILD_RECIPES: dict[str, AppBuildRecipe] = {
    "pc_oracle_c11": AppBuildRecipe("pc_oracle_c11", "Portable PC Network Oracle (<4 MB RAM, C11 HTTP)", "GCC / Clang / MinGW-w64", ("gcc", "clang", "x86_64-w64-mingw32-gcc"), ("garlic_suite/oracles/console_apps/pc_oracle_http.c",), "pc_oracle_http", "gcc -std=gnu11 -O2 garlic_suite/oracles/console_apps/pc_oracle_http.c -o pc_oracle_http -lm", "Must print PC_ORACLE_HTTP_C11_SELFTEST_OK", 8083, "Loopback 127.0.0.1:8083", "", ("1. Click 'Build Host PC C11 Oracle' in Console Builder Studio.", "2. Run ./pc_oracle_http --host 127.0.0.1 --port 8083.")),
    "x360": AppBuildRecipe("x360", "Xbox 360 (ABadAvatar v1.3-beta + XeUnshackle v1.03 + XeLL)", "libxenon + BadAvatar Simple-Path Builder", ("xenon-gcc", "powerpc64-linux-gnu-gcc"), ("garlic_suite/oracles/badavatar_usb_builder.py",), "Content/ + BadUpdatePayload/default.xex + xenon.elf", "python3 badavatar_usb_builder.py --dest <ANY_USB_OR_FOLDER> --auto-download --create-dir --execute", "XEX2 magic on BadUpdatePayload/default.xex; ELFCLASS32 BE PPC (e_machine=20) on xenon.elf", 8080, "Xbox 360 Pad / USB KB", "x360", ("1. Confirm Dash 2.0.17559.0 + animated avatar; unplug Ethernet, disable Auto-Off & Auto Sign-In.", "2. Point Destination Path to ANY FAT32 USB stick or local folder and click 'Build ABadAvatar + XeUnshackle to Path'.", "3. Stay on Sign-In screen (do NOT sign into exploit profile) until XeUnshackle loads; plug Ethernet in only afterward.")),
    "ps3": AppBuildRecipe("ps3", "PlayStation 3 (PS3HEN / CFW + webMAN MOD)", "PSL1GHT (ppu-gcc)", ("ppu-gcc", "powerpc64-ps3-elf-gcc"), ("console-oracle/ps3_oracle_core.py",), "ps3-math-node.pkg", "./console-oracle/launch_gui.sh", "Must start with \\x7fPKG magic", 8080, "DS3/DS4/DualSense/USB KB", "ps3", ("1. Run Enable HEN on XMB after cold boot.", "2. Place .pkg on FAT32 USB root OR send via FTP :21 to /dev_hdd0/packages/.", "3. Install via Package Manager -> PS3 System Storage.")),
    "ps4": AppBuildRecipe("ps4", "PlayStation 4 (GoldHEN + Garlic LLM v1.22)", "OpenOrbis (orbis-clang)", ("orbis-clang", "clang"), ("garlic_suite/knowledge/ps4_wiki_relay.py",), "Garlic-LLM-9B/27B-1.22.pkg", "Download from garlicllm.dev or Hugging Face garlic-llm/garlic-llm-ps4", "Must start with \\x7fCNT magic", 8080, "DualShock 4 (L3 toggles :8080 API)", "ps4", ("1. Install Garlic LLM 1.22 .pkg via GoldHEN Package Installer (exFAT USB or FTP :2121 /data/pkg/).", "2. Press L3 on the chat screen to enable http://<ps4-ip>:8080/v1.", "3. On your PC, route Wikipedia questions through Ps4GarlicWikiRelay (PROMPT -> AI_ASKS_CLARIFICATION -> script_lookup -> WIKIPEDIA_CLARIFICATION).")),
"ps4_custom_garlic_pkg": AppBuildRecipe(
    "ps4_custom_garlic_pkg",
    "PlayStation 4 Custom Multi-Model Garlic LLM + :8082 Helper (GRLCCST01)",
    "OpenOrbis + Zig clang + .NET (garlic-llm / Lumen multi-model fork)",
    ("orbis-clang", "zig", "dotnet"),
    ("garlic_suite/oracles/ps4_custom_multimodel_pkg.py", "garlic_suite/knowledge/ps4_wiki_relay.py"),
    "Garlic-Custom-MultiModel-GRLCCST01.pkg",
    "python3 build_chat.py --title-id GRLCCST01 --data-dir /data/garlic_custom --upload",
    "Must start with \x7fCNT magic; binary \x00PSF param.sfo TITLE_ID must NOT be PSAI00001/PSAI00002/PSAI00003",
    8080,
    "DualShock 4 (L3 toggles :8080 API; Touchpad switches models; :8082 helper yields when LLM busy)",
    "ps4",
    (
        "1. Select 1-3 core Qwen3.5 (0.8B/2B/4B/9B) and/or Bonsai 2.5 27B models via ps4_custom_multimodel_pkg.py.",
        "2. Patch build_chat.py with Title ID GRLCCST01 and isolated /data/garlic_custom/ paths (never overwrites PSAI00001).",
        "3. Push over 1-stream GoldHEN FTP (:2121 /data/pkg/) with >= 2x PKG size free on PS4 HDD; delete .pkg after install.",
        "4. Push extra models later to /data/garlic_custom/models/<slug>/ via 1-stream FTP without rebuilding the .pkg.",
    ),
),
"ps4_standalone_oracle": AppBuildRecipe(
    "ps4_standalone_oracle",
    "PlayStation 4 Standalone Jaguar x86-64 Hardware Oracle (GRLO00001, :8082)",
    "OpenOrbis (orbis-clang / zig)",
    ("orbis-clang", "clang", "zig"),
    ("garlic_suite/oracles/console_apps/multi_console_oracles.c", "garlic_suite/oracles/console_apps/expand_endpoints.c"),
    "Garlic-PS4-Oracle-GRLO00001.pkg",
    "make -f Makefile.ps4 TITLE_ID=GRLO00001 PORT=8082",
    "Must start with \x7fCNT magic; binary \x00PSF param.sfo TITLE_ID=GRLO00001 (never replaces PSAI00001)",
    8082,
    "DualShock 4 / USB KB; serves /health, /ops-list, /exec, /exec-mem (256B), /batch on :8082",
    "ps4",
    (
        "1. Push Garlic-PS4-Oracle-GRLO00001.pkg (~5-15 MB) to /data/pkg/ over GoldHEN FTP :2121 and install.",
        "2. Launch GRLO00001 when running dedicated Jaguar x86-64/SSE/AVX sweeps (single foreground app on PS4).",
        "3. Never substitute PS4 x86-64 for --on x360 (32-bit PPC CR0/carry/VMX128) or --on ps3 (64-bit PPU/SPU).",
    ),
),
    "ps5": AppBuildRecipe("ps5", "PlayStation 5 (etaHEN FTP :2121 + ELF :9021)", "PS5 Payload SDK", ("prospero-clang", "clang"), ("garlic_suite/oracles/console_apps/multi_console_oracles.c",), "garlic_ps5_oracle.elf", "make -f Makefile.ps5", "ELF64 x86-64", 8084, "DualSense / USB KB", "ps5", ("1. Enable etaHEN FTP (:2121).", "2. Push .elf to /data/homebrew/ or .pkg to /data/pkg/.")),
    "ps2": AppBuildRecipe("ps2", "PlayStation 2 (FreeMCBoot USB / PS2Net FTP)", "ps2sdk", ("mips64r5900el-ps2-elf-gcc", "ee-gcc"), ("garlic_suite/oracles/console_apps/multi_console_oracles.c",), "QUEUE_CHECK.ELF", "make -f Makefile.ps2", "ELF32-LE MIPS R5900", 8085, "DualShock 2 / USB KB", "ps2", ("1. Set Optional Subfolder = GARLIC_PS2 and click 'Place Any Files onto USB / Path...' for FAT32 MBR USB.", "2. Or push over wLaunchELF PS2Net FTP (:21) on Slim / Phat Sony Network Adapter.")),
    "xbox": AppBuildRecipe("xbox", "Original Xbox (Rocky5 / UnleashX / XBMC)", "nxdk (clang + cxbe)", ("clang", "cxbe"), ("console-oracle/xbox_main.c",), "default.xbe", "make -C console-oracle/xbox", "XBEH magic", 8092, "Duke/S/KB: Back+Start+LT+RT exit", "xbox", ("1. Push default.xbe into /E/Apps/GarlicOracle/default.xbe via FTP :21 (NEVER touch /C/).",)),
    "wiiu": AppBuildRecipe("wiiu", "Wii U (Aroma + FTPiiU Everywhere)", "devkitPPC + wut", ("powerpc-eabi-gcc", "wuhbtool"), ("garlic_suite/oracles/console_apps/multi_console_oracles.c",), "garlic_wiiu_oracle.wuhb", "make -f Makefile.wiiu", "Valid Aroma .wuhb", 8086, "Wii U GamePad / Pro", "wiiu", ("1. Place .wuhb into sd:/wiiu/apps/ OR push via FTPiiU :21 (system-file access OFF).",)),
    "switch": AppBuildRecipe("switch", "Nintendo Switch (Atmosphere + ftpd)", "devkitA64 + libnx", ("aarch64-none-elf-gcc", "elf2nro"), ("garlic_suite/oracles/console_apps/multi_console_oracles.c",), "garlic_switch_oracle.nro", "make -f Makefile.switch", "Valid NRO0", 8087, "Joy-Con / Pro", "switch", ("1. Place .nro into sd:/switch/garlic_oracle/ OR push via ftpd :5000.",)),
}


class ConsoleAppBuilder:
    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)

    def detect_toolchains(self) -> dict[str, Any]:
        return {
            tid: {
                "display_name": rec.display_name, "toolchain": rec.toolchain_name,
                "detected_binaries": [b for b in rec.toolchain_binaries if shutil.which(b)],
                "ready_to_compile_locally": any(shutil.which(b) for b in rec.toolchain_binaries),
                "output_artifact": rec.output_artifact, "ftp_console_id": rec.ftp_console_id or None,
            }
            for tid, rec in APP_BUILD_RECIPES.items()
        }

    def get_full_instructions(self, target_id: str) -> dict[str, Any]:
        tid = target_id.strip().lower()
        if tid not in APP_BUILD_RECIPES:
            raise ValueError(f"Unknown build target {target_id!r}. Supported: {sorted(APP_BUILD_RECIPES)}")
        rec = APP_BUILD_RECIPES[tid]
        out: dict[str, Any] = {"recipe": asdict(rec)}
        if rec.ftp_console_id and rec.ftp_console_id in CONSOLE_FTP_GUIDES:
            out["ftp_guide"] = asdict(CONSOLE_FTP_GUIDES[rec.ftp_console_id])
        if tid == "x360":
            out["x360_badupdate_xeunshackle"] = {
                "verified_releases": Xbox360BadUpdateVerifier.VERIFIED_RELEASES,
                "preflight_checklist": list(Xbox360BadUpdateVerifier.PREFLIGHT_CHECKLIST),
            }
        return out

    def build_host_c_oracles(self, out_dir: str | Path = "build/native") -> dict[str, Any]:
        self.killswitch.assert_running()
        cc = shutil.which("gcc") or shutil.which("clang")
        if not cc:
            return {"ok": False, "error": "no_host_c_compiler_found"}
        dest = Path(out_dir)
        dest.mkdir(parents=True, exist_ok=True)
        cdir = self.suite_root / "garlic_suite" / "oracles" / "console_apps"
        built: list[dict[str, str]] = []
        for name, cmd, run_args in [
            ("pc_oracle_http", [cc, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wpedantic", str(cdir / "pc_oracle_http.c"), "-o", str(dest / "pc_oracle_http"), "-lm"], ["--self-test"]),
            ("multi_console_harness", [cc, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-Wpedantic", str(cdir / "multi_console_oracles.c"), str(cdir / "expand_endpoints.c"), "-o", str(dest / "multi_console_harness"), "-lm"], []),
        ]:
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                return {"ok": False, "failed_target": name, "stderr": r.stderr}
            t = subprocess.run([str(dest / name), *run_args], capture_output=True, text=True)
            if t.returncode != 0:
                return {"ok": False, "failed_selftest": name, "stderr": t.stderr}
            built.append({"name": name, "binary": str(dest / name), "selftest": t.stdout.strip()})
        return {"ok": True, "compiler": cc, "built": built}
