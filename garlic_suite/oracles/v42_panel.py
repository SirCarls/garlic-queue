#!/usr/bin/env python3
"""launch_gui.py — Zero-Knowledge Pure-Stdlib Control Panel (Tkinter GUI + Headless CLI) for Garlic Suite v42."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any


class SuiteControlPanelModel:
    """OOP state controller backing both the Tkinter GUI and headless CLI status view."""

    def __init__(self, suite_root: Path | None = None) -> None:
        """Initialize paths anchored strictly to ``suite_root`` (zero PATH/Registry state)."""
        self.root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parent.parent
        self.state_dir = self.root / ".garlic_portable" / "state"
        self.off_flag = self.state_dir / "SUITE_OFF.flag"
        self.zim_cfg = self.state_dir / "zim_paths.json"
        self.bm_dir = self.root / "garlic_queue" / "builtin_modules"

    def is_master_off(self) -> tuple[bool, str]:
        """Return ``(engaged, reason)`` for the Master OFF Switch."""
        if os.environ.get("GARLIC_SUITE_OFF", "").strip().lower() in {"1", "true", "yes", "on"}:
            return True, "GARLIC_SUITE_OFF=1"
        if self.off_flag.exists():
            return True, f"SUITE_OFF.flag ({self.off_flag})"
        return False, "ACTIVE"

    def engage_master_off(self) -> str:
        """Create ``SUITE_OFF.flag`` immediately to halt all suite apps fail-closed."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.off_flag.write_text("OFF\n", encoding="utf-8")
        return f"MASTER OFF ENGAGED ({self.off_flag})"

    def clear_master_off(self) -> str:
        """Remove ``SUITE_OFF.flag`` to re-enable suite apps."""
        if self.off_flag.exists():
            self.off_flag.unlink()
        return "MASTER OFF CLEARED (ACTIVE)"

    def list_builtin_modules(self) -> list[str]:
        """Return sorted filenames of all auto-discovered ``garlic-queue`` OOP built-in modules."""
        if not self.bm_dir.is_dir():
            return []
        return sorted(p.name for p in self.bm_dir.glob("*.py") if not p.name.startswith("_"))

    def load_zim_paths(self) -> list[str]:
        """Return user-pointed existing ``.zim`` paths (host-only; zero copy)."""
        if not self.zim_cfg.is_file():
            return []
        try:
            data = json.loads(self.zim_cfg.read_text(encoding="utf-8"))
            return [str(p) for p in data.get("zim_paths", [])]
        except (OSError, ValueError):
            return []

    def status_snapshot(self) -> dict[str, Any]:
        """Build a complete JSON status snapshot of the portable suite."""
        off, reason = self.is_master_off()
        mods = self.list_builtin_modules()
        return {
            "suite_version": "v42",
            "suite_root": str(self.root),
            "master_off": off,
            "master_off_reason": reason,
            "builtin_module_count": len(mods),
            "builtin_modules": mods,
            "configured_zim_count": len(self.load_zim_paths()),
            "cool_pc_oracle_default": "http://127.0.0.1:8083",
            "ps4_webkitty_support": "4.50-14.02 + nanoDNS (127.0.0.1)",
        }


def _launch_tk(model: SuiteControlPanelModel) -> int:
    import tkinter as tk
    from tkinter import messagebox

    win = tk.Tk()
    win.title("Garlic Decompilation & Network Oracle Suite (v42)")
    win.geometry("620x420")
    win.configure(bg="#0E131A")

    status_var = tk.StringVar()

    def _refresh() -> None:
        snap = model.status_snapshot()
        state_lbl = "STOPPED (MASTER OFF)" if snap["master_off"] else "ACTIVE (READY)"
        status_var.set(
            f"State: {state_lbl}\n"
            f"Built-in garlic-queue OOP Modules: {snap['builtin_module_count']}\n"
            f"Host-Only .ZIM Archives Linked: {snap['configured_zim_count']}\n"
            f"Cool-Mode PC Oracle Default: {snap['cool_pc_oracle_default']}\n"
            f"PS4 Exploit Matrix: {snap['ps4_webkitty_support']}"
        )

    def _stop_all() -> None:
        msg = model.engage_master_off()
        _refresh()
        messagebox.showwarning("Master OFF Switch", msg)

    def _resume_all() -> None:
        msg = model.clear_master_off()
        _refresh()
        messagebox.showinfo("Suite Active", msg)

    tk.Label(win, text="Garlic Universal Decompilation & Oracle Suite (v42)", fg="#FFFFFF", bg="#0E131A", font=("Consolas", 13, "bold")).pack(pady=10)
    tk.Button(win, text="EMERGENCY MASTER OFF (STOP ALL APPS)", command=_stop_all, bg="#C62828", fg="#FFFFFF", font=("Consolas", 12, "bold"), height=2, width=42).pack(pady=8)
    tk.Button(win, text="Re-Enable Suite (Clear SUITE_OFF.flag)", command=_resume_all, bg="#1E3A5F", fg="#FFFFFF", font=("Consolas", 10), width=42).pack(pady=4)
    tk.Label(win, textvariable=status_var, fg="#C8D6E5", bg="#161F2C", justify="left", font=("Consolas", 10), padx=14, pady=14).pack(fill="both", expand=True, padx=16, pady=12)

    _refresh()
    win.mainloop()
    return 0


def main() -> int:
    """CLI / GUI entrypoint."""
    parser = argparse.ArgumentParser(prog="launch_gui.py")
    parser.add_argument("--headless-status", action="store_true", help="Print JSON suite status without opening GUI")
    parser.add_argument("--master-off", action="store_true", help="Engage SUITE_OFF.flag immediately")
    parser.add_argument("--master-on", action="store_true", help="Clear SUITE_OFF.flag immediately")
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args()

    model = SuiteControlPanelModel(suite_root=args.root)
    if args.master_off:
        print(json.dumps({"action": "master_off", "detail": model.engage_master_off()}))
        return 0
    if args.master_on:
        print(json.dumps({"action": "master_on", "detail": model.clear_master_off()}))
        return 0
    if args.headless_status:
        print(json.dumps(model.status_snapshot(), indent=2))
        return 0
    return _launch_tk(model)


if __name__ == "__main__":
    raise SystemExit(main())
