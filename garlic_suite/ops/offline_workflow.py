"""Generic Checkpointed Offline Auto-Handoff Workflow Engine (Works With Any Game/Binary Project).

Completely user-agnostic and project-agnostic (never hard-codes game paths), while providing clean
reusable presets (such as `xbox360_rexglue_ppc`, `ps3_cell_spu`, `ps2_ee_vu`, `generic_x86_arm64`)
so you can point it at your local static recompilation folder and run an automatic, thermal-safe,
offline multi-machine workflow across your Laptop + PS4 Garlic-LLM + PS3 (and hold Xbox 360 32-bit
carry/VMX128 checks as `Not assessed` until your Xbox 360 is online!).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from garlic_suite.core.config import PathSafetyResolver
from garlic_suite.core.fleet_manager import ConflictFreeFleetManager
from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.queue_engine import AutoQueueManager, QueueJob
from garlic_suite.core.thermals import ThermalGovernor
from garlic_suite.crypto_math.algorithms import CryptoMathSuite
from garlic_suite.engines.detector import GameEngineDetector
from garlic_suite.hardware.asset_inspector import ConsoleAssetInspector


WORKFLOW_PRESETS: dict[str, dict[str, Any]] = {
    "xbox360_rexglue_ppc": {
        "display_name": "Xbox 360 Static Recomp (ReXGlue / Xenon PPC32 + Xenos PM4)",
        "primary_target": "x360",
        "offline_stages": [
            "1_binary_engine_crypto_triage",
            "2_ghidra_rexglue_slice_prep",
            "3_offline_llm_naming_and_review",
            "4_silicon_isolated_oracle_stage",
            "5_handover_md_and_replay_export",
        ],
        "silicon_rule": "32-bit PPC CR0/XER[CA] & VMX128 checks MUST run on --on x360 (held as Not assessed if only PS3/PS4/Laptop are online; NEVER substitute PS3 64-bit!).",
    },
    "ps3_cell_spu": {
        "display_name": "PS3 Cell PPU64 + SPU Non-IEEE + RSX Workflow",
        "primary_target": "ps3",
        "offline_stages": [
            "1_binary_engine_crypto_triage",
            "2_nid_and_spu_dma_scan",
            "3_offline_llm_naming_and_review",
            "4_silicon_isolated_oracle_stage",
            "5_handover_md_and_replay_export",
        ],
        "silicon_rule": "64-bit PPU & SPU non-IEEE FTZ/RTZ/Smax checks route to --on ps3.",
    },
    "ps2_ee_vu": {
        "display_name": "PS2 MIPS R5900 EE + VU0/VU1 + IOP (.IRX) Workflow",
        "primary_target": "ps2",
        "offline_stages": [
            "1_binary_engine_crypto_triage",
            "2_ps2recomp_map_and_vu_audit",
            "3_offline_llm_naming_and_review",
            "4_silicon_isolated_oracle_stage",
            "5_handover_md_and_replay_export",
        ],
        "silicon_rule": "Uses PS2 Ethernet (:8085) when reachable or stages offline FAT32 MBR USB (mass0:/GARLIC_PS2/) as Not assessed.",
    },
    "generic_x86_arm64": {
        "display_name": "Generic PC / PS4 / PS5 / Switch Binary Decomp Workflow",
        "primary_target": "pc_x86",
        "offline_stages": [
            "1_binary_engine_crypto_triage",
            "2_ghidra_symbol_and_crypto_scan",
            "3_offline_llm_naming_and_review",
            "4_silicon_isolated_oracle_stage",
            "5_handover_md_and_replay_export",
        ],
        "silicon_rule": "Native host x87/SSE2/EFLAGS runs on --on pc; ARM64 FCVTZS differences flagged explicitly.",
    },
}


@dataclass
class HandoffJobState:
    run_id: str
    project_name: str
    project_dir: str
    preset: str
    current_stage_idx: int = 0
    status: str = "ready"  # ready | running | paused | cooling | done | master_off
    completed_stages: list[str] = field(default_factory=list)
    findings: dict[str, Any] = field(default_factory=dict)
    queued_job_ids: list[str] = field(default_factory=list)
    not_assessed_count: int = 0
    updated_utc: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))


class OfflineAutoWorkflowEngine:
    """Drives atomic, resumable, offline auto-handoff workflows across any user project & fleet."""

    def __init__(
        self,
        *,
        state_dir: str | Path = "data/workflows",
        suite_root: str | Path | None = None,
        fleet: ConflictFreeFleetManager | None = None,
        queue_mgr: AutoQueueManager | None = None,
    ) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.resolver = PathSafetyResolver(self.suite_root)
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.governor = ThermalGovernor()
        self.fleet = fleet or ConflictFreeFleetManager(self.state_dir / "fleet.json", suite_root=self.suite_root)
        self.queue_mgr = queue_mgr or AutoQueueManager(self.state_dir / "queue.json")
        self.engine_det = GameEngineDetector()
        self.asset_ins = ConsoleAssetInspector()
        self.crypto = CryptoMathSuite()

    def _state_file(self, run_id: str) -> Path:
        return self.state_dir / f"{run_id}_checkpoint.json"

    def save_checkpoint(self, st: HandoffJobState) -> Path:
        st.updated_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        p = self._state_file(st.run_id)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(st), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, p)
        return p

    def load_checkpoint(self, run_id: str) -> HandoffJobState | None:
        p = self._state_file(run_id)
        if not p.is_file():
            return None
        return HandoffJobState(**json.loads(p.read_text(encoding="utf-8")))

    def create_workflow(self, *, project_name: str, project_dir: str | Path, preset: str = "xbox360_rexglue_ppc") -> HandoffJobState:
        if preset not in WORKFLOW_PRESETS:
            raise ValueError(f"Unknown preset {preset!r}. Available: {sorted(WORKFLOW_PRESETS)}")
        info = self.resolver.normalize(project_dir)
        if not info["ok"]:
            raise ValueError(f"Invalid project directory: {info.get('error') or info.get('reason')}")
        digest = hashlib.sha256(f"{project_name}|{info['normalized']}|{preset}".encode("utf-8")).hexdigest()[:10]
        run_id = f"wf_{preset}_{digest}"
        existing = self.load_checkpoint(run_id)
        if existing is not None:
            return existing
        st = HandoffJobState(run_id=run_id, project_name=project_name.strip() or "UntitledProject", project_dir=info["normalized"], preset=preset)
        self.save_checkpoint(st)
        return st

    def step_workflow(self, st: HandoffJobState, *, sample_binary: str | Path | None = None) -> dict[str, Any]:
        """Executes exactly ONE atomic stage (safe to pause, resume, or run inside a GUI timer loop)."""
        if self.killswitch.is_off():
            st.status = "master_off"
            self.save_checkpoint(st)
            return {"ok": False, "status": "master_off", "message": "GARLIC_MASTER_OFF engaged."}

        snap = self.governor.sample(master_off=False)
        if snap.state in ("cooling", "ram_low"):
            st.status = "cooling"
            self.save_checkpoint(st)
            return {"ok": True, "status": "cooling", "message": f"Deferred due to {snap.state} (free RAM {snap.ram_avail_mb} MB)."}

        stages = WORKFLOW_PRESETS[st.preset]["offline_stages"]
        if st.current_stage_idx >= len(stages):
            st.status = "done"
            self.save_checkpoint(st)
            return {"ok": True, "status": "done", "stage": "complete"}

        stage = stages[st.current_stage_idx]
        st.status = "running"
        target = WORKFLOW_PRESETS[st.preset]["primary_target"]
        summary = self.fleet.fleet_summary()

        if st.current_stage_idx == 0:
            # Stage 1: Static binary, game engine & crypto constant triage (100% offline on laptop)
            bin_path = Path(sample_binary) if sample_binary else None
            if bin_path is None and Path(st.project_dir).is_dir():
                for ext in ("*.xex", "*.elf", "*.bin", "*.xbe", "*.exe"):
                    cands = sorted(Path(st.project_dir).glob(ext))
                    if cands:
                        bin_path = cands[0]
                        break
            if bin_path and bin_path.is_file():
                hdr = self.asset_ins.inspect_file(bin_path)
                eng = self.engine_det.scan_file(bin_path, max_bytes=2 * 1024 * 1024)
                crypto_hits = self.crypto.detect_crypto_constants(bin_path.read_bytes()[: 256 * 1024])
                st.findings["triage"] = {"binary": bin_path.name, "header": hdr, "engines": eng["engines"], "crypto": crypto_hits}
            else:
                st.findings["triage"] = {"binary": None, "note": "No executable found in root; ready for user binary selection."}

        elif st.current_stage_idx == 1:
            # Stage 2: Ghidra / ReXGlue / Slice prep plan (<= 1,500 tokens per slice for 4K PS4 & laptop LLM)
            st.findings["slice_plan"] = {
                "max_slice_tokens": 1500,
                "ps4_context_cap": 4096,
                "host_zim_clarify_enabled": True,
                "target": target,
            }

        elif st.current_stage_idx == 2:
            # Stage 3: Stage deduplicated offline LLM jobs across available Laptop + PS4 LLMs
            online_llms = [n["node_id"] for n in summary["nodes"] if n["category"] == "llm" and n["enabled"] and n["status"] in ("ready", "busy", "warm")]
            job = QueueJob(
                job_id=f"{st.run_id}_llm_triage",
                kind="llm_ask",
                target=target,
                rigor="standard",
                payload={"project": st.project_name, "preset": st.preset, "allow_host_zim_clarify": True, "assigned_llms": online_llms},
                keep=["Preserve exact hex offsets and volatile MMIO casts", "Keep reply concise for 4K-8K context"],
                avoid=["Never cross-substitute PS3 64-bit CR0 for Xbox 360 32-bit CR0"],
            )
            added, jid = self.queue_mgr.enqueue(job)
            if added:
                st.queued_job_ids.append(jid)
            st.findings["offline_llm_stage"] = {"online_llms": online_llms, "queued_job": jid}

        elif st.current_stage_idx == 3:
            # Stage 4: Silicon-isolated hardware oracle routing!
            matching_oracles = [
                n["node_id"] for n in summary["nodes"]
                if n["category"] == "oracle" and n["device_type"] == target and n["enabled"] and n["status"] in ("ready", "busy", "warm")
            ]
            hw_job = QueueJob(
                job_id=f"{st.run_id}_hw_verify",
                kind="oracle_exec",
                target=target,
                rigor="full",
                payload={"project": st.project_name, "check": "carry_cr0_and_simd_boundaries"},
                held=(len(matching_oracles) == 0),
                status="waiting" if matching_oracles else "not_assessed",
            )
            added, jid = self.queue_mgr.enqueue(hw_job)
            if added:
                st.queued_job_ids.append(jid)
            if not matching_oracles:
                self.queue_mgr.mark_not_assessed(jid, f"No online physical '{target}' oracle — held safely for replay without cross-substituting other consoles.")
                st.not_assessed_count += 1
            st.findings["oracle_stage"] = {
                "target": target,
                "online_matching_oracles": matching_oracles,
                "hardware_status": "queued_live" if matching_oracles else "Not assessed (held for replay)",
                "silicon_rule": WORKFLOW_PRESETS[st.preset]["silicon_rule"],
            }

        elif st.current_stage_idx == 4:
            # Stage 5: Export clean Markdown Handover Card (ZERO .docx!)
            handover_path = self.state_dir / f"{st.run_id}_HANDOVER.md"
            md = [
                f"# Offline Auto-Workflow Handover — {st.project_name}",
                "",
                f"- **Run ID:** `{st.run_id}`",
                f"- **Preset:** `{st.preset}` (`{WORKFLOW_PRESETS[st.preset]['display_name']}`)",
                f"- **Primary Silicon Target:** `{target}`",
                f"- **Fleet Snapshot:** `{summary['banner']}`",
                f"- **Not Assessed Hardware Items Held for Replay:** `{st.not_assessed_count}`",
                f"- **Silicon Isolation Rule:** {WORKFLOW_PRESETS[st.preset]['silicon_rule']}",
                "",
                "## Stage Findings (JSON)",
                "```json",
                json.dumps(st.findings, indent=2),
                "```",
            ]
            handover_path.write_text("\n".join(md) + "\n", encoding="utf-8")
            st.findings["handover_markdown"] = str(handover_path)

        st.completed_stages.append(stage)
        st.current_stage_idx += 1
        st.status = "done" if st.current_stage_idx >= len(stages) else "ready"
        self.save_checkpoint(st)
        return {"ok": True, "stage_completed": stage, "status": st.status, "progress": f"{st.current_stage_idx}/{len(stages)}"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generic offline auto-handoff workflow engine.")
    parser.add_argument("--presets", action="store_true")
    parser.add_argument("--project", default="", help="Project folder path")
    parser.add_argument("--name", default="GenericDecompProject")
    parser.add_argument("--preset", default="xbox360_rexglue_ppc", choices=sorted(WORKFLOW_PRESETS))
    args = parser.parse_args(argv)
    if args.presets or not args.project:
        print(json.dumps(WORKFLOW_PRESETS, indent=2))
        return 0
    eng = OfflineAutoWorkflowEngine()
    st = eng.create_workflow(project_name=args.name, project_dir=args.project, preset=args.preset)
    steps = []
    while st.status not in ("done", "master_off", "cooling"):
        steps.append(eng.step_workflow(st))
    print(json.dumps({"run_id": st.run_id, "status": st.status, "steps": steps}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
