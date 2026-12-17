"""Unified Setup, Builder, FTP & Anti-Gravity Workspace Bootstrapper (Dry-Run by Default, Dec 2026 Spec).

Provides:
1. `--doctor`: Checks Master OFF, RAM/GPU/iGPU laptop plan, local toolchains, global ~/.gemini/config/mcp_config.json
   duplicate-server collisions, and FTP readiness.
2. `--bootstrap-antigravity <workspace_dir>`: Stages EVERY file Google Anti-Gravity scans:
   - `AGENTS.md` + `AGENT_MANIFEST.json`
   - `.agents/rules/garlic-suite-rules.md`
   - `.agents/mcp_config.json` (workspace MCP server config)
   - `.agents/skills.json` (project-level skill index explicitly expanded by Antigravity)
   - `.agents/skills/{garlic-ftp-deploy,garlic-console-builder,garlic-offline-workflow}/SKILL.md`
   - `.agents/workflows/{ftp-deploy,build-console-app,offline-decomp-run}.md` (slash-command workflows)
3. `--console-guide <id>`: Prints combined Build + FTP Client + On-Console App Installation instructions.
"""
from __future__ import annotations

import argparse
import json
import os
import textwrap
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.thermals import ThermalGovernor
from garlic_suite.llm.local_llm_installer import HardwareGpuAdvisor
from garlic_suite.oracles.console_app_builder import ConsoleAppBuilder
from garlic_suite.oracles.ftp_client_manager import CONSOLE_FTP_GUIDES


ANTIGRAVITY_MODULES_MANIFEST: dict[str, Any] = {
    "schema_version": "4.4.0",
    "suite_name": "Garlic Universal Decompilation, Easy FTP Client, App Builder & Anti-Gravity Suite",
    "isolated_runner": "python3 -I garlic_run.py <module> [args...]",
    "master_off_check": "python3 -I garlic_run.py garlic_suite.core.killswitch status",
    "antigravity_entry_files": [
        ".agents/workflows/build-badavatar-usb.md",
        "AGENTS.md",
        "AGENT_MANIFEST.json",
        ".agents/rules/garlic-suite-rules.md",
        ".agents/mcp_config.json",
        ".agents/skills.json",
        ".agents/skills/garlic-ftp-deploy/SKILL.md",
        ".agents/skills/garlic-console-builder/SKILL.md",
        ".agents/skills/garlic-offline-workflow/SKILL.md",
        ".agents/workflows/ftp-deploy.md",
        ".agents/workflows/build-console-app.md",
        ".agents/workflows/offline-decomp-run.md",
    ],
    "modules_for_antigravity": [
        {"id": "easy_ftp_builder_gui", "module": "garlic_suite.gui.ftp_and_builder_gui", "purpose": "User-friendly visual FTP client, plain-English console setup guide, and app builder GUI (--plain <console>)."},
        {"id": "easy_setup_wizard", "module": "garlic_suite.ops.easy_setup_wizard", "purpose": "Zero-knowledge interactive plain-English terminal setup, FTP, and Anti-Gravity wizard."},
        {"id": "killswitch", "module": "garlic_suite.core.killswitch", "purpose": "Check/engage/reset global GARLIC_MASTER_OFF killswitch before any action."},
        {"id": "ftp_client", "module": "garlic_suite.oracles.ftp_client_manager", "purpose": "1-stream private-LAN FTP client + on-console install guides for X360/PS3/PS4/PS5/PS2/Xbox/WiiU/Switch."},
        {"id": "console_app_builder", "module": "garlic_suite.oracles.console_app_builder", "purpose": "Toolchain detector, C11/C99 host builder, BadUpdate 1.3/ABadAvatar/XeUnshackle & app setup instructions."},
        {"id": "badavatar_usb_builder", "module": "garlic_suite.oracles.badavatar_usb_builder", "purpose": "Working Xbox 360 ABadAvatar v1.3-beta + XeUnshackle v1.03 & Simple Point-to-Directory USB/Folder Stager (--dest /any/path)."},
        {"id": "remote_deploy", "module": "garlic_suite.oracles.remote_deploy", "purpose": "Ethernet deployment path guards & Xbox 360 BadUpdate/XeUnshackle FAT32 USB pre-flight auditor."},
        {"id": "setup_wizard", "module": "garlic_suite.ops.setup_and_builder_wizard", "purpose": "Doctor, global MCP collision detector, Anti-Gravity workspace bootstrapper & combined guides."},
        {"id": "fleet_manager", "module": "garlic_suite.core.fleet_manager", "purpose": "Unbounded conflict-free LLM & Console Oracle fleet + status symbols + live online counts."},
        {"id": "local_llm_installer", "module": "garlic_suite.llm.local_llm_installer", "purpose": "Laptop/PC dGPU/iGPU/RAM/cooling LLM advisor + edge-case-safe GUI path picker."},
        {"id": "offline_workflow", "module": "garlic_suite.ops.offline_workflow", "purpose": "Generic 5-stage checkpointed offline auto-handoff workflow (works with COD3 or any project)."},
        {"id": "module_loader", "module": "garlic_suite.modules.module_loader", "purpose": "Loads all 17 built-in garlic-queue plugins + user private non-release modules safely."},
        {"id": "zim_updater", "module": "garlic_suite.knowledge.zim_updater", "purpose": "3s-bounded SMB/UNC .zim path probe + Kiwix Wikipedia/StackOverflow dump updater."},
        {"id": "ps4_wiki_relay", "module": "garlic_suite.knowledge.ps4_wiki_relay", "purpose": "Strict PS4 Garlic-LLM v1.22 Wikipedia-only relay: PROMPT->AI_ASKS_CLARIFICATION->script_lookup->WIKIPEDIA_CLARIFICATION (PS4 sees zero files/scripts)."},
        {"id": "local_llm_gui", "module": "garlic_suite.gui.local_llm_gui", "purpose": "Dark-mode Windows/Linux Local LLM Suite GUI with unlimited HF + local .gguf model library."},
        {"id": "console_builder_gui", "module": "garlic_suite.gui.console_builder_gui", "purpose": "Redesigned Dark-Mode 2-Pane Console Builder, Simple USB Path Stager & Private-LAN FTP Studio."},
        {"id": "zim_broker", "module": "garlic_suite.knowledge.zim_broker", "purpose": "Host-only offline .zim clarification loop for <=4K PS4 Garlic-LLM & Laptop/LAN LLMs."},
        {"id": "xenos_gpu", "module": "garlic_suite.hardware.xenos_gpu", "purpose": "Console-free Xbox 360 Xenos PM4 command buffer decoder -> DX10/11/12/Vulkan."},
        {"id": "xenos_r500", "module": "garlic_suite.hardware.xenos_r500_shader", "purpose": "Console-free Xbox 360 Xenos R500 96-bit shader disassembler -> HLSL/GLSL/ReXGlue C++."},
        {"id": "cpu_rounding", "module": "garlic_suite.hardware.cpu_rounding", "purpose": "Intel/AMD/ARM64/PPC32/Cell SPU/PS2 R5900/SH-4 rounding & F2I divergence engine."},
        {"id": "memory_helpers", "module": "garlic_suite.hardware.memory_helpers", "purpose": "Endian/32->64 rebase/VMX128 WZYX/Morton 2D/Xenos 2D tiling/HENDEC3N/DEC3N."},
        {"id": "sweep_engine", "module": "garlic_suite.sweeps.sweep_engine", "purpose": "Deterministic hardware/software verification sweeps & JSONL/TSV oracle feeds."},
        {"id": "dashboard_app", "module": "garlic_suite.gui.dashboard_app", "purpose": "Overhauled 7-tab Tkinter Operator Dashboard + 2,000-line bounded secret-scrubbed terminal."},
    ],
}


class SetupAndBuilderWizard:
    """Runs zero-knowledge diagnostics, checks global MCP collisions, and bootstraps Anti-Gravity."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.governor = ThermalGovernor()
        self.hw_advisor = HardwareGpuAdvisor()
        self.builder = ConsoleAppBuilder(self.suite_root)

    @staticmethod
    def check_global_mcp_collision(global_mcp_path: str | Path | None = None) -> dict[str, Any]:
        """Checks ~/.gemini/config/mcp_config.json for duplicate garlic_queue/rea MCP declarations."""
        p = Path(global_mcp_path) if global_mcp_path else (Path.home() / ".gemini" / "config" / "mcp_config.json")
        if not p.is_file():
            return {"global_config_found": False, "collisions": [], "advice": "No global ~/.gemini/config/mcp_config.json found; workspace .agents/mcp_config.json is safe."}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            servers = raw.get("mcpServers", {}) if isinstance(raw, dict) else {}
            hits = [k for k in servers if any(t in k.lower() for t in ("garlic", "rea", "reva"))]
            return {
                "global_config_found": True,
                "collisions": hits,
                "advice": (
                    f"Global MCP config already declares {hits}. Remove duplicate entries from workspace .agents/mcp_config.json so Anti-Gravity does not double-load tool definitions."
                    if hits
                    else "No colliding garlic/rea entries found in global ~/.gemini/config/mcp_config.json."
                ),
            }
        except Exception as exc:  # noqa: BLE001
            return {"global_config_found": True, "collisions": [], "advice": f"Could not parse global mcp_config.json: {exc}"}

    def doctor(self) -> dict[str, Any]:
        m_off = self.killswitch.is_off()
        therm = self.governor.sample(master_off=m_off)
        llm_plan = self.hw_advisor.recommend_plan(is_laptop=True)
        toolchains = self.builder.detect_toolchains()
        return {
            "master_off": m_off,
            "thermal_state": therm.state,
            "ram_total_mb": therm.ram_total_mb,
            "ram_avail_mb": therm.ram_avail_mb,
            "laptop_llm_recommendation": {
                "machine_class": llm_plan.machine_class,
                "gpu_name": llm_plan.gpu_name,
                "backend": llm_plan.recommended_backend,
                "ngl": llm_plan.recommended_ngl,
                "ctx": llm_plan.recommended_ctx,
                "model": llm_plan.recommended_model,
                "warnings": list(llm_plan.safety_warnings),
            },
            "global_mcp_check": self.check_global_mcp_collision(),
            "ftp_consoles_supported": sorted(CONSOLE_FTP_GUIDES),
            "ready_local_toolchains": [k for k, v in toolchains.items() if v["ready_to_compile_locally"]],
            "antigravity_module_count": len(ANTIGRAVITY_MODULES_MANIFEST["modules_for_antigravity"]),
        }

    def bootstrap_antigravity_workspace(self, target_dir: str | Path, *, dry_run: bool = True) -> dict[str, Any]:
        """Stages Anti-Gravity .agents/rules, .agents/skills, .agents/skills.json, .agents/workflows & mcp_config.json."""
        self.killswitch.assert_running()
        dest = Path(target_dir).resolve()
        files: dict[str, str] = {
            "AGENT_MANIFEST.json": json.dumps(ANTIGRAVITY_MODULES_MANIFEST, indent=2) + "\n",
            ".agents/mcp_config.json": json.dumps({
                "mcpServers": {
                    "garlic_queue_local": {
                        "command": "python3",
                        "args": ["-m", "garlic_queue.mcp_server"],
                        "env": {"GARLIC_SUITE_PORTABLE": "1"},
                    },
                    "rea_isolated_http": {
                        "serverUrl": "http://127.0.0.1:8089/mcp/message",
                    },
                }
            }, indent=2) + "\n",
            ".agents/skills.json": json.dumps({
                "skills": [
                    ".agents/skills/garlic-ftp-deploy/SKILL.md",
                    ".agents/skills/garlic-console-builder/SKILL.md",
                    ".agents/skills/garlic-offline-workflow/SKILL.md",
                ]
            }, indent=2) + "\n",
            ".agents/rules/garlic-suite-rules.md": textwrap.dedent("""
                # Garlic Universal Suite — Always-On Anti-Gravity Rules
                1. Check `python3 -I garlic_run.py garlic_suite.core.killswitch status` before running any workflow, build, or FTP push.
                2. Never hard-code personal paths, API keys, passwords, or real LAN IPs into tracked files.
                3. Never cross-substitute console silicon: `--on x360` (32-bit PPC CR0/XER[CA] & VMX128) is strictly separate from `--on ps3` (64-bit PPU + non-IEEE Cell SPU), `ps2` (MIPS R5900), and `--on pc` (host x86). Stamp unverified offline hardware checks `Not assessed`.
                4. Keep raw-math `ORACLE_EXEC` jobs (without `rigor`, `keep`, `avoid`) 100% passthrough.
                5. Always dry-run FTP transfers first (`ftp_client_manager`), restrict to private RFC 1918 LANs, enforce 1-stream transfers, and NEVER write to `/dev_flash`, `/dev_blind`, `/system`, `/update`, `/Flash`, `/C/`, or Xbox 360 root `default.xex` (E71 hazard).
                6. Explain every console setup, build, and FTP step in plain, friendly English for beginners (use `ftp_and_builder_gui --plain <console>` instead of dumping raw JSON).
                7. Keep all documentation strictly in pure Markdown (`.md`) — never generate `.docx` files.
            """).lstrip("\n"),
            ".agents/skills/garlic-ftp-deploy/SKILL.md": textwrap.dedent("""
                ---
                name: garlic-ftp-deploy
                description: Safely test, dry-run, and upload console apps (.xex, .pkg, .elf, .xbe, .wuhb, .nro) over private-LAN 1-stream FTP across Xbox 360, PS3, PS4, PS5, PS2, Original Xbox, Wii U, and Switch with clear plain-English install steps.
                ---
                # Garlic Console FTP Deploy Skill
                1. Show plain-English console setup & FTP steps:
                   `python3 -I garlic_run.py garlic_suite.gui.ftp_and_builder_gui --plain <console>`
                2. Test FTP connection & folder listing:
                   `python3 -I garlic_run.py garlic_suite.oracles.ftp_client_manager --console <console> --host <lan-ip> --test`
                3. Run dry-run pre-flight check (checks magic bytes, SHA-256, RFC 1918 LAN, E71/NAND blocks):
                   `python3 -I garlic_run.py garlic_suite.oracles.ftp_client_manager --console <console> --host <lan-ip> --file <artifact>`
                4. Only after explicit user confirmation, pass `--execute` to push via 1-stream FTP and print the exact on-console install steps.
            """).lstrip("\n"),
            ".agents/skills/garlic-console-builder/SKILL.md": textwrap.dedent("""
                ---
                name: garlic-console-builder
                description: Detect toolchains, build portable PC/console oracle apps, audit Xbox 360 BadUpdate 1.3 / ABadAvatar + XeUnshackle v1.03 FAT32 USB sticks, and output plain-English app instructions.
                ---
                # Garlic Console App Builder Skill
                1. Show plain-English toolchain readiness: `python3 -I garlic_run.py garlic_suite.gui.ftp_and_builder_gui --toolchains`
                2. Show plain-English build + FTP + install guide: `python3 -I garlic_run.py garlic_suite.gui.ftp_and_builder_gui --plain <target>`
                3. Audit an Xbox 360 FAT32 USB stick before booting: `python3 -I garlic_run.py garlic_suite.oracles.remote_deploy --audit-x360-usb <mount_path>`
                4. Build & self-test portable <4 MB C11 host PC oracle: `python3 -I garlic_run.py garlic_suite.oracles.console_app_builder --build-host`
            """).lstrip("\n"),
            ".agents/skills/garlic-offline-workflow/SKILL.md": textwrap.dedent("""
                ---
                name: garlic-offline-workflow
                description: Run the generic 5-stage checkpointed offline auto-handoff workflow across Laptop + PS4 Garlic-LLM + PS3 while holding offline Xbox 360 checks safely as Not assessed.
                ---
                # Garlic Offline Auto-Workflow Skill
                1. Check fleet status, laptop GPU/iGPU/RAM limits, and global MCP collisions:
                   `python3 -I garlic_run.py garlic_suite.ops.setup_and_builder_wizard --doctor`
                2. Run offline workflow on any local project folder:
                   `python3 -I garlic_run.py garlic_suite.ops.offline_workflow --project <dir> --name <project> --preset xbox360_rexglue_ppc`
                3. Never cross-substitute PS3 64-bit for offline Xbox 360 32-bit carry/VMX128 checks.
            """).lstrip("\n"),
            ".agents/workflows/ftp-deploy.md": textwrap.dedent("""
                ---
                description: Guided beginner-safe console FTP upload (dry-run preview first, explicit confirmation before live push)
                ---
                1. Check killswitch: `python3 -I garlic_run.py garlic_suite.core.killswitch status`
                2. Ask the user for their target console (`x360`, `ps3`, `ps4`, `ps5`, `ps2`, `xbox`, `wiiu`, `switch`), private LAN IP, and local file path.
                3. Print the plain-English console guide via `garlic_suite.gui.ftp_and_builder_gui --plain <console>`.
                4. Run `ftp_client_manager --console <console> --host <ip> --file <file>` (dry-run preview).
                5. Wait for explicit user approval before running with `--execute`.
            """).lstrip("\n"),
            ".agents/workflows/build-console-app.md": textwrap.dedent("""
                ---
                description: Check local toolchains, build host PC oracle or console app, and display step-by-step on-console install steps
                ---
                1. Run `python3 -I garlic_run.py garlic_suite.gui.ftp_and_builder_gui --toolchains`.
                2. For host PC oracle builds, run `python3 -I garlic_run.py garlic_suite.oracles.console_app_builder --build-host`.
                3. For console targets, display `python3 -I garlic_run.py garlic_suite.gui.ftp_and_builder_gui --plain <target>` and follow the binary magic/header verification rule before any FTP push.
            """).lstrip("\n"),
            ".agents/workflows/build-badavatar-usb.md": textwrap.dedent("""
                ---
                description: Stage Xbox 360 ABadAvatar v1.3-beta + XeUnshackle v1.03 (or any console files) directly to a user-chosen USB or folder path
                ---
                1. Ask the user for their destination directory/USB path (e.g. `/media/user/USB360`, `E:\\`, or `~/Desktop/x360_usb_ready`).
                2. Run dry-run preview first: `python3 -I garlic_run.py garlic_suite.oracles.badavatar_usb_builder --dest "<path>" --auto-download --create-dir` (or `--source "<local_zips_dir>"`).
                3. Only after user confirmation, add `--execute` to write with os.fsync + SHA-256 read-back verification.
                4. For placing individual console files (.pkg/.elf/.xex/.xbe) onto any USB/folder path, use `--dest "<path>" --place-file "<file>" [--subdir "<sub_dir>"] --execute`.
            """).lstrip("\n"),
            ".agents/workflows/offline-decomp-run.md": textwrap.dedent("""
                ---
                description: Start a checkpointed offline multi-machine decompilation workflow (Laptop + PS4 Garlic-LLM + PS3)
                ---
                1. Run `python3 -I garlic_run.py garlic_suite.ops.setup_and_builder_wizard --doctor`.
                2. Run `python3 -I garlic_run.py garlic_suite.ops.offline_workflow --project <folder> --name <name> --preset xbox360_rexglue_ppc`.
                3. Confirm offline Xbox 360 checks are held as `Not assessed` and summarize the generated Markdown handover file.
            """).lstrip("\n"),
        }

        mcp_check = self.check_global_mcp_collision()
        if dry_run:
            return {"ok": True, "dry_run": True, "target_dir": str(dest), "would_write": sorted(files.keys()), "global_mcp_check": mcp_check}

        written = []
        for rel, body in files.items():
            fp = dest / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            tmp = fp.with_suffix(fp.suffix + ".tmp")
            tmp.write_text(body, encoding="utf-8")
            os.replace(tmp, fp)
            written.append(str(fp))
        return {"ok": True, "dry_run": False, "target_dir": str(dest), "written_count": len(written), "written": written, "global_mcp_check": mcp_check}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Garlic Unified Setup, Builder & Anti-Gravity Workspace Bootstrapper.")
    parser.add_argument("--doctor", action="store_true", help="Run zero-knowledge system/toolchain/GPU/MCP/FTP diagnostics")
    parser.add_argument("--bootstrap-antigravity", default="", help="Target workspace folder for .agents/ rules, skills, workflows & MCP config")
    parser.add_argument("--execute", action="store_true", help="Write Anti-Gravity files (default is safe dry-run)")
    parser.add_argument("--console-guide", default="", help="Show combined Build + FTP Client + App Setup instructions for a console")
    args = parser.parse_args(argv)
    wiz = SetupAndBuilderWizard()
    if args.bootstrap_antigravity:
        print(json.dumps(wiz.bootstrap_antigravity_workspace(args.bootstrap_antigravity, dry_run=not args.execute), indent=2))
        return 0
    if args.console_guide:
        print(json.dumps(wiz.builder.get_full_instructions(args.console_guide), indent=2))
        return 0
    print(json.dumps(wiz.doctor(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
