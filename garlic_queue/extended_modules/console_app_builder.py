#!/usr/bin/env python3
"""console_app_builder.py — OOP 10-Console Custom App Builder & Safe 1-Stream FTP/GDB Planner.

Auto-discovered in `garlic_queue/builtin_modules/`:
- `SafeConsoleDeployer`: Verified build, packaging, input-pad, and delivery recipes across 10 console
  targets—including PS4 Custom Garlic-LLM Fork (`GRLCCST01`, FW 9.00-14.02 incl. 12.00 Vue-After-Free
  GoldHEN, binary `\\x00PSF` SFO + 1-button FTP `:2121`, `ShadPs4Plus-PkgExtractor` v1.1+, `PS4Recomp`),
  Original Xbox (`xboxrecomp` + `nxdk` + `extract-xiso`), PS3 (`RPCS3` + webMAN `:21`), Xbox 360
  (`ReXGlue` v0.14+ / `XenonRecomp`), PS2 (`PS2Recomp` + FreeMCBoot), PS5 (`AnyPS5` + `etaHEN`), etc.
- Pure stdlib, enforces `room` truncation cleanly, and obeys BOTH `GARLIC_MASTER_OFF` and `GARLIC_SUITE_OFF`
  env vars + flag files fail-closed.
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
from typing import Any

NAME = "Console App Builder"
ABOUT = "OOP custom XEX/PKG/ELF/WUHB/NRO builder & safe 1-stream LAN FTP/USB planner for 10 consoles."

CONSOLE_BUILD_RECIPES: dict[str, dict[str, Any]] = {
    "x360": {
        "artifact": "x360_oracle.xex",
        "toolchain": "XeLL / Bad Update + ReXGlue v0.14 (Clang 22+ Win / Clang 18+ Linux) / XenonRecomp / extract-xiso",
        "port": 8080,
        "delivery": "FAT32 USB formatted on Xbox 360 (subfolder only; NEVER root default.xex/updflash.bin/updxell.bin/xenon.z) OR 1-stream LAN FTP :21",
        "input_pad": "XInput + USB KB (L1+R1+Start -> Master OFF)",
        "silicon_rule": "32-bit PPC BE CR0/XER[CA], VMX128 NJ=1, Xenos R500",
    },
    "ps3": {
        "artifact": "ps3_oracle.pkg / EBOOT.BIN",
        "toolchain": "ps3toolchain / PSL1GHT (PPU64 + SPU SPE ELF) + RPCS3 offline reference",
        "port": 8080,
        "delivery": "1-stream LAN FTP :21 (webMAN MOD; PS3-only :80 probe) OR FAT32 MBR USB /dev_usb000/",
        "input_pad": "cellPad + USB KB",
        "silicon_rule": "64-bit PPU BE + Cell SPU non-IEEE FTZ/0xFF/Smax/RTZ + RSX NV40",
    },
    "ps2": {
        "artifact": "QUEUE_CHECK.ELF + IOP .IRX",
        "toolchain": "ps2dev/ps2sdk + ran-j/PS2Recomp (ps2xRecomp + ps2xRuntime + ps2xIOP)",
        "port": 8085,
        "delivery": "FAT32 MBR USB mass0:/GARLIC_PS2/ OR LAN :8085 + 1-stream FTP :21",
        "input_pad": "libpad + USB KB",
        "silicon_rule": "MIPS R5900 LE + VU0/VU1 FTZ/RTZ +/-FLT_MAX clamp (physical PS2 required)",
    },
    "ps4": {
        "artifact": "Garlic-LLM-Custom.pkg (GRLCCST01) / GRLO00001.pkg / GRLCHLP01.pkg (blocks PSAI00001/02/03/09/27/29)",
        "toolchain": "ps4_pkg_builder.py (real binary \\x00PSF SFO) + GoldHEN (FW 9.00-14.02 incl. 12.00 Vue-After-Free CUSA00960) + ShadPs4Plus-PkgExtractor v1.1+ + wie-project/PS4Recomp + shadPS4",
        "port": 8082,
        "delivery": "1-button GoldHEN 1-stream FTP :2121 -> /data/pkg/ (need 2x free space) OR exFAT USB root -> Package Installer",
        "input_pad": "OrbisPad + USB KB; Garlic-LLM runs on :8080 (host-mediated append-only .zim via wiki.py/ZIMROUTE; :8082 yields Not assessed when :8080 busy)",
        "silicon_rule": "AMD Jaguar x86-64 (SSE4.2/AVX1, NO AVX2/FMA3); single foreground app on Orbis OS",
    },
    "ps5": {
        "artifact": "ps5_oracle.elf",
        "toolchain": "ps5-payload-sdk + boykopovar/AnyPS5 (SPIR-V validation, anyps5-input.ini) + etaHEN",
        "port": 8084,
        "delivery": "etaHEN elfldr :9021 OR 1-stream LAN FTP :1337",
        "input_pad": "DualSense + SDL/anyps5-input.ini KB/Mouse",
        "silicon_rule": "AMD Zen 2 x86-64 (AVX2/FMA3)",
    },
    "xbox": {
        "artifact": "default.xbe",
        "toolchain": "nxdk (Open-Source Original Xbox SDK) + sp00nznet/xboxrecomp (XBE -> C) + extract-xiso",
        "port": 8086,
        "delivery": "1-stream private-LAN FTP :21 to E:\\Apps\\GarlicOracle\\",
        "input_pad": "SDL/XID pad + USB KB",
        "silicon_rule": "Intel Pentium III x86-32 + 80-bit x87 + NV2A register combiners",
    },
    "wiiu": {
        "artifact": "garlic_wiiu_oracle.wuhb",
        "toolchain": "devkitPPC / wut + BlackLineInteractive/nWiiURecomp (.rpx/.rpl -> C++ Cafe OS HLE)",
        "port": 8087,
        "delivery": "FAT32 SD /wiiu/apps/ OR 1-stream FTPiiU :21",
        "input_pad": "VPAD + KPAD + USB KB",
        "silicon_rule": "Espresso PPC32 BE + Paired-Singles SIMD",
    },
    "switch": {
        "artifact": "garlic_switch_oracle.nro",
        "toolchain": "devkitA64 / libnx + SwitchRECOMP-Dev/Switch2RECOMP (ExeFS ARM64 -> C)",
        "port": 8088,
        "delivery": "FAT32 SD /switch/ OR 1-stream sys-ftpd :5000",
        "input_pad": "hidPad + USB KB",
        "silicon_rule": "ARM64 Cortex-A57 FMINNM/FCVTZS overflow clamp",
    },
    "dreamcast": {
        "artifact": "1ST_READ.BIN / garlic_dc.elf",
        "toolchain": "KallistiOS (KOS) + Flycast (-DENABLE_GDB_SERVER=ON -> 127.0.0.1:3263)",
        "port": 3263,
        "delivery": "SD/GDEMU image OR Flycast GDB stub (127.0.0.1:3263, set arch sh4, set endian little)",
        "input_pad": "Maple controller + DC KB",
        "silicon_rule": "Hitachi SH-4 LE + PowerVR2 CLX2 tile-based deferred renderer",
    },
    "n64": {
        "artifact": "garlic_n64_oracle.z64",
        "toolchain": "libdragon + N64Recomp/N64Recomp + sm64 matching decomp reference",
        "port": 0,
        "delivery": "EverDrive/SummerCart64 FAT32 SD (offline USB/SD verification)",
        "input_pad": "N64 controller",
        "silicon_rule": "MIPS VR4300 BE + RSP vector coprocessor",
    },
}

FORBIDDEN_PATHS = frozenset({
    "updflash.bin",
    "updxell.bin",
    "dev_flash",
    "kboot.conf",
    "xenon.z",
    "vmlinux",
    "/default.xex",
    "/system",
    "/update",
})


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = []
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.append(Path(str(dp)))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


class AskLoopHelper:
    """Self-contained helper matching `garlic_queue.modules.Helper` shape with strict `room` capping."""

    def __init__(self, word: str, solve: Any, how: str, rounds: int = 3) -> None:
        self.word = word
        self.solve = solve
        self.how = how
        self.rounds = rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$")

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self) -> str:
        return (
            "You have a helper. Reply with one line of the form shown, then stop; "
            "you get the result back and can answer. If not needed, just answer.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        m = self._request.search(answer or "")
        req = m.group(1).strip().strip('`*"').strip() if m else ""
        return req[:400] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return str(request)[:80]

    def run(self, request: str, room: int | None = None) -> str:
        try:
            res = self.solve(request)
        except ValueError as exc:
            res = f"not done: {exc}. Fix the request, or answer without it."
        out = f"{self.word}_RESULT: {res}"
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


class SafeConsoleDeployer:
    """Validates safe 1-stream private-LAN FTP & USB staging plans for custom console binaries."""

    @classmethod
    def get_recipe(cls, console: str) -> dict[str, Any]:
        key = str(console or "").strip().lower()
        if key in {"", "all", "list"}:
            return {
                "count": len(CONSOLE_BUILD_RECIPES),
                "consoles": sorted(CONSOLE_BUILD_RECIPES),
                "recipes": CONSOLE_BUILD_RECIPES,
            }
        if key not in CONSOLE_BUILD_RECIPES:
            raise ValueError(f"Unknown console {console!r}; valid={sorted(CONSOLE_BUILD_RECIPES)}")
        return {"console": key, **CONSOLE_BUILD_RECIPES[key]}

    @classmethod
    def plan_deploy(
        cls,
        *,
        console: str,
        method: str,
        target_path: str,
        lan_ip: str = "",
        confirm: bool = False,
    ) -> dict[str, Any]:
        recipe = cls.get_recipe(console)
        m = str(method or "usb").strip().lower()
        if m not in {"usb", "ftp", "gdb"}:
            raise ValueError("method must be 'usb', 'ftp', or 'gdb'.")
        tpath = str(target_path or "").strip()
        if not tpath or ".." in tpath.replace("\\", "/").split("/"):
            raise ValueError("Invalid or traversing target_path.")
        low = tpath.replace("\\", "/").lower()
        for bad in FORBIDDEN_PATHS:
            if bad.startswith("/"):
                if low == bad or low.startswith(bad + "/"):
                    raise ValueError(f"Blocked hazardous flash/boot/root deploy target matching {bad!r}.")
            elif bad in low:
                raise ValueError(f"Blocked hazardous flash/boot/root deploy target matching {bad!r}.")

        if m == "ftp":
            try:
                ip = ipaddress.ip_address(str(lan_ip or "").strip())
            except ValueError as exc:
                raise ValueError("FTP deployment requires a literal private RFC 1918 lan_ip.") from exc
            if ip.is_link_local or ip.is_multicast or not (ip.is_private or ip.is_loopback):
                raise ValueError(f"Blocked non-private FTP IP {lan_ip!r}.")

        return {
            "ok": True,
            "console": recipe["console"],
            "artifact": recipe["artifact"],
            "method": m,
            "lan_ip": lan_ip if m == "ftp" else "local",
            "target_path": tpath,
            "max_ftp_streams": 1 if m == "ftp" else 0,
            "auto_format_usb": False,
            "execution_mode": "CONFIRMED_LIVE" if confirm else "DRY_RUN_ONLY",
        }


TOOLS = [
    {
        "name": "console_app_recipe",
        "description": "Get custom oracle/fork app build/PKG/ELF/XEX/WUHB/NRO recipe for 10 consoles (x360, ps3, ps2, ps4, ps5, xbox, wiiu, switch, dreamcast, n64).",
        "inputSchema": {
            "type": "object",
            "properties": {"console": {"type": "string", "description": "Console ID or 'all'."}},
        },
    },
    {
        "name": "console_deploy_plan",
        "description": "Validate safe dry-run USB or 1-stream private-LAN FTP deployment plan (blocks flash/boot/root hazards).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "console": {"type": "string"},
                "method": {"type": "string", "enum": ["usb", "ftp", "gdb"]},
                "target_path": {"type": "string"},
                "lan_ip": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            "required": ["console", "method", "target_path"],
        },
    },
]


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> AskLoopHelper:
    def _solve(request: str) -> str:
        ks = _killswitch_reason(settings)
        if ks:
            raise ValueError(ks)
        rec = SafeConsoleDeployer.get_recipe(request.strip())
        if "consoles" in rec:
            return "consoles=" + ",".join(rec["consoles"])
        return f"{rec['console']}: {rec['artifact']} | {rec['toolchain']} | {rec['delivery']}"

    return AskLoopHelper(
        "APPBUILD",
        _solve,
        "`APPBUILD: <console|all>` shows safe custom XEX/PKG/ELF/WUHB/NRO build & deploy rules.",
        rounds=3,
    )


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    if name == "console_app_recipe":
        return SafeConsoleDeployer.get_recipe(str(args.get("console", "all")))
    if name == "console_deploy_plan":
        return SafeConsoleDeployer.plan_deploy(
            console=str(args.get("console", "")),
            method=str(args.get("method", "usb")),
            target_path=str(args.get("target_path", "")),
            lan_ip=str(args.get("lan_ip", "")),
            confirm=bool(args.get("confirm", False)),
        )
    raise ValueError(f"Unknown tool {name!r}.")


if __name__ == "__main__":
    print(json.dumps(call("console_app_recipe", {"console": "ps4"}), indent=2))
