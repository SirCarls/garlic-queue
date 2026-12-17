"""Zero-Knowledge Plain-English Interactive Terminal Setup, FTP & Anti-Gravity Wizard."""
from __future__ import annotations

import argparse
from pathlib import Path

from garlic_suite.gui.ftp_and_builder_gui import FRIENDLY_CONSOLE_LABELS, FriendlyFtpBuilderPresenter
from garlic_suite.ops.setup_and_builder_wizard import SetupAndBuilderWizard


def render_friendly_doctor_report(suite_root: str | Path | None = None) -> str:
    wiz = SetupAndBuilderWizard(suite_root)
    doc = wiz.doctor()
    llm = doc["laptop_llm_recommendation"]
    mcp = doc["global_mcp_check"]
    lines = [
        "======================================================================",
        "  GARLIC SUITE — FRIENDLY SYSTEM & ANTI-GRAVITY CHECKUP",
        "======================================================================",
        f"  Emergency Master OFF : {'✖ ACTIVE (Halted)' if doc['master_off'] else '● OFF (Suite Ready)'}",
        f"  RAM Headroom         : {doc['ram_avail_mb']} MB free / {doc['ram_total_mb']} MB total ({doc['thermal_state']})",
        f"  Laptop/PC GPU Plan   : {llm['gpu_name']} -> backend={llm['backend']}, layers={llm['ngl']}, ctx={llm['ctx']}",
        f"  Recommended Model    : {llm['model']}",
        f"  FTP Consoles Ready   : {', '.join(doc['ftp_consoles_supported'])} (all 8 Ethernet consoles)",
        f"  Anti-Gravity Modules : {doc['antigravity_module_count']} ready modules",
        f"  Global MCP Check     : {mcp['advice']}",
    ]
    if llm["warnings"]:
        lines.append("  Safety Notes         :")
        for w in llm["warnings"]:
            lines.append(f"    * {w}")
    return "\n".join(lines) + "\n"


def run_interactive_menu() -> int:
    pres = FriendlyFtpBuilderPresenter()
    while True:
        print("\n=== Garlic Easy Setup, Console FTP & Anti-Gravity Menu ===")
        print("  1) Run Friendly System & Anti-Gravity Checkup")
        print("  2) Read Step-by-Step Console Setup, FTP & App Install Guide")
        print("  3) Check Local App Builder Toolchains")
        print("  4) Setup / Mirror Anti-Gravity Rules, Skills & Workflows into a Folder")
        print("  5) Open Visual FTP Client & App Builder Window (GUI)")
        print("  6) Quit")
        choice = input("Pick a number [1-6]: ").strip()
        if choice == "1":
            print(render_friendly_doctor_report())
        elif choice == "2":
            print("Consoles:", ", ".join(FRIENDLY_CONSOLE_LABELS.keys()))
            cid = input("Enter console ID (e.g. ps4, ps3, x360, ps2, ps5, xbox, wiiu, switch, pc_oracle_c11): ").strip().lower()
            try:
                print(pres.render_plain_guide(cid))
            except ValueError as exc:
                print(f"Oops: {exc}")
        elif choice == "3":
            print(pres.render_toolchain_summary())
        elif choice == "4":
            folder = input("Target workspace folder (leave blank for current suite folder): ").strip() or str(pres.suite_root)
            res = pres.wizard.bootstrap_antigravity_workspace(folder, dry_run=False)
            print(f"✓ Done! Staged {res['written_count']} Anti-Gravity files in {res['target_dir']}.")
            print(f"  Global MCP note: {res['global_mcp_check']['advice']}")
        elif choice == "5":
            return pres.launch_tk()
        elif choice in ("6", "q", "quit", "exit"):
            return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plain-English Setup, Console FTP & Anti-Gravity Wizard.")
    parser.add_argument("--check", action="store_true", help="Print friendly plain-English system checkup and exit")
    args = parser.parse_args(argv)
    if args.check:
        print(render_friendly_doctor_report())
        return 0
    return run_interactive_menu()


if __name__ == "__main__":
    raise SystemExit(main())
