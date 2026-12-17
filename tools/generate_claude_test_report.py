#!/usr/bin/env python3
"""Generate a clean Markdown test & kernel-verification report ready to hand to Claude.

Runs deterministic build & kernel/oracle/FTP test suites (zero live hardware required;
offline hardware stays stamped 'Not assessed') and optionally summarizes a special
deployment (e.g. CoD3's `dev/agents/garlic-queue-app` + `console-oracles` + `memory-360`).

Usage:
    python3 tools/generate_claude_test_report.py --out CLAUDE-KERNEL-TEST-RESULTS.md \
        --special-deploy "/path/to/your/project/dev/agents/garlic-queue-app"
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SUITES = (
    ("Build & Syntax Verification", [sys.executable, "tools/check_build.py"]),
    ("Kernel Helpers, PS4 Oracle Sync & X360 Trap Hook", [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_kernel_console_and_claude_handoff.py", "-v"]),
    ("Aurora Delivery & Drop-in Oracle Modules", [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_aurora_and_dropins.py", "-v"]),
    ("Xbox 360 Ordinals & XEX2 Inspection", [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_x360_ordinals.py", "-v"]),
    ("PS3 SPU, FTP Hardening & Low-Usage Routing", [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_ps3_cod3_decomp_and_routing.py", "-v"]),
    ("Oracle Sweep Masks", [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_oracle_sweep_masks.py", "-v"]),
)


def _run_suite(cmd: list[str], cwd: Path) -> tuple[bool, str]:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=120)
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode == 0, out


def build_report(*, special_deploy: Path | None = None) -> tuple[bool, str]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    all_ok = True
    sections: list[str] = [
        "# Garlic-Queue Kernel & Console Oracle Test Results (Claude Handoff)",
        "",
        f"- **Generated:** `{now}`",
        f"- **Suite Root:** `{ROOT}`",
        "- **Live Hardware Status:** `Not assessed` (run `garlic-queue oracle status --on ps3|x360` when consoles are online)",
        "",
        "## 1. Deterministic Test & Build Results",
        "",
        "| Check | Outcome | Summary |",
        "|---|---|---|",
    ]
    details: list[str] = []

    for label, cmd in SUITES:
        ok, out = _run_suite(cmd, ROOT)
        all_ok &= ok
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        summary = lines[-1] if lines else ("OK" if ok else "FAILED")
        sections.append(f"| {label} | **{'PASS' if ok else 'FAIL'}** | `{summary[:110]}` |")
        details.append(f"### {label}\n```text\n{out[-1800:]}\n```\n")

    if special_deploy is not None:
        sp = special_deploy.expanduser().resolve()
        agents_dir = sp.parent
        sections.extend([
            "",
            "## 2. Special Deployment Snapshot",
            "",
            f"- **App Folder:** `{sp}` (`exists={sp.is_dir()}`)",
            f"- **Console Oracles Folder:** `{agents_dir / 'console-oracles'}` (`exists={(agents_dir / 'console-oracles').is_dir()}`)",
            f"- **Memory-360 Folder:** `{agents_dir / 'memory-360'}` (`exists={(agents_dir / 'memory-360').is_dir()}`)",
            f"- **Top Launcher:** `{agents_dir.parent.parent / 'garlic-queue.sh'}` (`exists={(agents_dir.parent.parent / 'garlic-queue.sh').is_file()}`)",
        ])
        garlic_sh = sp / "garlic.sh"
        if garlic_sh.is_file():
            q_ok, q_out = _run_suite(["sh", str(garlic_sh), "list", "--all"], sp)
            sections.append(f"- **Queue Snapshot (`garlic.sh list --all`, ok={q_ok}):**")
            sections.append(f"```text\n{q_out[-1600:]}\n```")

    sections.extend(["", "## 3. Detailed Suite Logs", ""])
    sections.extend(details)
    return all_ok, "\n".join(sections).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Claude-ready kernel/oracle Markdown test results.")
    parser.add_argument("--out", default="", help="Output .md path (prints to stdout if omitted)")
    parser.add_argument("--special-deploy", default="", help="Optional path to active special deployment garlic-queue-app")
    args = parser.parse_args(argv)
    sp = Path(args.special_deploy) if args.special_deploy else None
    ok, md = build_report(special_deploy=sp)
    if args.out:
        out_p = Path(args.out).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"WROTE {out_p} (all_ok={ok})")
    else:
        print(md)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
