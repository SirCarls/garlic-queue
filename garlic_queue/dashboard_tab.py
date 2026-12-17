"""Live Fleet Dashboard tab: unlimited LLMs & oracles, RAM/iGPU/thermal status, Master Killswitch, and auto-workflows."""
from __future__ import annotations

import ctypes
import gc
import queue
import sys
import threading
import time
from typing import Any, Callable

from . import config, handoff_workflow, killswitch, zim_manager
from . import fleet
from . import queue as job_queue

DASHBOARD_TAB = "Dashboard"
_REFRESH_SECONDS = 8.0


def classify_workflow(wf: dict[str, Any], *, ks_engaged: bool = False) -> tuple[str, str, str]:
    """Classify a workflow entry into (bucket, badge_text, color_level).

    Buckets:
      - 'running': actively executing right now
      - 'pending': waiting for a console/trigger or ready but not yet run
      - 'done'   : has run and finished (e.g. '9 of 9 jobs done', '8/8 sweeps done', 'passed')
      - 'stopped': manually stopped, killswitched, or errored
    """
    if ks_engaged:
        return "stopped", "■ KILL", "bad"
    st = str(wf.get("state") or "idle").strip().lower()
    summary = str(wf.get("summary") or "").strip().lower()
    if st in ("running", "working", "answering"):
        return "running", "▶ RUNNING", "ok"
    if st in ("waiting", "queued", "paused"):
        return "pending", "⏳ WAITING", "warn"
    if st in ("error", "failed"):
        return "stopped", "✕ ERROR", "bad"
    if st in ("stopped", "kill"):
        return "stopped", "■ STOPPED", "warn"
    if st in ("done", "completed", "passed"):
        return "done", "✓ DONE", "ok"
    # 'idle' can mean either "completed a run" or "never run / ready"
    done_markers = ("jobs done", "sweeps done", "stages passed", "all jobs run", "all ps3 jobs", "all sweeps", "finished", "passed")
    if any(m in summary for m in done_markers) and not summary.startswith(("0 of ", "0/", "ready")):
        return "done", "✓ DONE", "ok"
    return "pending", "⏳ PENDING", "idle"


def _trim_heap(cycle: int) -> None:
    """Keep long-running GUI RSS bounded by periodically collecting cycles and trimming glibc arenas."""
    if cycle % 8 != 0:
        return
    try:
        gc.collect()
        if sys.platform.startswith("linux"):
            libc = ctypes.CDLL("libc.so.6")
            trim = getattr(libc, "malloc_trim", None)
            if trim is not None:
                trim(0)
    except Exception:  # noqa: BLE001
        pass


def dashboard_snapshot(settings: Any, *, check_live: bool = True) -> dict[str, Any]:
    """Thread-safe snapshot for the Dashboard tab (and headless tests/CLI)."""
    data = fleet.fleet_summary(settings, check_live=check_live)
    conflicts = handoff_workflow.detect_workflow_conflicts(settings)
    workflows = [w.__dict__ for w in handoff_workflow.list_workflows(settings, probe_subprocesses=check_live)]
    try:
        zims = zim_manager.discover_zims(settings, include_gvfs=True)
    except Exception:  # noqa: BLE001
        zims = []
    try:
        counts = job_queue.JobStore(settings.data_path).summary()
    except Exception:  # noqa: BLE001
        counts = {}
    data["conflicts"] = conflicts
    data["workflows"] = workflows
    data["zims"] = [{"corpus": z.corpus, "filename": z.filename, "date": z.date_tag, "net": z.is_network} for z in zims]
    data["queue_counts"] = counts
    data["servers_list"] = ["Auto (priority order)"] + list(config.ordered_server_names(settings))
    data["updated_utc"] = time.strftime("%H:%M:%S UTC", time.gmtime())
    return data


class DashboardController:
    """OOP controller encapsulating all Dashboard business logic (headless-testable, zero Tk dependency)."""

    def __init__(
        self,
        settings_now: Callable[[], Any],
        *,
        runner_holder: list[Any] | None = None,
        on_start_queue: Callable[[], str] | None = None,
    ) -> None:
        self.settings_now = settings_now
        self.runner_holder = runner_holder or []
        self.on_start_queue = on_start_queue

    def snapshot(self, *, check_live: bool = True) -> dict[str, Any]:
        return dashboard_snapshot(self.settings_now(), check_live=check_live)

    def engage_killswitch(self, *, async_stop_scripts: bool = True) -> dict[str, Any]:
        s = self.settings_now()
        wf_mgr = handoff_workflow.WorkflowManager(s)
        res = wf_mgr.engage_killswitch_and_stop_all(
            why="Dashboard Killswitch toggled ON",
            async_stop_scripts=async_stop_scripts,
        )
        for r in self.runner_holder:
            try:
                r.stop()
            except Exception:  # noqa: BLE001
                pass
        return res

    def reset_killswitch(self) -> dict[str, Any]:
        s = self.settings_now()
        extra = [w.stop_file for w in handoff_workflow.WorkflowManager(s).list(probe_subprocesses=False) if w.stop_file]
        return killswitch.clear(s, extra_stop_files=extra)

    def toggle_console(self, console_id: str, *, enable_killswitch: bool) -> dict[str, Any]:
        return killswitch.toggle_console(
            self.settings_now(),
            console_id,
            enabled=enable_killswitch,
            why=f"Dashboard per-console killswitch ({console_id.upper()})",
        )

    def start_queue(self) -> str:
        s = self.settings_now()
        killswitch.assert_active(s, "start job queue")
        job_queue.JobStore(s.data_path).stop_file.unlink(missing_ok=True)
        return str(self.on_start_queue() or "Started queue.") if self.on_start_queue else "Cleared STOP flag."

    def start_all_pending(self) -> str:
        return handoff_workflow.WorkflowManager(self.settings_now()).start_all_pending()

    def run_workflow_action(self, wf_id: str, action: str) -> str:
        mgr = handoff_workflow.WorkflowManager(self.settings_now())
        if action == "start":
            return mgr.start(wf_id)
        if action == "rerun":
            return mgr.rerun(wf_id)
        return mgr.stop(wf_id)


def build(
    parent,
    settings_now: Callable[[], Any],
    colors: dict[str, str],
    *,
    runner_holder: list[Any] | None = None,
    on_tab: Callable[[str], None] | None = None,
    on_killswitch_change: Callable[[], None] | None = None,
    on_start_queue: Callable[[], str] | None = None,
    on_console_status: Callable[[str, dict[str, Any]], None] | None = None,
):
    """Build the Dashboard tab UI inside `parent`."""
    import tkinter as tk
    from tkinter import messagebox, ttk
    from .gui import LIGHT_COLORS, scroll_area, text_box, wrap_labels

    outer, frame = scroll_area(parent, colors, padding=14)
    frame.columnconfigure(0, weight=1)

    badge_colors = {
        "ok": LIGHT_COLORS["ok"],
        "warn": LIGHT_COLORS["warn"],
        "bad": LIGHT_COLORS["bad"],
        "idle": colors["muted"],
    }

    # --- Header & Emergency Master Killswitch Card
    header = ttk.Frame(frame)
    header.grid(row=0, column=0, sticky="ew")
    ttk.Label(header, text="Fleet Dashboard & Killswitch", style="Title.TLabel").pack(side="left")
    updated_var = tk.StringVar(master=frame, value="Loading...")
    ttk.Label(header, textvariable=updated_var, style="Muted.TLabel").pack(side="right")

    ks_card = tk.Frame(frame, background=colors["panel"], highlightthickness=2, highlightbackground=LIGHT_COLORS["ok"])
    ks_card.grid(row=1, column=0, sticky="ew", pady=(8, 10))
    ks_inner = ttk.Frame(ks_card, padding=10)
    ks_inner.pack(fill="both", expand=True)

    ks_text = tk.StringVar(master=frame, value="Checking Master Killswitch...")
    ks_label = tk.Label(
        ks_inner,
        textvariable=ks_text,
        font=("TkDefaultFont", 11, "bold"),
        background=colors["bg"],
        foreground=LIGHT_COLORS["ok"],
        anchor="w",
        justify="left",
    )
    ks_label.pack(side="left", fill="x", expand=True)

    ks_btns = ttk.Frame(ks_inner)
    ks_btns.pack(side="right")
    ks_toggle_btn = tk.Button(
        ks_btns,
        text="■ KILLSWITCH: OFF — Click to STOP ALL",
        background="#b91c1c",
        foreground="#ffffff",
        activebackground="#dc2626",
        activeforeground="#ffffff",
        font=("TkDefaultFont", 10, "bold"),
        padx=14,
        pady=6,
        relief="flat",
        cursor="hand2",
    )
    ks_toggle_btn.pack(side="left", padx=(6, 0))

    # --- Summary Counters Strip
    summary_var = tk.StringVar(master=frame, value="Scanning fleet...")
    summary_card = tk.Label(
        frame,
        textvariable=summary_var,
        font=("TkDefaultFont", 10, "bold"),
        background=colors["panel"],
        foreground=colors["fg"],
        anchor="w",
        justify="left",
        wraplength=740,
        padx=12,
        pady=8,
    )
    summary_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))

    action_bar = ttk.Frame(frame)
    action_bar.grid(row=3, column=0, sticky="ew", pady=(0, 4))
    start_q_btn = ttk.Button(action_bar, text="▶ Start Queue", style="Big.TButton")
    start_q_btn.pack(side="left")
    start_pending_btn = ttk.Button(action_bar, text="▶ Start Pending Workflows")
    start_pending_btn.pack(side="left", padx=(6, 0))
    refresh_btn = ttk.Button(action_bar, text="↻ Refresh")
    refresh_btn.pack(side="left", padx=(6, 0))
    if on_tab:
        ttk.Button(action_bar, text="Connect AI...", command=lambda: on_tab("Connect")).pack(side="left", padx=(6, 0))
        ttk.Button(action_bar, text="Consoles...", command=lambda: on_tab("Consoles")).pack(side="left", padx=(6, 0))
        ttk.Button(action_bar, text="Jobs...", command=lambda: on_tab("Jobs")).pack(side="left", padx=(6, 0))

    action_msg_var = tk.StringVar(master=frame, value="")
    action_msg_lbl = ttk.Label(frame, textvariable=action_msg_var, style="Muted.TLabel", wraplength=740, justify="left")
    action_msg_lbl.grid(row=4, column=0, sticky="ew", pady=(0, 6))

    conflict_var = tk.StringVar(master=frame, value="")
    conflict_lbl = tk.Label(
        frame,
        textvariable=conflict_var,
        background=colors["panel"],
        foreground=LIGHT_COLORS["warn"],
        font=("TkDefaultFont", 9, "bold"),
        anchor="w",
        justify="left",
        wraplength=760,
        padx=10,
        pady=6,
    )

    # --- AI Fleet List Container
    llm_hdr = ttk.Label(frame, text="AI Compute Fleet", style="Heading.TLabel")
    llm_hdr.grid(row=6, column=0, sticky="w", pady=(8, 4))
    llm_box = ttk.Frame(frame)
    llm_box.grid(row=7, column=0, sticky="ew")
    llm_box.columnconfigure(0, weight=1)

    # --- Console Oracles List Container
    oracle_hdr = ttk.Label(frame, text="Console Oracles (PS3 & Xbox 360)", style="Heading.TLabel")
    oracle_hdr.grid(row=8, column=0, sticky="w", pady=(10, 4))
    oracle_box = ttk.Frame(frame)
    oracle_box.grid(row=9, column=0, sticky="ew")
    oracle_box.columnconfigure(0, weight=1)

    # --- Offline Workflows & Handoff Auto-Jobs
    wf_hdr = ttk.Label(frame, text="Background Workflows", style="Heading.TLabel")
    wf_hdr.grid(row=10, column=0, sticky="w", pady=(10, 4))
    wf_box = ttk.Frame(frame)
    wf_box.grid(row=11, column=0, sticky="ew")
    wf_box.columnconfigure(0, weight=1)

    # --- Quick Batch Handoff Auto-Job Composer
    handoff_card = tk.Frame(frame, background=colors["bg"], highlightthickness=1, highlightbackground=colors["border"])
    handoff_card.grid(row=12, column=0, sticky="ew", pady=(10, 0))
    hi = ttk.Frame(handoff_card, padding=10)
    hi.pack(fill="both", expand=True)
    ttk.Label(hi, text="Queue Offline Handoff Auto-Jobs (1 task per line)", style="Heading.TLabel").pack(anchor="w")
    ttk.Label(
        hi,
        text="Tasks below queue straight into Garlic-Queue with offline Wiki/SO & modules active, running in your priority order while you're away.",
        style="Muted.TLabel",
        wraplength=720,
        justify="left",
    ).pack(anchor="w", pady=(2, 6))
    inbox_box, inbox = text_box(hi, colors, height=4)
    inbox_box.pack(fill="x")
    h_row = ttk.Frame(hi)
    h_row.pack(fill="x", pady=(6, 0))
    use_wiki_var = tk.BooleanVar(master=frame, value=True)
    use_mods_var = tk.BooleanVar(master=frame, value=True)
    use_cons_var = tk.BooleanVar(master=frame, value=False)
    use_cc_var = tk.BooleanVar(master=frame, value=False)
    ttk.Checkbutton(h_row, text="Wiki/SO", variable=use_wiki_var).pack(side="left")
    ttk.Checkbutton(h_row, text="Modules", variable=use_mods_var).pack(side="left", padx=(8, 0))
    ttk.Checkbutton(h_row, text="Console Oracles", variable=use_cons_var).pack(side="left", padx=(8, 0))
    ttk.Checkbutton(h_row, text="Cross-check (2 AIs)", variable=use_cc_var).pack(side="left", padx=(8, 0))

    h_row2 = ttk.Frame(hi)
    h_row2.pack(fill="x", pady=(6, 0))
    ttk.Label(h_row2, text="Target AI:").pack(side="left")
    target_var = tk.StringVar(master=frame, value="Auto (priority order)")
    target_box = ttk.Combobox(
        h_row2,
        textvariable=target_var,
        state="readonly",
        width=22,
        values=["Auto (priority order)"] + list(config.ordered_server_names(settings_now())),
    )
    target_box.pack(side="left", padx=(6, 12))
    ttk.Label(h_row2, text="Priority:").pack(side="left")
    prio_var = tk.StringVar(master=frame, value="Normal (0)")
    prio_box = ttk.Combobox(
        h_row2,
        textvariable=prio_var,
        state="readonly",
        width=12,
        values=["Normal (0)", "High (+1)", "Urgent (+2)"],
    )
    prio_box.pack(side="left", padx=(6, 10))
    handoff_msg = tk.StringVar(master=frame, value="")
    ttk.Label(h_row2, textvariable=handoff_msg, style="Muted.TLabel").pack(side="left", padx=(6, 0))

    snapshots: queue.Queue = queue.Queue(maxsize=2)
    wake = threading.Event()
    stop_event = threading.Event()
    latest_settings = [settings_now()]
    tab_visible = [True]  # DASH_VISIBILITY_GATE_V1
    render_sigs: dict[str, Any] = {"ks": None, "summary": None, "conflicts": None, "llms": None,
                                    "oracles": None, "workflows": None, "servers_list": None}

    def trigger_refresh() -> None:
        try:
            latest_settings[0] = settings_now()
        except Exception:  # noqa: BLE001
            pass
        wake.set()

    ctrl = DashboardController(settings_now, runner_holder=runner_holder, on_start_queue=on_start_queue)

    def on_engage_kill() -> None:
        res = ctrl.engage_killswitch(async_stop_scripts=True)
        while not snapshots.empty():
            try:
                snapshots.get_nowait()
            except queue.Empty:
                break
        aborted = int(res.get("aborted_transfers") or 0)
        extra = f" · aborted {aborted} transfer(s)" if aborted else ""
        _say_top(f"Killswitch ON (persistent) — background processes & transfers stopped, RAM released{extra}.")
        if on_killswitch_change:
            on_killswitch_change()
        trigger_refresh()

    def on_reset_kill() -> None:
        st = ctrl.reset_killswitch()
        if st["engaged"]:
            messagebox.showwarning(
                "Killswitch Env Var Set",
                f"Sentinel files cleared, but environment variable lock remains:\n{st['reason']}",
                parent=frame,
            )
        else:
            _say_top("Killswitch OFF — system ARMED (background monitoring resumed).")
        if on_killswitch_change:
            on_killswitch_change()
        trigger_refresh()

    def on_toggle_kill() -> None:
        s = settings_now()
        if killswitch.is_engaged(s):
            on_reset_kill()
        else:
            on_engage_kill()

    def on_queue_handoff() -> None:
        s = settings_now()
        if killswitch.is_engaged(s):
            handoff_msg.set("Cannot queue: Killswitch is ON. Toggle it OFF first.")
            return
        raw_lines = [ln.strip() for ln in inbox.get("1.0", "end").splitlines() if ln.strip()]
        if not raw_lines:
            handoff_msg.set("Enter at least one task line first.")
            return
        picked_srv = target_var.get().strip()
        srv_arg = None if not picked_srv or picked_srv == "Auto (priority order)" else picked_srv
        prio_text = prio_var.get()
        prio_val = 2 if "+2" in prio_text else (1 if "+1" in prio_text else 0)
        try:
            ids = handoff_workflow.queue_handoff_jobs(
                s,
                [{"prompt": ln} for ln in raw_lines],
                wiki=use_wiki_var.get(),
                modules=use_mods_var.get(),
                consoles=use_cons_var.get(),
                server=srv_arg,
                cross_check=bool(use_cc_var.get()),
                priority=prio_val,
            )
            inbox.delete("1.0", "end")
            extra = ""
            if on_start_queue:
                extra = " " + str(on_start_queue() or "")
            handoff_msg.set(f"Queued {len(ids)} auto-job(s)" + (f" -> {srv_arg}" if srv_arg else "") + f".{extra}")
            trigger_refresh()
        except Exception as exc:  # noqa: BLE001
            handoff_msg.set(f"Error: {exc}")

    def _say_top(msg: str) -> None:
        try:
            if frame.winfo_exists():
                action_msg_var.set(msg)
                handoff_msg.set(msg)
        except Exception:  # noqa: BLE001
            pass

    def on_start_queue_click() -> None:
        try:
            _say_top(ctrl.start_queue())
        except Exception as exc:  # noqa: BLE001
            _say_top(f"Could not start queue: {exc}")
        trigger_refresh()

    def on_start_all_pending() -> None:
        _say_top("Starting pending workflows...")

        def work() -> None:
            try:
                msg = ctrl.start_all_pending()
            except Exception as exc:  # noqa: BLE001
                msg = f"Could not start pending workflows: {exc}"
            frame.after(0, lambda m=msg: _say_top(m))
            trigger_refresh()

        threading.Thread(target=work, daemon=True).start()

    ks_toggle_btn.configure(command=on_toggle_kill)
    refresh_btn.configure(command=trigger_refresh)
    start_q_btn.configure(command=on_start_queue_click)
    start_pending_btn.configure(command=on_start_all_pending)
    ttk.Button(h_row2, text="Add & Start Auto-Jobs", style="Big.TButton", command=on_queue_handoff).pack(side="right")

    def _run_wf(wf_id: str, action: str) -> None:
        # DASH_SAFEGUARD_V1: marshal StringVar updates back to main Tk thread
        def work():
            try:
                msg = ctrl.run_workflow_action(wf_id, action)
                frame.after(0, lambda m=msg: _say_top(m))
            except Exception as exc:  # noqa: BLE001
                err_txt = f"[{wf_id}] {exc}"
                frame.after(0, lambda m=err_txt: _say_top(m))
            trigger_refresh()

        threading.Thread(target=work, daemon=True).start()

    def _render_snapshot(snap: dict[str, Any]) -> None:
        ks = snap["killswitch"]
        ks_sig = (bool(ks.get("engaged")), ks.get("reason") or "")
        if ks_sig != render_sigs["ks"]:
            render_sigs["ks"] = ks_sig
            if ks["engaged"]:
                ks_card.configure(highlightbackground=LIGHT_COLORS["bad"])
                ks_text.set(
                    f"■ [KILLSWITCH ON · PERSISTENT] {ks['reason'] or 'All background processes, HTTP & file transfers halted'}\n"
                    "Stays ON across restarts · RAM released · Toggle OFF when ready to resume"
                )
                ks_label.configure(foreground=LIGHT_COLORS["bad"])
                ks_toggle_btn.configure(
                    text="▶ KILLSWITCH: ON — Click to Resume",
                    background="#15803d",
                    activebackground="#16a34a",
                )
                start_q_btn.state(["disabled"])
                start_pending_btn.state(["disabled"])
            else:
                ks_card.configure(highlightbackground=LIGHT_COLORS["ok"])
                ks_text.set(
                    "● [KILLSWITCH OFF] System Armed — Safe thermal & RAM boundaries enforced\n"
                    "Toggle ON to persistently halt background processes, HTTP/FTP transfers & release RAM"
                )
                ks_label.configure(foreground=LIGHT_COLORS["ok"])
                ks_toggle_btn.configure(
                    text="■ KILLSWITCH: OFF — Click to STOP ALL",
                    background="#b91c1c",
                    activebackground="#dc2626",
                )
                start_q_btn.state(["!disabled"])
                start_pending_btn.state(["!disabled"])

        srv_choices = snap.get("servers_list") or ["Auto (priority order)"]
        if srv_choices != render_sigs["servers_list"]:
            render_sigs["servers_list"] = list(srv_choices)
            target_box.configure(values=srv_choices)
            if target_var.get() not in srv_choices:
                target_var.set("Auto (priority order)")

        c = snap["counts"]
        qc = snap.get("queue_counts") or {}
        q_wait = qc.get("queued", 0)
        q_work = qc.get("working", 0) + qc.get("answering", 0)
        q_done = qc.get("done", 0)
        wfs_all = snap.get("workflows") or []
        wf_buckets = {"running": 0, "pending": 0, "done": 0, "stopped": 0}
        for _wf in wfs_all:
            _b, _, _ = classify_workflow(_wf, ks_engaged=bool(ks["engaged"]))
            wf_buckets[_b] += 1
        o_busy = c.get("oracle_busy", 0)
        o_str = f"Oracles: {c['oracle_online']}/{c['oracle_total']} online" + (f" ({o_busy} running)" if o_busy else "")
        sum_text = (
            f"Running: {q_work + wf_buckets['running']}   •   "
            f"Pending: {q_wait + wf_buckets['pending']}   •   "
            f"Done: {q_done + wf_buckets['done']}   •   "
            f"{o_str}   •   "
            f"AI: {c['llm_online']}/{c['llm_total']} online"
        )
        if sum_text != render_sigs["summary"]:
            render_sigs["summary"] = sum_text
            summary_var.set(sum_text)
        updated_var.set(f"Updated {snap.get('updated_utc', '')}")

        conflicts = list(snap.get("conflicts") or [])
        if conflicts != render_sigs["conflicts"]:
            render_sigs["conflicts"] = conflicts
            if conflicts:
                conflict_var.set("▲ WORKFLOW / ORACLE WARNING:\n" + "\n".join(conflicts))
                conflict_lbl.grid(row=5, column=0, sticky="ew", pady=(0, 8))
            else:
                conflict_lbl.grid_forget()

        llms = snap.get("llms") or []
        # DASH_INPLACE_CARDS_V1: key widget rebuilds ONLY on structural IDs/order; update temps/metrics in place
        llm_struct_sig = [(r["id"], r["rank"], r["title"], r["machine_type"]) for r in llms]
        llm_widgets = render_sigs.setdefault("llm_widgets", {})
        rebuilt = False
        if llm_struct_sig != render_sigs["llms"]:
            render_sigs["llms"] = llm_struct_sig
            llm_widgets.clear()
            for w in llm_box.winfo_children():
                w.destroy()
            if not llms:
                ttk.Label(llm_box, text="No AI servers configured yet. Click Connect / Add AI.", style="Muted.TLabel").pack(anchor="w")
            for row_data in llms:
                card = tk.Frame(llm_box, background=colors["panel"], highlightthickness=1, highlightbackground=colors["border"])
                card.pack(fill="x", pady=3)
                inner = ttk.Frame(card, padding=(10, 6))
                inner.pack(fill="x")
                inner.columnconfigure(1, weight=1)
                b_lbl = tk.Label(
                    inner,
                    text="",
                    background=colors["bg"],
                    foreground=colors["fg"],
                    font=("TkFixedFont", 9, "bold"),
                    width=11,
                    anchor="w",
                )
                b_lbl.grid(row=0, column=0, sticky="w")
                m_lbl = ttk.Label(inner, text="", style="Heading.TLabel", wraplength=420, justify="left")
                m_lbl.grid(row=0, column=1, sticky="ew", padx=(8, 8))
                r_lbl = ttk.Label(inner, text="", style="Muted.TLabel")
                r_lbl.grid(row=0, column=2, sticky="e")
                llm_widgets[row_data["id"]] = (b_lbl, m_lbl, r_lbl, None)
            rebuilt = True
        for row_data in llms:
            w_tuple = llm_widgets.get(row_data["id"])
            if not w_tuple:
                continue
            b_lbl, m_lbl, r_lbl, prev_row_sig = w_tuple
            fg = badge_colors.get(row_data["level"], colors["fg"])
            meta = f"#{row_data['rank']} {row_data['title']} [{row_data['machine_type']}]"
            if row_data.get("model"):
                meta += f" · {row_data['model']}"
            if row_data.get("context_tokens"):
                meta += f" · ctx {row_data['context_tokens']}"
            right_info = " · ".join(x for x in (row_data.get("metrics"), row_data.get("used"), row_data.get("label")) if x)
            cur_row_sig = (row_data["badge"], fg, meta, right_info)
            if cur_row_sig != prev_row_sig:
                b_lbl.configure(text=row_data["badge"], foreground=fg)
                m_lbl.configure(text=meta)
                r_lbl.configure(text=right_info)
                llm_widgets[row_data["id"]] = (b_lbl, m_lbl, r_lbl, cur_row_sig)

        oracles = snap.get("oracles") or []
        if on_console_status:
            for orow in oracles:
                cid = orow.get("id")
                if cid:
                    st_name = "online" if orow.get("state") in ("working", "ready", "ok") else (orow.get("state") or "offline")
                    try:
                        on_console_status(cid, {"state": st_name})
                    except Exception:  # noqa: BLE001
                        pass
        oracle_sig = [
            (
                o["id"],
                o["badge"],
                o["level"],
                o["label"],
                o["type"],
                o.get("url"),
                o["desc"],
                bool(o.get("killswitch_engaged")),
                bool(o.get("killswitch_individual")),
                bool(ks.get("engaged")),
            )
            for o in oracles
        ]
        if oracle_sig != render_sigs["oracles"]:
            render_sigs["oracles"] = oracle_sig
            for w in oracle_box.winfo_children():
                w.destroy()
            if not oracles:
                ttk.Label(oracle_box, text="No console oracles configured yet. Open Consoles tab.", style="Muted.TLabel").pack(anchor="w")
            for orow in oracles:
                card = tk.Frame(oracle_box, background=colors["panel"], highlightthickness=1, highlightbackground=colors["border"])
                card.pack(fill="x", pady=2)
                inner = ttk.Frame(card, padding=(10, 5))
                inner.pack(fill="x")
                inner.columnconfigure(1, weight=1)
                fg = badge_colors.get(orow["level"], colors["fg"])
                tk.Label(
                    inner,
                    text=orow["badge"],
                    background=colors["bg"],
                    foreground=fg,
                    font=("TkFixedFont", 9, "bold"),
                    width=11,
                    anchor="w",
                ).grid(row=0, column=0, sticky="w")
                url_txt = orow.get("url") or "not configured"
                ttk.Label(
                    inner,
                    text=f"{orow['label']}  ({url_txt})",
                    style="Heading.TLabel",
                    wraplength=360,
                    justify="left",
                ).grid(row=0, column=1, sticky="ew", padx=(8, 8))
                ttk.Label(inner, text=orow["desc"], style="Muted.TLabel", wraplength=220, justify="right").grid(
                    row=0, column=2, sticky="e", padx=(0, 8)
                )
                cid = str(orow["id"])
                indiv_on = bool(orow.get("killswitch_individual"))
                glob_on = bool(ks.get("engaged"))

                def _make_toggle(target_cid: str, currently_indiv: bool):
                    def _do():
                        res = ctrl.toggle_console(target_cid, enable_killswitch=not currently_indiv)
                        if not currently_indiv:
                            ab = int(res.get("aborted_transfers") or 0)
                            extra = f" · aborted {ab} transfer(s)" if ab else ""
                            _say_top(f"{target_cid.upper()} Killswitch ON (persistent) — transfers stopped & RAM released{extra}.")
                        else:
                            _say_top(f"{target_cid.upper()} Killswitch OFF — console resumed.")
                        if on_killswitch_change:
                            on_killswitch_change()
                        trigger_refresh()
                    return _do

                if indiv_on:
                    btn_txt, btn_bg, btn_abg = "▶ Resume", "#15803d", "#16a34a"
                elif glob_on:
                    btn_txt, btn_bg, btn_abg = "■ Global ON", "#7f1d1d", "#991b1b"
                else:
                    btn_txt, btn_bg, btn_abg = "■ Stop", "#b91c1c", "#dc2626"
                tk.Button(
                    inner,
                    text=btn_txt,
                    background=btn_bg,
                    foreground="#ffffff",
                    activebackground=btn_abg,
                    activeforeground="#ffffff",
                    font=("TkDefaultFont", 8, "bold"),
                    padx=8,
                    pady=2,
                    relief="flat",
                    cursor="hand2",
                    command=_make_toggle(cid, indiv_on),
                ).grid(row=0, column=3, sticky="e")
            rebuilt = True

        wfs = snap.get("workflows") or []
        wf_sig = [(bool(ks["engaged"]), wf["id"], wf["state"], wf["title"], wf["summary"], bool(wf.get("can_control")))
                  for wf in wfs]
        if wf_sig != render_sigs["workflows"]:
            render_sigs["workflows"] = wf_sig
            for w in wf_box.winfo_children():
                w.destroy()
            if not wfs:
                ttk.Label(
                    wf_box,
                    text="No background workflows active. Add tasks below or set status_files/auto_jobs in settings.toml.",
                    style="Muted.TLabel",
                ).pack(anchor="w")
            else:
                grouped: dict[str, list[tuple[dict[str, Any], str, str]]] = {
                    "running": [], "pending": [], "done": [], "stopped": [],
                }
                for wf in wfs:
                    bkt, badge, level = classify_workflow(wf, ks_engaged=bool(ks["engaged"]))
                    grouped[bkt].append((wf, badge, level))
                group_meta = (
                    ("running", "▶ Running Now"),
                    ("pending", "⏳ Pending / Waiting"),
                    ("done", "✓ Completed (Already Ran)"),
                    ("stopped", "■ Stopped / Errors"),
                )
                for bkt, heading in group_meta:
                    items = grouped[bkt]
                    if not items:
                        continue
                    ttk.Label(
                        wf_box,
                        text=f"{heading} ({len(items)})",
                        style="Muted.TLabel",
                    ).pack(anchor="w", pady=(6, 2))
                    for wf, badge, level in items:
                        card = tk.Frame(wf_box, background=colors["panel"], highlightthickness=1, highlightbackground=colors["border"])
                        card.pack(fill="x", pady=2)
                        inner = ttk.Frame(card, padding=(10, 6))
                        inner.pack(fill="x")
                        top_r = ttk.Frame(inner)
                        top_r.pack(fill="x")
                        top_r.columnconfigure(1, weight=1)
                        tk.Label(
                            top_r,
                            text=badge,
                            background=colors["bg"],
                            foreground=badge_colors.get(level, colors["fg"]),
                            font=("TkFixedFont", 9, "bold"),
                            width=11,
                            anchor="w",
                        ).grid(row=0, column=0, sticky="nw")
                        ttk.Label(
                            top_r,
                            text=wf["title"],
                            style="Heading.TLabel",
                            wraplength=460,
                            justify="left",
                        ).grid(row=0, column=1, sticky="ew", padx=(8, 8))
                        if wf.get("can_control"):
                            btns = ttk.Frame(top_r)
                            btns.grid(row=0, column=2, sticky="ne")
                            if bkt == "done":
                                ttk.Button(btns, text="↻ Run Again", command=lambda wid=wf["id"]: _run_wf(wid, "rerun")).pack(side="left")
                            elif bkt != "running":
                                ttk.Button(btns, text="▶ Start", command=lambda wid=wf["id"]: _run_wf(wid, "start")).pack(side="left")
                            ttk.Button(btns, text="Stop", command=lambda wid=wf["id"]: _run_wf(wid, "stop")).pack(side="left", padx=(4, 0))
                        summary_txt = str(wf.get("summary") or "").strip()
                        if summary_txt:
                            ttk.Label(
                                inner,
                                text=summary_txt,
                                style="Muted.TLabel",
                                wraplength=640,
                                justify="left",
                            ).pack(anchor="w", fill="x", padx=(4, 4), pady=(3, 0))
            rebuilt = True

        if rebuilt:
            wrap_labels(frame)

    def _enqueue_snapshot(snap: dict[str, Any]) -> None:
        while snapshots.full():
            try:
                snapshots.get_nowait()
            except queue.Empty:
                break
        try:
            snapshots.put_nowait(snap)
        except queue.Full:
            pass

    def worker_loop() -> None:
        cycle = 0
        was_killed = False
        while not stop_event.is_set():
            cycle += 1
            try:
                s = latest_settings[0]
                is_killed = killswitch.is_engaged(s)
            except Exception:  # noqa: BLE001
                s = latest_settings[0]
                is_killed = False
            if is_killed:
                # Killswitch ON: zero HTTP/subprocess polling; push one lightweight local snapshot on transition.
                if not was_killed or cycle == 1:
                    was_killed = True
                    try:
                        _enqueue_snapshot(dashboard_snapshot(s, check_live=False))
                    except Exception:  # noqa: BLE001
                        pass
                    killswitch.release_memory()
                wake.wait(_REFRESH_SECONDS * 2)
                wake.clear()
                continue
            was_killed = False
            if tab_visible[0] or cycle == 1:
                try:
                    snap = dashboard_snapshot(s, check_live=True)
                    _enqueue_snapshot(snap)
                except Exception:  # noqa: BLE001
                    pass
            _trim_heap(cycle)
            wake.wait(_REFRESH_SECONDS)
            wake.clear()

    def _on_destroy(_event: Any = None) -> None:
        stop_event.set()
        wake.set()

    outer.bind("<Destroy>", _on_destroy, add="+")

    def poll() -> None:
        try:
            if not frame.winfo_exists():
                return
            was_hidden = not tab_visible[0]
            tab_visible[0] = bool(outer.winfo_ismapped())
            latest_settings[0] = settings_now()
            if was_hidden and tab_visible[0]:
                wake.set()
        except Exception:  # noqa: BLE001
            return
        latest = None
        while not snapshots.empty():
            latest = snapshots.get_nowait()
        if latest is not None:
            _render_snapshot(latest)
        frame.after(400, poll)

    try:
        _render_snapshot(dashboard_snapshot(settings_now(), check_live=False))
    except Exception:  # noqa: BLE001
        pass
    threading.Thread(target=worker_loop, daemon=True, name="garlic-dashboard-poller").start()
    poll()
    outer.refresh_now = trigger_refresh
    return outer
