#!/usr/bin/env python3
"""device_fleet_setup.py — OOP 12-Device Fleet Presets, Zero-Knowledge Setup & `.recomp.json` Generator.

Auto-discovered in `garlic_queue/builtin_modules/`:
- `DeviceFleetCatalog`: 12 verified device presets including PS4 FW 9.00-14.02 (with 12.00 Vue-After-Free
  GoldHEN), Stock Garlic-LLM v1.22 + Custom Multi-Model Garlic-LLM Fork (`GRLCCST01`), host-mediated `.zim`
  routing (`wiki.py` / `ZIMROUTE`), Original Xbox (`xboxrecomp` + `nxdk`), PS4 (`PS4Recomp` + `shadPS4`),
  PS5 (`AnyPS5`), PS3 (`RPCS3` + `--on ps3`), Xbox 360 (`ReXGlue` + `--on x360`), and PS2 (`PS2Recomp`).
- `RecompProjectDescriptor`: Generates `.recomp.json` metadata following `https://recomp.fyi/schema/v1.json`.
- Pure stdlib, enforces `room` truncation cleanly, and obeys BOTH `GARLIC_MASTER_OFF` and `GARLIC_SUITE_OFF`
  env vars + `MASTER_OFF` / `SUITE_OFF.flag` files fail-closed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

NAME = "Device Fleet Setup"
ABOUT = "12 EZ device presets (PC/X360/PS3/PS2/PS4 GRLCCST01/PS5/Xbox/etc.) & .recomp.json generator."

DEVICE_PRESETS: dict[str, dict[str, Any]] = {
    "pc_local": {
        "target": "pc_x86",
        "url": "http://127.0.0.1:8083",
        "auth": "none (loopback)",
        "cool_mode": "EcoQoS / nice+10, 1-core, <=8GB RAM",
    },
    "pc_second_lan": {
        "target": "pc_x86",
        "url": "http://<LAN_IP>:8083",
        "auth": "X-API-Key OR ssh -N -R 8083:127.0.0.1:8083 user@main-pc",
        "cool_mode": "EcoQoS / nice+10, 1-core",
    },
    "x360": {
        "target": "x360",
        "url": "http://<X360_IP>:8080",
        "auth": "X-API-Key",
        "silicon_rule": "32-bit PPC BE CR0/XER[CA], VMX128, Xenos R500 (NEVER sub PS3/PC)",
    },
    "ps3": {
        "target": "ps3",
        "url": "http://<PS3_IP>:8080",
        "auth": "X-API-Key",
        "silicon_rule": "64-bit PPU BE + Cell SPU FTZ/0xFF/Smax/RTZ + webMAN :80/:21 + RPCS3 ref",
    },
    "ps2": {
        "target": "ps2",
        "url": "http://<PS2_IP>:8085",
        "auth": "LAN :8085 OR USB mass0:/GARLIC_PS2/",
        "silicon_rule": "MIPS R5900 + VU0/VU1 +/-FLT_MAX clamp + IOP .IRX (FreeMCBoot FAT32 MBR)",
    },
    "ps4_llm": {
        "target": "ps4",
        "url": "http://<PS4_IP>:8080/v1",
        "auth": "optional",
        "silicon_rule": "PS4 FW 9.00-14.02 (incl. 12.00 Vue-After-Free GoldHEN): Stock Garlic-LLM v1.22 or Custom Fork GRLCCST01 (/data/garlic_custom/); host-mediated append-only .zim via wiki.py/ZIMROUTE",
    },
    "ps4_helper": {
        "target": "ps4",
        "url": "http://<PS4_IP>:8082",
        "auth": "X-API-Key",
        "silicon_rule": "AMD Jaguar x86-64 (SSE4.2/AVX1, NO AVX2/FMA3), GRLO00001/GRLCHLP01; yields Not assessed when :8080 LLM busy",
    },
    "ps5": {
        "target": "ps5",
        "url": "http://<PS5_IP>:8084",
        "auth": "X-API-Key",
        "silicon_rule": "AMD Zen 2 AVX2/FMA3 + etaHEN FTP :1337 / elfldr :9021 + AnyPS5",
    },
    "xbox_og": {
        "target": "xbox",
        "url": "http://<XBOX_IP>:8086",
        "auth": "X-API-Key",
        "silicon_rule": "Intel PIII x86-32 + 80-bit x87 + NV2A + xboxrecomp / nxdk / extract-xiso",
    },
    "wiiu": {
        "target": "wiiu",
        "url": "http://<WIIU_IP>:8087",
        "auth": "X-API-Key",
        "silicon_rule": "Espresso PPC32 BE + Aroma .wuhb + nWiiURecomp",
    },
    "switch": {
        "target": "switch",
        "url": "http://<SWITCH_IP>:8088",
        "auth": "X-API-Key",
        "silicon_rule": "ARM64 Cortex-A57 FMINNM/FCVTZS + libnx .nro + SwitchRECOMP",
    },
    "n64_dc": {
        "target": "retro",
        "url": "offline_usb_or_gdb",
        "auth": "local",
        "silicon_rule": "N64 MIPS (N64Recomp / sm64 ref) / Dreamcast SH-4 (Flycast GDB)",
    },
}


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


class DeviceFleetCatalog:
    """OOP lookup & starter generator for the 12-device oracle fleet."""

    @classmethod
    def get_preset(cls, device_id: str) -> dict[str, Any]:
        key = str(device_id or "").strip().lower()
        if key in {"", "all", "list"}:
            return {"count": len(DEVICE_PRESETS), "presets": DEVICE_PRESETS}
        if key not in DEVICE_PRESETS:
            raise ValueError(f"Unknown device preset {device_id!r}; valid={sorted(DEVICE_PRESETS)}")
        return {"device_id": key, **DEVICE_PRESETS[key]}

    @staticmethod
    def build_recomp_json(
        *,
        game: str,
        system: str,
        toolchain: str,
        region: str = "USA",
        serial: str = "",
        status: str = "exploring",
    ) -> dict[str, Any]:
        allowed_status = {"exploring", "in-progress", "playable", "released", "complete", "paused"}
        st = str(status or "exploring").strip().lower()
        if st not in allowed_status:
            raise ValueError(f"status must be one of {sorted(allowed_status)}")
        return {
            "$schema": "https://recomp.fyi/schema/v1.json",
            "game": str(game or "").strip(),
            "system": str(system or "").strip().upper(),
            "type": "recomp",
            "toolchain": str(toolchain or "").strip(),
            "status": st,
            "original": {"region": str(region or "USA").strip().upper(), "serial": str(serial or "").strip()},
        }


TOOLS = [
    {
        "name": "fleet_device_preset",
        "description": "Get one-line setup preset for any of 12 oracle/console devices (pc_local, x360, ps3, ps2, ps4_llm, ps4_helper, ps5, xbox_og, wiiu, switch, n64_dc).",
        "inputSchema": {
            "type": "object",
            "properties": {"device_id": {"type": "string", "description": "Device preset ID or 'all'."}},
        },
    },
    {
        "name": "generate_recomp_json",
        "description": "Generate a clean .recomp.json starter file (recomp.fyi v1 schema for PS2Recomp/ReXGlue/xboxrecomp/PS4Recomp/N64Recomp).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "game": {"type": "string"},
                "system": {"type": "string"},
                "toolchain": {"type": "string"},
                "region": {"type": "string"},
                "serial": {"type": "string"},
                "status": {"type": "string"},
            },
            "required": ["game", "system", "toolchain"],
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
        p = DeviceFleetCatalog.get_preset(request.strip())
        if "presets" in p:
            return "presets=" + ",".join(sorted(p["presets"]))
        return json.dumps(p, separators=(",", ":"))

    return AskLoopHelper(
        "FLEETSETUP",
        _solve,
        "`FLEETSETUP: <device_id|all>` shows safe LAN/SSH/USB setup presets for all 12 suite devices.",
        rounds=3,
    )


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    if name == "fleet_device_preset":
        return DeviceFleetCatalog.get_preset(str(args.get("device_id", "all")))
    if name == "generate_recomp_json":
        return DeviceFleetCatalog.build_recomp_json(
            game=str(args.get("game", "")),
            system=str(args.get("system", "")),
            toolchain=str(args.get("toolchain", "")),
            region=str(args.get("region", "USA")),
            serial=str(args.get("serial", "")),
            status=str(args.get("status", "exploring")),
        )
    raise ValueError(f"Unknown tool {name!r}.")


if __name__ == "__main__":
    print(json.dumps(call("fleet_device_preset", {"device_id": "ps4_llm"}), indent=2))
