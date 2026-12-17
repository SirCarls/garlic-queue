"""PS2 Decompilation & Dual Delivery Helper (Ethernet Slim/Phat-Adapter OR Offline FreeMCBoot FAT32 MBR USB)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from garlic_suite.core.config import PathSafetyResolver


class Ps2DecompHelper:
    """Supports both offline FreeMCBoot FAT32 (MBR) USB (mass0:/GARLIC_PS2/) and LAN Ethernet (Slim / Phat adapter)."""

    def __init__(self) -> None:
        self.resolver = PathSafetyResolver()

    @staticmethod
    def hardware_notes() -> dict[str, str]:
        return {
            "ee_cpu": "MIPS R5900 (64-bit GPRs, 32-bit pointers, COP1 single-precision ONLY, no NaN/Inf, clamped MADD.S)",
            "vu_units": "VU0 (macro/micro) & VU1 (microcode + XGKICK -> GIF) with FTZ and +/-FLT_MAX clamping",
            "iop_cpu": "MIPS R3000A running .IRX modules (MODULE_RESIDENT_END / MODULE_NO_RESIDENT_END)",
            "ethernet_note": "PS2 Slim has built-in Ethernet; PS2 Phat requires the Network Adapter. Offline FreeMCBoot FAT32 MBR USB works on ALL models.",
            "usb_layout": "mass0:/GARLIC_PS2/QUEUE_CHECK.ELF + optional MY_MOD.IRX + queue_batch.tsv -> queue_results.txt",
            "fmcb_osdsys": "FreeMCBoot Configurator -> Configure OSDSYS -> Add entry -> mass0:/GARLIC_PS2/QUEUE_CHECK.ELF -> Save CNF to MC0",
        }

    def stage_usb_batch(self, usb_root: str | Path, rows: list[dict[str, str]], *, dry_run: bool = True) -> dict[str, Any]:
        safety = self.resolver.check_usb_root_safety(usb_root)
        if not safety["safe"] and safety["reason"] == "forbidden_root_flash_files":
            return {"ok": False, "error": "blocked_forbidden_usb_root_files", "hazards": safety["hazards"]}
        target_dir = Path(safety["path"]) / "GARLIC_PS2"
        tsv_lines = ["job_id\ttarget\top\tinputs_hex\tstatus"]
        for r in rows:
            tsv_lines.append(f"{r['job_id']}\tps2\t{r['op']}\t{r['inputs_hex']}\tNot assessed")
        if dry_run:
            return {"ok": True, "dry_run": True, "target_file": str(target_dir / "queue_batch.tsv"), "rows": len(rows)}
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "queue_batch.tsv").write_text("\n".join(tsv_lines) + "\n", encoding="utf-8")
        return {"ok": True, "staged_file": str(target_dir / "queue_batch.tsv"), "rows": len(rows)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="PS2 EE/IOP/VU/GS helper & FreeMCBoot USB batch stager.")
    p.parse_args()
    print(json.dumps(Ps2DecompHelper.hardware_notes(), indent=2))
