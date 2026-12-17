"""REA (Reverse Engineering Assistant / ReVa) + Ghidra Headless Workflow Bridge.

Allows REA inside an isolated sandbox/venv (where it CANNOT see secrets, keys, or .zim files)
to cleanly query local LLMs (including offline PS4 Garlic-LLM via the host clarification loop),
console hardware oracles, and automated Ghidra decryption/recomp export pipelines.
"""
from __future__ import annotations

import argparse
import json
import shlex
from pathlib import Path
from typing import Any


class ReaGhidraBridge:
    """Generates isolated REA/Ghidra headless commands and safe relay requests without leaking keys."""

    def __init__(self, ghidra_dir: str | Path = "tools/ghidra", rea_port: int = 8089) -> None:
        self.ghidra_dir = str(ghidra_dir)
        # Default REA/ReVa MCP port moved off :8080 to avoid colliding with PS4/local llama-server on :8080!
        self.rea_port = rea_port

    def build_headless_command(
        self,
        project_dir: str,
        project_name: str,
        binary_path: str,
        script_name: str = "AutoDecompTriage.py",
        script_path: str = "garlic_suite/rea_ghidra/ghidra_scripts",
        *,
        os_family: str = "linux",
    ) -> list[str]:
        exe = "analyzeHeadless.bat" if os_family == "windows" else "analyzeHeadless"
        headless = str(Path(self.ghidra_dir) / "support" / exe)
        return [
            headless,
            project_dir,
            project_name,
            "-import", binary_path,
            "-scriptPath", script_path,
            "-postScript", script_name,
            "-max-cpu", "2",  # Thermal-safe default for <= 8 GB DDR4 PCs
        ]

    def rea_mcp_config(self) -> dict[str, Any]:
        return {
            "mcp_server_name": "ReVa_Isolated",
            "transport": "http",
            "url": f"http://127.0.0.1:{self.rea_port}/mcp/message",
            "port_collision_note": "Bound to 127.0.0.1:8089 (never 0.0.0.0) so it does not clash with Garlic-LLM on :8080 or PC Oracle on :8083.",
            "llm_relay_rule": "REA calls host `garlic-queue` relay -> host handles .zim Wikipedia/StackOverflow lookups -> PS4 Garlic-LLM receives compact [HOST_FACT] only.",
        }

    def generate_workflow_manifest(self, target_console: str, binary_path: str) -> dict[str, Any]:
        recomp_map = {
            "x360": "ReXGlue SDK + XenonRecomp (XenonAnalyse jump tables + XenosCommandConverter)",
            "ps2": "PS2Recomp (ExportPS2Functions.java -> TOML/CSV + ps2xIOP)",
            "ps3": "RPCS3 reference + ps3_elf_nid + Cell SPU FTZ/RTZ audit",
            "ps5": "AnyPS5 relinker + SPIR-V shader validation",
            "switch": "Switch2RECOMP / SwitchRECOMP (ExeFS ARM64->C + NVN/Vulkan)",
            "wiiu": "nWiiURecomp (Espresso PPC32 + GX2)",
            "n64": "N64Recomp (MIPS R4300i)",
            "dreamcast": "Dreamcast SH-4 disassembly diaries workflow (watch FMAC non-fused rounding)",
        }
        return {
            "target_console": target_console,
            "binary": binary_path,
            "stages": [
                "1_engine_and_crypto_triage (GameEngineDetector + CryptoMathSuite entropy/S-box scan)",
                "2_ghidra_headless_import_and_decrypt_scan (AutoDecompTriage.py + AutoCryptoDecryptScan.py)",
                "3_export_recomp_maps (ExportForRecompSuites.py -> functions.jsonl / TOML / CSV)",
                f"4_static_recomp_pipeline ({recomp_map.get(target_console, 'Generic Ghidra + C++ lift')})",
                "5_rea_plus_garlic_llm_slice_naming (compact <=1500-token slices; PS4 uses NEED_WIKI/NEED_SO broker)",
                "6_hardware_oracle_signoff (verify carry/SIMD/rounding on real target; mark offline runs Not assessed)",
            ],
            "rea_mcp": self.rea_mcp_config(),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="REA + Ghidra isolated workflow planner.")
    parser.add_argument("--target", default="x360")
    parser.add_argument("--binary", default="game.xex")
    args = parser.parse_args(argv)
    br = ReaGhidraBridge()
    print(json.dumps(br.generate_workflow_manifest(args.target, args.binary), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
