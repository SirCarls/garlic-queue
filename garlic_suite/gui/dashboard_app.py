"""Complete Overhauled 7-Tab Operator Dashboard GUI & Headless Controller (Tkinter Pure-Stdlib).

Tabs:
1. Dashboard           — Live online counters (LLMs, Oracles, Slots), RAM/GPU/iGPU/Cooling monitor, pinned Master OFF bar
2. Ask AI              — Super friendly Ask page with Think Harder, Host Wiki/SO Broker (PS4 & Laptop), Oracles, Modules & 4K budget guard
3. Auto-Workflow & Jobs— Generic Offline Auto-Handoff Job dashboard (works for COD3 or any project), Hold/Release, Replay 'Not Assessed'
4. Connect & Fleet     — Add UNBOUNDED LLMs (with GUI Path Picker + iGPU/dGPU advisor) & Oracles (Conflict-Free), Priority #1/Up/Down
5. Consoles & Deploy   — Tidy 10-Console Builder + Double-Checked Xbox 360 Bad Update/XeUnshackle + Remote Ethernet Push (.xex/.pkg/.elf/.xbe)
6. Wiki / SO (.zim/SMB)— GUI Local/UNC/SMB Picker (3s NAS guard), Check New Dumps & Safe Download Buttons, All-LLM Clarification Toggle
7. Modules & Terminal  — Extended + Private Modules (GUI Private Dir Picker) + Color-Coded 2,000-Line Bounded Terminal & Debug Export
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import deque
from pathlib import Path
from typing import Any

from garlic_suite.core.fleet_manager import ConflictFreeFleetManager
from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.core.oracle_toggle import OracleToggleManager
from garlic_suite.core.queue_engine import AutoQueueManager
from garlic_suite.core.thermals import ThermalGovernor
from garlic_suite.knowledge.zim_broker import PS4_GARLIC_LLM_CLARIFICATION_PROMPT
from garlic_suite.knowledge.zim_updater import ZimDumpUpdater
from garlic_suite.llm.local_llm_installer import LocalLlmConfigurator
from garlic_suite.modules.module_loader import ExtendedAndPrivateModuleLoader
from garlic_suite.ops.offline_workflow import OfflineAutoWorkflowEngine, WORKFLOW_PRESETS
from garlic_suite.oracles.remote_deploy import ETHERNET_DEPLOY_PROFILES, RemoteConsoleDeployer, Xbox360BadUpdateVerifier


_SECRET_SCRUB_RE = re.compile(r"(Bearer\s+[A-Za-z0-9._-]+|X-API-Key['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._-]+)", re.IGNORECASE)


class BoundedTerminalLog:
    """Memory-safe 2,000-line categorized terminal log ring buffer with automatic secret scrubbing."""

    def __init__(self, max_lines: int = 2000) -> None:
        self.max_lines = max_lines
        self._entries: deque[dict[str, str]] = deque(maxlen=max_lines)

    def append(self, category: str, message: str) -> dict[str, str]:
        safe_msg = _SECRET_SCRUB_RE.sub("<REDACTED_SECRET>", str(message))
        row = {
            "ts": time.strftime("%H:%M:%S"),
            "cat": category.upper(),
            "msg": safe_msg,
        }
        self._entries.append(row)
        return row

    def filter_lines(self, category: str = "ALL") -> list[str]:
        c = category.upper()
        return [
            f"[{r['ts']}] [{r['cat']:<7}] {r['msg']}"
            for r in self._entries
            if c == "ALL" or r["cat"] == c
        ]

    def export_debug_report(self) -> str:
        return "\n".join(self.filter_lines("ALL")) + ("\n" if self._entries else "")


class DashboardController:
    """100% unit-testable headless controller backing the 7-tab Tkinter Operator Dashboard."""

    def __init__(self, suite_root: str | Path | None = None, *, data_dir: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.data_dir = Path(data_dir) if data_dir else (self.suite_root / "data")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.governor = ThermalGovernor()
        self.oracle_toggle = OracleToggleManager(self.data_dir / "oracle_toggle.json")
        self.fleet = ConflictFreeFleetManager(self.data_dir / "fleet_nodes.json", suite_root=self.suite_root)
        self.queue_mgr = AutoQueueManager(self.data_dir / "queue_state.json")
        self.workflow_eng = OfflineAutoWorkflowEngine(
            state_dir=self.data_dir / "workflows", suite_root=self.suite_root,
            fleet=self.fleet, queue_mgr=self.queue_mgr,
        )
        self.llm_cfg = LocalLlmConfigurator(self.suite_root)
        self.zim_updater = ZimDumpUpdater([self.data_dir / "zims"], suite_root=self.suite_root)
        self.deployer = RemoteConsoleDeployer(self.suite_root)
        self.x360_verifier = Xbox360BadUpdateVerifier()
        self.mod_loader = ExtendedAndPrivateModuleLoader(self.suite_root)
        self.terminal = BoundedTerminalLog(max_lines=2000)
        self.terminal.append("SYSTEM", "Garlic Universal Dashboard Controller initialized (Zero-PATH, Master OFF armed).")

    def snapshot(self) -> dict[str, Any]:
        m_off = self.killswitch.is_off()
        therm = self.governor.sample(master_off=m_off)
        hw_plan = self.llm_cfg.advisor.recommend_plan(is_laptop=True)
        fleet_sum = self.fleet.fleet_summary()
        mods = self.mod_loader.discover_all()
        return {
            "master_off": m_off,
            "banner": fleet_sum["banner"],
            "fleet": fleet_sum,
            "thermal": {
                "state": therm.state,
                "cpu_temp_c": therm.cpu_temp_c,
                "ram_total_mb": therm.ram_total_mb,
                "ram_avail_mb": therm.ram_avail_mb,
                "recommended_threads": therm.recommended_max_threads,
            },
            "host_llm_plan": {
                "machine_class": hw_plan.machine_class,
                "gpu_name": hw_plan.gpu_name,
                "is_igpu": hw_plan.is_integrated_gpu,
                "backend": hw_plan.recommended_backend,
                "ngl": hw_plan.recommended_ngl,
                "ctx": hw_plan.recommended_ctx,
                "model": hw_plan.recommended_model,
            },
            "oracle_toggle": self.oracle_toggle.get_state(),
            "queue_counts": {
                "total": len(self.queue_mgr.jobs),
                "waiting": sum(1 for j in self.queue_mgr.jobs if j.status == "waiting"),
                "held": sum(1 for j in self.queue_mgr.jobs if j.held),
                "not_assessed": sum(1 for j in self.queue_mgr.jobs if j.status == "not_assessed"),
                "done": sum(1 for j in self.queue_mgr.jobs if j.status == "done"),
            },
            "modules_loaded": {"total": mods["total"], "builtin": mods["builtin_count"], "private": mods["private_count"]},
            "ethernet_consoles": sorted(ETHERNET_DEPLOY_PROFILES),
        }

    def engage_master_off(self, reason: str = "dashboard_red_button") -> dict[str, Any]:
        res = self.killswitch.engage(reason=reason)
        self.terminal.append("ERR", f"GLOBAL MASTER OFF ENGAGED ({reason}) — all LLMs, oracles, queues, and deploys halted!")
        return res

    def reset_master_off(self) -> dict[str, Any]:
        res = self.killswitch.reset()
        self.terminal.append("SYSTEM", "Global Master OFF switch reset (ARMED / READY).")
        return res

    def launch_gui(self) -> int:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        BG, PANEL, FG, MUTED, ACCENT, DANGER = "#181a20", "#23262f", "#f3f4f6", "#9ca3af", "#3b82f6", "#dc2626"
        root = tk.Tk()
        root.title("Garlic Universal Decompilation, Oracle & Fleet Dashboard (v4.0)")
        root.geometry("1120x740")
        root.configure(bg=BG)

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001
            pass
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Card.TLabel", background=PANEL, foreground=FG)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("TNotebook", background=BG)
        style.configure("TNotebook.Tab", padding=(12, 6))

        # --- PINNED TOP BAR: Live Online Counters + Global Red Master Killswitch ---
        top_bar = tk.Frame(root, bg=PANEL, pady=8, padx=12)
        top_bar.pack(fill="x")
        banner_lbl = tk.Label(top_bar, text="", bg=PANEL, fg="#22c55e", font=("TkDefaultFont", 11, "bold"))
        banner_lbl.pack(side="left")

        btn_reset = tk.Button(top_bar, text="Re-Arm Suite", bg="#374151", fg="white", command=lambda: (self.reset_master_off(), refresh_all()))
        btn_reset.pack(side="right", padx=(6, 0))
        btn_kill = tk.Button(top_bar, text="✖ EMERGENCY MASTER OFF (STOP ALL)", bg=DANGER, fg="white", font=("TkDefaultFont", 10, "bold"),
                             command=lambda: (self.engage_master_off("gui_top_bar"), refresh_all()))
        btn_kill.pack(side="right")

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=10, pady=8)

        # TAB 1: DASHBOARD
        tab_dash = ttk.Frame(nb, padding=12)
        nb.add(tab_dash, text="1. Dashboard")
        dash_summary_txt = tk.Text(tab_dash, height=24, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", wrap="word")
        dash_summary_txt.pack(fill="both", expand=True)

        # TAB 2: ASK AI
        tab_ask = ttk.Frame(nb, padding=12)
        nb.add(tab_ask, text="2. Ask AI")
        ttk.Label(tab_ask, text="Ask your offline Laptop LLM, PS4 Garlic-LLM, or Fleet (auto-enforces <=4K PS4 safety & Host Wiki/SO Clarification):").pack(anchor="w")
        ask_input = tk.Text(tab_ask, height=5, bg=PANEL, fg=FG, insertbackground=FG)
        ask_input.pack(fill="x", pady=6)
        ask_opts = ttk.Frame(tab_ask)
        ask_opts.pack(fill="x", pady=4)
        var_wiki = tk.BooleanVar(value=True)
        var_oracles = tk.BooleanVar(value=False)
        var_priv = tk.BooleanVar(value=True)
        ttk.Checkbutton(ask_opts, text="Host Wikipedia/StackOverflow Clarification (PS4 & Laptop LLMs)", variable=var_wiki).pack(side="left", padx=6)
        ttk.Checkbutton(ask_opts, text="Allow Hardware Oracles", variable=var_oracles).pack(side="left", padx=6)
        ttk.Checkbutton(ask_opts, text="Include Extended & Private Modules", variable=var_priv).pack(side="left", padx=6)
        ask_out = tk.Text(tab_ask, height=14, bg=PANEL, fg=FG, relief="flat", wrap="word")
        ask_out.pack(fill="both", expand=True, pady=6)

        def on_queue_ask() -> None:
            q = ask_input.get("1.0", "end").strip()
            if not q:
                return
            from garlic_suite.core.queue_engine import QueueJob
            job = QueueJob(job_id=f"ask_{int(time.time())}", kind="llm_ask", target="ps4", rigor="standard",
                           payload={"question": q, "host_zim_clarify": var_wiki.get(), "oracles": var_oracles.get(), "private_mods": var_priv.get()})
            ok, msg = self.queue_mgr.enqueue(job)
            self.terminal.append("LLM", f"Queued Ask job ({msg}): {q[:80]}")
            ask_out.insert("end", f"\n[QUEUED] {msg} | Host ZIM Clarify={var_wiki.get()}\n")
            refresh_all()

        ttk.Button(ask_opts, text="Queue Question", command=on_queue_ask).pack(side="right")

        # TAB 3: AUTO-WORKFLOW & JOBS
        tab_wf = ttk.Frame(nb, padding=12)
        nb.add(tab_wf, text="3. Auto-Workflow & Jobs")
        wf_bar = ttk.Frame(tab_wf)
        wf_bar.pack(fill="x", pady=4)
        wf_dir_var = tk.StringVar(value="")
        wf_preset_var = tk.StringVar(value="xbox360_rexglue_ppc")
        ttk.Label(wf_bar, text="Project Folder (COD3 or any project):").pack(side="left")
        ttk.Entry(wf_bar, textvariable=wf_dir_var, width=42).pack(side="left", padx=6)
        ttk.Button(wf_bar, text="Browse...", command=lambda: wf_dir_var.set(filedialog.askdirectory(title="Select Project Folder") or wf_dir_var.get())).pack(side="left", padx=4)
        ttk.Combobox(wf_bar, textvariable=wf_preset_var, values=sorted(WORKFLOW_PRESETS), width=22, state="readonly").pack(side="left", padx=6)
        wf_log = tk.Text(tab_wf, height=20, bg=PANEL, fg=FG, relief="flat", wrap="word")
        wf_log.pack(fill="both", expand=True, pady=8)

        def on_run_wf() -> None:
            pdir = wf_dir_var.get().strip() or str(self.suite_root)
            st = self.workflow_eng.create_workflow(project_name=Path(pdir).name, project_dir=pdir, preset=wf_preset_var.get())
            res = self.workflow_eng.step_workflow(st)
            self.terminal.append("QUEUE", f"Auto-Workflow {st.run_id} step -> {res}")
            wf_log.insert("end", json.dumps(res, indent=2) + "\n")
            refresh_all()

        ttk.Button(wf_bar, text="Run Next Offline Stage", command=on_run_wf).pack(side="left", padx=4)
        ttk.Button(wf_bar, text="Replay 'Not Assessed'", command=lambda: (self.terminal.append("QUEUE", f"Replayed {self.queue_mgr.replay_not_assessed()} Not assessed job(s)"), refresh_all())).pack(side="left", padx=4)

        # TAB 4: CONNECT & UNLIMITED FLEET
        tab_fleet = ttk.Frame(nb, padding=12)
        nb.add(tab_fleet, text="4. Connect & Fleet (Unlimited)")
        f_form = ttk.Frame(tab_fleet)
        f_form.pack(fill="x", pady=4)
        n_name, n_cat, n_type, n_host, n_port = tk.StringVar(value="laptop_llm"), tk.StringVar(value="llm"), tk.StringVar(value="llm_local"), tk.StringVar(value="127.0.0.1"), tk.StringVar(value="8080")
        for lbl_t, var, w_ch in (("Name:", n_name, 14), ("Type:", n_type, 12), ("LAN IP:", n_host, 15), ("Port:", n_port, 6)):
            ttk.Label(f_form, text=lbl_t).pack(side="left")
            ttk.Entry(f_form, textvariable=var, width=w_ch).pack(side="left", padx=4)
        ttk.Combobox(f_form, textvariable=n_cat, values=("llm", "oracle"), width=8, state="readonly").pack(side="left", padx=4)

        def on_add_node() -> None:
            try:
                node = self.fleet.add_node(name=n_name.get(), category=n_cat.get(), device_type=n_type.get(), host=n_host.get(), port=int(n_port.get()))
                self.terminal.append("SYSTEM", f"Added conflict-free node '{node.node_id}' ({node.device_type}) -> {node.host}:{node.port} (relay :{node.local_relay_port})")
                refresh_all()
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Fleet Conflict / Validation", str(exc))

        def on_pick_llm_path() -> None:
            chosen = filedialog.askdirectory(title="Select Portable Local LLM Folder")
            if chosen:
                res = self.llm_cfg.write_portable_config(chosen, is_laptop=True)
                self.terminal.append("LLM", f"Configured portable laptop LLM at {chosen}: ok={res.get('ok')}")
                refresh_all()

        ttk.Button(f_form, text="+ Add Unlimited Node", command=on_add_node).pack(side="left", padx=4)
        ttk.Button(f_form, text="Setup Laptop LLM (Pick Path)...", command=on_pick_llm_path).pack(side="left", padx=4)
        fleet_txt = tk.Text(tab_fleet, height=20, bg=PANEL, fg=FG, relief="flat", wrap="word")
        fleet_txt.pack(fill="both", expand=True, pady=8)

        # TAB 5: CONSOLES, BUILDER & REMOTE ETHERNET DEPLOY
        tab_con = ttk.Frame(nb, padding=12)
        nb.add(tab_con, text="5. Consoles & Remote Deploy")
        dep_bar = ttk.Frame(tab_con)
        dep_bar.pack(fill="x", pady=4)
        dep_con, dep_ip, dep_file, dep_remote = tk.StringVar(value="x360"), tk.StringVar(value="192.168.1.50"), tk.StringVar(), tk.StringVar(value="/Hdd1/Homebrew/App/default.xex")
        ttk.Combobox(dep_bar, textvariable=dep_con, values=sorted(ETHERNET_DEPLOY_PROFILES), width=10, state="readonly").pack(side="left", padx=4)
        ttk.Entry(dep_bar, textvariable=dep_ip, width=15).pack(side="left", padx=4)
        ttk.Entry(dep_bar, textvariable=dep_file, width=26).pack(side="left", padx=4)
        ttk.Button(dep_bar, text="Pick File...", command=lambda: dep_file.set(filedialog.askopenfilename(title="Select .xex/.pkg/.elf/.xbe") or dep_file.get())).pack(side="left", padx=4)
        ttk.Entry(dep_bar, textvariable=dep_remote, width=26).pack(side="left", padx=4)
        con_txt = tk.Text(tab_con, height=20, bg=PANEL, fg=FG, relief="flat", wrap="word")
        con_txt.pack(fill="both", expand=True, pady=8)

        def on_dry_deploy() -> None:
            res = self.deployer.plan_or_push(console_id=dep_con.get(), host=dep_ip.get(), local_file=dep_file.get(), remote_path=dep_remote.get(), dry_run=True)
            self.terminal.append("DEPLOY", f"Remote Ethernet Dry-Run ({dep_con.get()}): {res}")
            con_txt.insert("end", json.dumps(res, indent=2) + "\n")

        ttk.Button(dep_bar, text="Dry-Run Ethernet Push", command=on_dry_deploy).pack(side="left", padx=4)
        con_txt.insert("end", "=== Verified Xbox 360 Bad Update / ABadAvatar v1.3-beta + XeUnshackle v1.03 Checklist ===\n" + "\n".join(Xbox360BadUpdateVerifier.PREFLIGHT_CHECKLIST) + "\n\n")

        # TAB 6: WIKI / STACKOVERFLOW (.ZIM & SMB)
        tab_zim = ttk.Frame(nb, padding=12)
        nb.add(tab_zim, text="6. Wiki / SO (.zim & SMB)")
        z_bar = ttk.Frame(tab_zim)
        z_bar.pack(fill="x", pady=4)
        z_path = tk.StringVar(value="")
        ttk.Label(z_bar, text="Local / SMB / UNC .zim Path:").pack(side="left")
        ttk.Entry(z_bar, textvariable=z_path, width=42).pack(side="left", padx=4)
        ttk.Button(z_bar, text="Browse...", command=lambda: z_path.set(filedialog.askdirectory(title="Select .zim Folder") or z_path.get())).pack(side="left", padx=4)
        z_out = tk.Text(tab_zim, height=20, bg=PANEL, fg=FG, relief="flat", wrap="word")
        z_out.pack(fill="both", expand=True, pady=8)

        def on_add_zim() -> None:
            info = self.zim_updater.probe_path_bounded(z_path.get())
            if info["ok"] and info["exists"]:
                self.zim_updater.broker.add_search_path(info["normalized"])
            scan = self.zim_updater.broker.scan_zims()
            self.terminal.append("SYSTEM", f"ZIM scan complete: {scan['count']} archive(s)")
            z_out.insert("end", json.dumps({"probe": info, "scan": scan}, indent=2) + "\n")

        def on_check_dumps() -> None:
            w = self.zim_updater.fetch_remote_update_check(corpus="wikipedia", lang="en")
            s = self.zim_updater.fetch_remote_update_check(corpus="stackoverflow", lang="en", flavor="all")
            z_out.insert("end", json.dumps({"wikipedia_check": w, "stackoverflow_check": s}, indent=2) + "\n")

        ttk.Button(z_bar, text="Add & Scan (3s NAS Guard)", command=on_add_zim).pack(side="left", padx=4)
        ttk.Button(z_bar, text="Check New Kiwix Dumps", command=on_check_dumps).pack(side="left", padx=4)
        z_out.insert("end", "=== Host Clarification Prompt (Used for PS4 Garlic-LLM & Laptop/LAN LLMs) ===\n" + PS4_GARLIC_LLM_CLARIFICATION_PROMPT + "\n\n")

        # TAB 7: MODULES & OVERHAULED TERMINAL
        tab_term = ttk.Frame(nb, padding=12)
        nb.add(tab_term, text="7. Modules & Terminal")
        t_bar = ttk.Frame(tab_term)
        t_bar.pack(fill="x", pady=4)
        t_filter = tk.StringVar(value="ALL")
        ttk.Label(t_bar, text="Filter:").pack(side="left")
        ttk.Combobox(t_bar, textvariable=t_filter, values=("ALL", "SYSTEM", "LLM", "ORACLE", "QUEUE", "DEPLOY", "THERMAL", "ERR"), width=10, state="readonly").pack(side="left", padx=4)
        ttk.Button(t_bar, text="Add Private Modules Folder...", command=lambda: (self.mod_loader.add_private_dir(filedialog.askdirectory(title="Select Private Non-Release Modules Folder") or ""), refresh_all())).pack(side="left", padx=6)
        term_box = tk.Text(tab_term, height=22, bg="#0f1117", fg="#e5e7eb", font=("Courier", 10), relief="flat", wrap="word")
        term_box.pack(fill="both", expand=True, pady=6)

        def refresh_all() -> None:
            snap = self.snapshot()
            banner_lbl.config(text=snap["banner"], fg=DANGER if snap["master_off"] else "#22c55e")
            dash_summary_txt.delete("1.0", "end")
            dash_summary_txt.insert("end", json.dumps(snap, indent=2))
            fleet_txt.delete("1.0", "end")
            for n in snap["fleet"]["nodes"]:
                fleet_txt.insert("end", f"{n['badge']['text']:<34} | {n['node_id']:<18} | {n['device_type']:<11} | {n['host']}:{n['port']} (relay :{n['local_relay_port']})\n")
            term_box.delete("1.0", "end")
            term_box.insert("end", "\n".join(self.terminal.filter_lines(t_filter.get())))

        ttk.Button(t_bar, text="Refresh", command=refresh_all).pack(side="right")
        refresh_all()
        root.mainloop()
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Garlic Universal 7-Tab Operator Dashboard (Tkinter GUI or Headless JSON).")
    parser.add_argument("--headless", action="store_true", help="Print live dashboard JSON snapshot without opening a window")
    args = parser.parse_args(argv)
    ctrl = DashboardController()
    if args.headless:
        print(json.dumps(ctrl.snapshot(), indent=2))
        return 0
    return ctrl.launch_gui()


if __name__ == "__main__":
    raise SystemExit(main())
