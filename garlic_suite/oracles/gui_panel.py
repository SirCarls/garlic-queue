"""Zero-Knowledge Control Panel with Prominent Red Master OFF Switch (Tkinter GUI + Headless CLI)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.oracle_toggle import OracleToggleManager
from garlic_suite.core.thermals import ThermalGovernor


class SuiteControlPanelModel:
    """Testable headless state controller backing the Tkinter Master OFF & Thermal Dashboard."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.governor = ThermalGovernor()
        self.oracle_toggle = OracleToggleManager(self.suite_root / "data" / "oracle_toggle.json")

    def status(self) -> dict[str, Any]:
        snap = self.governor.sample(master_off=self.killswitch.is_off())
        return {
            "master_off": self.killswitch.is_off(),
            "oracle_toggle": self.oracle_toggle.get_state(),
            "thermal_state": snap.state,
            "cpu_temp_c": snap.cpu_temp_c,
            "ram_avail_mb": snap.ram_avail_mb,
            "recommended_threads": snap.recommended_max_threads,
        }

    def launch_tk(self) -> int:
        import tkinter as tk
        root = tk.Tk()
        root.title("Garlic Universal Suite — Master Control & OFF Switch")
        root.geometry("460x260")
        lbl = tk.Label(root, text="", justify="left", font=("TkDefaultFont", 10))
        lbl.pack(padx=12, pady=10, fill="x")

        def refresh() -> None:
            st = self.status()
            lbl.config(text=(
                f"Master OFF: {'ENGAGED (HALTED)' if st['master_off'] else 'ARMED / RUNNING'}\n"
                f"Hardware Oracle Toggle: {st['oracle_toggle']['label']}\n"
                f"Thermal / RAM: {st['thermal_state']} (Free RAM: {st['ram_avail_mb']} MB, Max Threads: {st['recommended_threads']})"
            ))

        btn_off = tk.Button(root, text="EMERGENCY MASTER OFF (STOP ALL APPS)", bg="#b91c1c", fg="white",
                            font=("TkDefaultFont", 11, "bold"), command=lambda: (self.killswitch.engage("gui_red_button"), refresh()))
        btn_off.pack(padx=12, pady=6, fill="x")
        btn_on = tk.Button(root, text="Reset Master Switch (Re-Arm Suite)", command=lambda: (self.killswitch.reset(), refresh()))
        btn_on.pack(padx=12, pady=4, fill="x")
        refresh()
        root.mainloop()
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Garlic Suite Control Panel (Tkinter or Headless CLI).")
    parser.add_argument("--headless-status", action="store_true")
    parser.add_argument("--master-off", action="store_true")
    parser.add_argument("--master-on", action="store_true")
    args = parser.parse_args(argv)
    m = SuiteControlPanelModel()
    if args.master_off:
        print(json.dumps(m.killswitch.engage("cli_panel_off"), indent=2))
        return 0
    if args.master_on:
        print(json.dumps(m.killswitch.reset(), indent=2))
        return 0
    if args.headless_status:
        print(json.dumps(m.status(), indent=2))
        return 0
    return m.launch_tk()


if __name__ == "__main__":
    raise SystemExit(main())
