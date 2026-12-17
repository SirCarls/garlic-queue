"""User-friendly modal dialogs for unlimited AI servers, Local LLM paths, ZIM updates/SMB paths, and consoles."""
from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import webbrowser
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from . import config, console_deploy, consoles, fleet, keys, killswitch, logs, secret_ui, zim_manager


def _sanitize_id(raw: str, default: str = "node1") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(raw or "").strip()).strip("_-")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"ai_{cleaned}" if cleaned else default
    return cleaned[:32]


def _warn_path_edge_cases(raw_path: str) -> str:
    """Validate path characters carefully and return human warnings (if any) without mutating valid names."""
    text = str(raw_path or "").strip()
    if not text:
        return ""
    notes: list[str] = []
    if "\n" in text or "\r" in text:
        return "Path contains line breaks; clean it to one single line."
    if any(ord(c) < 32 for c in text):
        return "Path contains control characters."
    if any(ch in text for ch in ("&", "|", ";", "$", "`")):
        notes.append("Special shell characters (& | ; $ `) detected — saved with strict quoting.")
    if " " in text or "(" in text or ")" in text:
        notes.append("Spaces/parentheses detected — handled safely with UTF-8 quoting.")
    if not text.isascii():
        notes.append("Non-ASCII Unicode characters detected — UTF-8 paths are preserved.")
    return " ".join(notes)


def open_add_ai_wizard(
    parent,
    settings_now: Callable[[], Any],
    settings_file: Path,
    colors: dict[str, str],
    *,
    on_saved: Callable[[str], None] | None = None,
) -> None:
    """Modal wizard to add an unlimited AI server ([servers.<id>]) or configure a laptop/PC local LLM folder."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    s = settings_now()
    win = tk.Toplevel(parent)
    win.title("Add AI Server / Configure Local LLM")
    win.configure(background=colors["bg"])
    win.transient(parent.winfo_toplevel())
    win.grab_set()
    win.minsize(660, 560)

    body = ttk.Frame(win, padding=14)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)

    ttk.Label(body, text="Add Unlimited AI Server & Local LLM Setup", style="Title.TLabel").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 4)
    )

    mem = fleet.detect_local_memory()
    ttk.Label(
        body,
        text=(
            f"This computer: ~{mem['total_mb']:,} MB RAM total ({mem['free_mb']:,} MB free) · "
            "Hardware caps (RAM/cooling/iGPU) are applied safely."
        ),
        style="Muted.TLabel",
        wraplength=620,
        justify="left",
    ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 10))

    existing_ids = set(config.ordered_server_names(s)) | set(getattr(s, "planned_servers", {}) or {})
    idx = 2
    while f"laptop_{idx - 1}" in existing_ids:
        idx += 1
    suggested_id = "main" if not s.base_url else f"laptop_{idx - 1}"

    id_var = tk.StringVar(master=win, value=suggested_id)
    title_var = tk.StringVar(master=win, value="My Laptop LLM" if suggested_id != "main" else (s.server_name or "Primary AI"))
    mtype_var = tk.StringVar(master=win, value="auto")
    url_var = tk.StringVar(master=win, value="http://localhost:8080")
    model_var = tk.StringVar(master=win, value="")
    ctx_var = tk.StringVar(master=win, value="8192")
    ram_var = tk.StringVar(master=win, value="0")
    key_var = tk.StringVar(master=win, value="")
    folder_var = tk.StringVar(master=win, value="")
    status_var = tk.StringVar(master=win, value="")
    budget_var = tk.StringVar(master=win, value="")

    def _update_profile(*_args) -> None:
        mt = mtype_var.get().strip().lower()
        used_mt = mt if mt != "auto" else "laptop_igpu"
        prof = fleet.MACHINE_PROFILES.get(used_mt)
        if prof:
            b = fleet.safe_memory_budget(mem.get("total_mb") or 8192, machine_type=used_mt)
            if not ctx_var.get().strip() or ctx_var.get().strip() in {"4096", "8192", "16384", "32768"}:
                ctx_var.set(str(b["recommended_ctx"]))
            budget_var.set(
                f"Recommended cap: {b['max_commit_mb']:,} MB (keeps >= {b['min_free_ram_mb']:,} MB free; "
                f"warn {b['warn_temp_c']}C / pause {b['stop_temp_c']}C) · {b['profile_title']}"
            )

    def _row(r: int, label: str, widget, note: str = "") -> int:
        ttk.Label(body, text=label).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=3)
        widget.grid(row=r, column=1, sticky="ew", pady=3)
        if note:
            ttk.Label(body, text=note, style="Muted.TLabel").grid(row=r, column=2, sticky="w", padx=(8, 0))
        return r + 1

    r = 2
    r = _row(r, "Server ID", ttk.Entry(body, textvariable=id_var), "'main' or unique name (laptop, ps4, gpu2)")
    r = _row(r, "Display name", ttk.Entry(body, textvariable=title_var), "Shown on Dashboard & Models tabs")

    mt_box = ttk.Combobox(
        body,
        textvariable=mtype_var,
        state="readonly",
        values=["auto", *fleet.MACHINE_PROFILES.keys()],
    )
    mt_box.bind("<<ComboboxSelected>>", _update_profile)
    r = _row(r, "Machine type", mt_box, "Selects safe RAM, iGPU & thermal profile")

    ttk.Label(body, textvariable=budget_var, style="Muted.TLabel", wraplength=540).grid(
        row=r, column=1, columnspan=2, sticky="w", pady=(0, 4)
    )
    r += 1

    url_frame = ttk.Frame(body)
    ttk.Entry(url_frame, textvariable=url_var).pack(side="left", fill="x", expand=True)

    def _detect_local() -> None:
        from .gui import find_local_server
        status_var.set("Scanning localhost LM Studio / Ollama / llama.cpp...")
        win.update_idletasks()
        found = find_local_server(s)
        if not found:
            status_var.set("No running server on localhost yet. Start LM Studio/Ollama/start.sh or enter LAN IP.")
            return
        name, addr, ids = found
        url_var.set(addr)
        if ids and not model_var.get().strip():
            model_var.set(ids[0])
        if not title_var.get().strip() or title_var.get() == "My Laptop LLM":
            title_var.set(name)
        status_var.set(f"Found {name} at {addr}!")

    ttk.Button(url_frame, text="Scan Local", command=_detect_local).pack(side="left", padx=(6, 0))
    r = _row(r, "Address (URL)", url_frame, "e.g. http://192.168.1.50:8080")
    r = _row(r, "Model name", ttk.Entry(body, textvariable=model_var), "optional for llama.cpp / PS4 Garlic LLM")
    r = _row(r, "Context tokens", ttk.Entry(body, textvariable=ctx_var, width=12), "0 = ask server; 4096-16384 safe")
    r = _row(r, "Max RAM (MB)", ttk.Entry(body, textvariable=ram_var, width=12), "0 = auto-calculate safe ceiling")

    sec_holder, _sec_entry, sec_ctrl = secret_ui.make_secret_field(body, key_var, width=24)
    r = _row(r, "API Key (optional)", sec_holder, "")
    ttk.Label(
        body,
        text="Simple textbox when clicked; automatically obfuscated (•) when unfocused or idle. Saved with private 0600 permissions, never in settings.toml.",
        style="Muted.TLabel",
        wraplength=540,
    ).grid(row=r, column=1, columnspan=2, sticky="w", pady=(0, 6))
    r += 1

    # Local LLM Model Folder section (handles spaces & special chars safely)
    ttk.Separator(body, orient="horizontal").grid(row=r, column=0, columnspan=3, sticky="ew", pady=(6, 8))
    r += 1
    ttk.Label(body, text="Local LLM Model Folder (for start.sh / start-llm.ps1)", style="Heading.TLabel").grid(
        row=r, column=0, columnspan=3, sticky="w", pady=(0, 4)
    )
    r += 1

    dir_frame = ttk.Frame(body)
    ttk.Entry(dir_frame, textvariable=folder_var).pack(side="left", fill="x", expand=True)

    def _browse_model_dir() -> None:
        chosen = filedialog.askdirectory(parent=win, initialdir=str(Path.home()), title="Choose Folder for Local LLM Models")
        if chosen:
            folder_var.set(str(Path(chosen)))
            warn = _warn_path_edge_cases(chosen)
            status_var.set(warn or f"Selected model folder: {chosen}")

    ttk.Button(dir_frame, text="Browse...", command=_browse_model_dir).pack(side="left", padx=(6, 0))
    r = _row(r, "Models folder", dir_frame, "Spaces & special chars supported safely")

    path_note_var = tk.StringVar(master=win, value="")
    ttk.Label(body, textvariable=path_note_var, style="Muted.TLabel", wraplength=540).grid(
        row=r, column=1, columnspan=2, sticky="w"
    )
    r += 1

    def _on_folder_trace(*_args) -> None:
        path_note_var.set(_warn_path_edge_cases(folder_var.get()))

    folder_var.trace_add("write", _on_folder_trace)

    script_bar = ttk.Frame(body)
    script_bar.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(6, 4))
    r += 1

    def _write_model_dir_file() -> str:
        raw_dir = folder_var.get().strip()
        if not raw_dir:
            return ""
        resolved = Path(os.path.expandvars(os.path.expanduser(raw_dir)))
        resolved.mkdir(parents=True, exist_ok=True)
        home = config.app_home() or Path(settings_file).resolve().parent
        wrote: list[str] = []
        for sub in ("linux-llm-server", "windows-llm-server"):
            d = home / sub
            if d.is_dir():
                target_file = d / "model-dir.txt"
                target_file.write_text(str(resolved) + "\n", encoding="utf-8")
                wrote.append(str(target_file))
        return ", ".join(wrote) if wrote else str(resolved)

    def _save_folder_only() -> None:
        if not folder_var.get().strip():
            messagebox.showwarning("Pick a folder first", "Choose or type a local model folder path first.", parent=win)
            return
        try:
            res = _write_model_dir_file()
            status_var.set(f"Saved model-dir cleanly: {res}")
        except OSError as exc:
            messagebox.showerror("Couldn't save folder", str(exc), parent=win)

    def _check_local_deps() -> None:
        home = config.app_home() or Path(settings_file).resolve().parent
        setup_sh = home / "linux-llm-server" / "setup.sh"
        if sys.platform != "win32" and setup_sh.is_file():
            try:
                proc = subprocess.run(["bash", str(setup_sh), "--dry-run"], capture_output=True, text=True, timeout=15)
                msg = (proc.stdout or proc.stderr or f"exit {proc.returncode}").strip()
                messagebox.showinfo("Linux LLM Setup Check", msg[-1200:] or "OK", parent=win)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Check failed", str(exc), parent=win)
        else:
            messagebox.showinfo(
                "Local LLM Installer",
                f"Setup scripts are in:\n{home / ('windows-llm-server' if sys.platform == 'win32' else 'linux-llm-server')}",
                parent=win,
            )

    def _open_local_docs() -> None:
        home = config.app_home() or Path(settings_file).resolve().parent
        doc = home / "docs" / "LOCAL-LLMS.md"
        if doc.is_file():
            webbrowser.open(doc.as_uri())

    ttk.Button(script_bar, text="Save Model Folder to Server Scripts", command=_save_folder_only).pack(side="left", padx=(0, 6))
    ttk.Button(script_bar, text="Check Local LLM Deps", command=_check_local_deps).pack(side="left", padx=(0, 6))
    ttk.Button(script_bar, text="Open LOCAL-LLMS.md", command=_open_local_docs).pack(side="left")

    ttk.Label(body, textvariable=status_var, style="Muted.TLabel", wraplength=620, justify="left").grid(
        row=r, column=0, columnspan=3, sticky="w", pady=(6, 4)
    )
    r += 1

    btns = ttk.Frame(body)
    btns.grid(row=r, column=0, columnspan=3, sticky="e", pady=(8, 0))

    def _save_all() -> None:
        sec_ctrl["mask_now"]()
        sid = id_var.get().strip() or suggested_id
        if sid != "main":
            sid = _sanitize_id(sid, default="node1")
        url = url_var.get().strip().rstrip("/")
        if not url:
            messagebox.showerror("Missing URL", "Enter the server address (for example http://localhost:8080).", parent=win)
            return
        if "://" not in url:
            url = "http://" + url
        try:
            ctx = int(ctx_var.get().strip() or "0")
            max_ram = int(ram_var.get().strip() or "0")
        except ValueError:
            messagebox.showerror("Invalid number", "Context tokens and Max RAM must be whole numbers.", parent=win)
            return
        mt = mtype_var.get().strip().lower() or "auto"
        try:
            if sid == "main":
                config.set_value_in_file(settings_file, "base_url", url)
                config.set_value_in_file(settings_file, "server_name", title_var.get().strip() or "Main AI")
                config.set_value_in_file(settings_file, "model", model_var.get().strip())
                config.set_value_in_file(settings_file, "context_tokens", ctx)
                config.set_value_in_file(settings_file, "machine_type", mt)
                if max_ram > 0:
                    config.set_value_in_file(settings_file, "max_ram_mb", max_ram)
            else:
                config.set_server_value_in_file(settings_file, sid, "base_url", url)
                config.set_server_value_in_file(settings_file, sid, "server_name", title_var.get().strip() or sid)
                if model_var.get().strip():
                    config.set_server_value_in_file(settings_file, sid, "model", model_var.get().strip())
                config.set_server_value_in_file(settings_file, sid, "context_tokens", ctx)
                config.set_server_value_in_file(settings_file, sid, "machine_type", mt)
                if max_ram > 0:
                    config.set_server_value_in_file(settings_file, sid, "max_ram_mb", max_ram)
                if folder_var.get().strip():
                    config.set_server_value_in_file(settings_file, sid, "model_dir", str(Path(folder_var.get().strip())))
            raw_key = key_var.get()
            if raw_key.strip():
                keys.save(settings_file, raw_key, server=sid)
                key_var.set("")
            if folder_var.get().strip():
                _write_model_dir_file()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Save failed", str(exc), parent=win)
            return
        if on_saved:
            on_saved(sid)
        win.destroy()

    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right", padx=(6, 0))
    ttk.Button(btns, text="Save AI Server", command=_save_all).pack(side="right")
    _update_profile()


def open_zim_manager_dialog(
    parent,
    settings_now: Callable[[], Any],
    settings_file: Path,
    colors: dict[str, str],
    *,
    on_changed: Callable[[], None] | None = None,
) -> None:
    """Modal manager for Wikipedia & StackOverflow ZIMs (Local/USB/SMB/UNC), All-LLM sharing, & Kiwix downloads."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    win = tk.Toplevel(parent)
    win.title("Offline Wikipedia & StackOverflow (.zim) Manager")
    win.configure(background=colors["bg"])
    win.transient(parent.winfo_toplevel())
    win.grab_set()
    win.minsize(720, 620)

    body = ttk.Frame(win, padding=14)
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)

    ttk.Label(body, text="Offline Knowledge Sources (Wikipedia, StackOverflow, SMB & USB)", style="Title.TLabel").pack(anchor="w")
    ttk.Label(
        body,
        text=(
            "Configure one or more local folders, USB drives, Windows shares (\\\\server\\share), or open desktop "
            "SMB folders (smb://server/share/Wikipedia_). Network shares are read-only with quick timeouts and never auto-mounted."
        ),
        style="Muted.TLabel",
        wraplength=690,
        justify="left",
    ).pack(anchor="w", pady=(2, 8))

    s0 = settings_now()
    paths_list: list[str] = []
    if getattr(s0, "wiki_zim", ""):
        paths_list.append(str(s0.wiki_zim))
    for p in getattr(s0, "wiki_dirs", None) or []:
        if p and p not in paths_list:
            paths_list.append(str(p))

    share_all_var = tk.BooleanVar(master=win, value=bool(getattr(s0, "auto_wiki_all_servers", True)))

    paths_frame = ttk.LabelFrame(body, text="Configured ZIM Paths & Network Shares", padding=8)
    paths_frame.pack(fill="x", pady=(0, 8))

    lb = tk.Listbox(
        paths_frame,
        height=4,
        background=colors["panel"],
        foreground=colors["fg"],
        selectbackground=colors["select"],
        highlightthickness=1,
        highlightbackground=colors["border"],
    )
    lb.pack(fill="x", expand=True)

    discovered_var = tk.StringVar(master=win, value="")

    def _sync_save_paths() -> None:
        clean = [p for p in paths_list if str(p).strip()]
        primary_file = next((p for p in clean if p.lower().endswith((".zim", ".zimaa"))), "")
        dirs = [p for p in clean if p != primary_file]
        config.set_value_in_file(settings_file, "wiki_zim", primary_file)
        config.set_value_in_file(settings_file, "wiki_dirs", dirs)
        config.set_value_in_file(settings_file, "auto_wiki_all_servers", bool(share_all_var.get()))
        _refresh_lists()
        if on_changed:
            on_changed()

    def _refresh_lists() -> None:
        lb.delete(0, "end")
        for item in paths_list:
            resolved, is_net, note = zim_manager.resolve_zim_location(item, base_dir=getattr(settings_now(), "base_dir", ""))
            tag = "[NET] " if is_net else "[LOCAL] "
            lb.insert("end", f"{tag}{item}" + (f"  ({note})" if note and resolved != item else ""))
        try:
            entries = zim_manager.discover_zims(settings_now(), include_gvfs=True)
        except Exception:  # noqa: BLE001
            entries = []
        if entries:
            lines = [
                f"- {e.filename} [{e.corpus}{', ' + e.date_tag if e.date_tag else ''}, {e.size_mb:,.1f} MB, {'net' if e.is_network else 'local'}]"
                for e in entries[:8]
            ]
            if len(entries) > 8:
                lines.append(f"... and {len(entries) - 8} more .zim archive(s)")
            discovered_var.set("\n".join(lines))
        else:
            discovered_var.set("No reachable .zim archives found yet. Add a folder/file or download from Kiwix below.")

    def _add_dir() -> None:
        d = filedialog.askdirectory(parent=win, initialdir=str(Path.home()), title="Pick folder containing .zim archives")
        if d and d not in paths_list:
            paths_list.append(d)
            _sync_save_paths()

    def _add_file() -> None:
        f = filedialog.askopenfilename(
            parent=win,
            initialdir=str(Path.home()),
            title="Pick a .zim file",
            filetypes=[("ZIM archives", "*.zim *.zimaa"), ("All files", "*.*")],
        )
        if f and f not in paths_list:
            paths_list.append(f)
            _sync_save_paths()

    def _add_smb() -> None:
        raw = simpledialog.askstring(
            "Add Network SMB / UNC Path",
            "Enter read-only SMB share (smb://host/share/Wikipedia_) or UNC (\\\\host\\share\\Wikipedia):",
            parent=win,
        )
        if not raw or not raw.strip():
            return
        cleaned = raw.strip()
        if cleaned not in paths_list:
            paths_list.append(cleaned)
            _sync_save_paths()

    def _remove_sel() -> None:
        sel = lb.curselection()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(paths_list):
            paths_list.pop(idx)
            _sync_save_paths()

    p_btns = ttk.Frame(paths_frame)
    p_btns.pack(fill="x", pady=(6, 0))
    ttk.Button(p_btns, text="Add Folder...", command=_add_dir).pack(side="left", padx=(0, 4))
    ttk.Button(p_btns, text="Add .zim File...", command=_add_file).pack(side="left", padx=(0, 4))
    ttk.Button(p_btns, text="Add SMB / UNC Path...", command=_add_smb).pack(side="left", padx=(0, 4))
    ttk.Button(p_btns, text="Remove", command=_remove_sel).pack(side="left")

    ttk.Checkbutton(
        paths_frame,
        text="Share Wikipedia & StackOverflow tools with ALL LLMs (PS4 + Laptops + PCs)",
        variable=share_all_var,
        command=_sync_save_paths,
    ).pack(anchor="w", pady=(6, 0))

    ttk.Label(body, textvariable=discovered_var, style="Muted.TLabel", wraplength=690, justify="left").pack(
        anchor="w", pady=(0, 8)
    )

    # Kiwix Official HTTPS Catalog Updates & Downloader
    dl_frame = ttk.LabelFrame(body, text="Official Kiwix Updates & Safe HTTPS Download", padding=8)
    dl_frame.pack(fill="both", expand=True)

    cols = ("corpus", "installed", "latest", "status")
    tree = ttk.Treeview(dl_frame, columns=cols, height=5, selectmode="browse")
    tree.heading("#0", text="Archive")
    tree.column("#0", width=270)
    for col, title, w in zip(cols, ("Source", "Installed", "Latest (Kiwix)", "Status"), (90, 90, 120, 110)):
        tree.heading(col, text=title)
        tree.column(col, width=w, anchor="w")
    for item in zim_manager.CURATED_ZIM_INDEXES:
        tree.insert("", "end", iid=item["id"], text=item["label"], values=(item["corpus"], "-", "Check updates...", "not checked"))
    tree.pack(fill="both", expand=True)

    progress_var = tk.StringVar(master=win, value="Press Check for Updates when online to compare with official Kiwix HTTPS mirrors.")
    pbar = ttk.Progressbar(dl_frame, mode="determinate", maximum=100)
    pbar.pack(fill="x", pady=(6, 2))
    ttk.Label(dl_frame, textvariable=progress_var, style="Muted.TLabel", wraplength=680).pack(anchor="w")

    events: queue.Queue = queue.Queue()
    state: dict[str, Any] = {"records": {}, "cancel": threading.Event(), "downloading": False}

    def _check_updates() -> None:
        progress_var.set("Checking official Kiwix HTTPS mirrors...")

        def work() -> None:
            installed = zim_manager.discover_zims(settings_now(), include_gvfs=True)
            recs = zim_manager.check_for_updates(installed)
            events.put(("updates", recs))

        threading.Thread(target=work, daemon=True).start()

    def _start_download() -> None:
        if state["downloading"]:
            return
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Select one", "Click an archive row above first (and run Check for Updates).", parent=win)
            return
        rec = state["records"].get(sel[0]) or {}
        url = rec.get("latest_url") or ""
        if not url:
            messagebox.showinfo("No URL yet", "Press Check for Updates first while online so the newest filename is known.", parent=win)
            return
        dest = filedialog.askdirectory(parent=win, initialdir=str(Path.home()), title="Choose destination folder for .zim download")
        if not dest:
            return
        if not messagebox.askyesno(
            "Confirm Download",
            f"Download {rec.get('latest_file')} from official Kiwix HTTPS mirror to:\n{dest}\n\n(Make sure you have several GB free for full Wikipedia.)",
            parent=win,
        ):
            return

        state["downloading"] = True
        state["cancel"] = threading.Event()
        pbar["value"] = 0
        progress_var.set(f"Starting download: {rec.get('latest_file')}...")

        def on_prog(done: int, total: int | None) -> None:
            events.put(("progress", (done, total)))

        def work() -> None:
            try:
                out = zim_manager.download_zim(url, dest, cancel_event=state["cancel"], on_progress=on_prog)
                events.put(("done", (str(out), dest)))
            except Exception as exc:  # noqa: BLE001
                events.put(("err", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _cancel_download() -> None:
        state["cancel"].set()
        progress_var.set("Cancelling download and removing partial .part file...")

    def _poll() -> None:
        if not win.winfo_exists():
            return
        while not events.empty():
            kind, payload = events.get_nowait()
            if kind == "updates":
                for rec in payload:
                    state["records"][rec["id"]] = rec
                    if tree.exists(rec["id"]):
                        tree.item(
                            rec["id"],
                            values=(
                                rec["corpus"],
                                rec["local_date"] or ("yes" if rec["local_file"] else "none"),
                                rec["latest_date"] or rec["latest_file"] or "-",
                                rec["status"],
                            ),
                        )
                avail = sum(1 for r in payload if r.get("update_available"))
                progress_var.set(f"Checked {len(payload)} catalogs: {avail} available or newer.")
            elif kind == "progress":
                done, total = payload
                mb = done / (1024 * 1024)
                if total and total > 0:
                    pct = min(100.0, (done / total) * 100.0)
                    pbar["value"] = pct
                    progress_var.set(f"Downloading... {mb:,.1f} / {total / (1024 * 1024):,.1f} MB ({pct:.1f}%)")
                else:
                    progress_var.set(f"Downloading... {mb:,.1f} MB")
            elif kind == "done":
                out_path, dest_dir = payload
                state["downloading"] = False
                pbar["value"] = 100
                progress_var.set(f"Downloaded safely: {out_path}")
                if dest_dir not in paths_list:
                    paths_list.append(dest_dir)
                    _sync_save_paths()
                _check_updates()
            elif kind == "err":
                state["downloading"] = False
                progress_var.set(f"Download stopped: {payload}")
        win.after(200, _poll)

    dl_btns = ttk.Frame(dl_frame)
    dl_btns.pack(fill="x", pady=(6, 0))
    ttk.Button(dl_btns, text="Check for Updates", command=_check_updates).pack(side="left", padx=(0, 6))
    ttk.Button(dl_btns, text="Download Selected...", command=_start_download).pack(side="left", padx=(0, 6))
    ttk.Button(dl_btns, text="Cancel Download", command=_cancel_download).pack(side="left")
    ttk.Button(dl_btns, text="Close", command=win.destroy).pack(side="right")

    _refresh_lists()
    _poll()


def open_add_console_dialog(
    parent,
    settings_now: Callable[[], Any],
    settings_file: Path,
    colors: dict[str, str],
    *,
    on_saved: Callable[[str], None] | None = None,
) -> None:
    """Modal wizard to add an unlimited [consoles.<id>] oracle without colliding with existing same-type consoles."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    s = settings_now()
    existing = consoles.all_consoles(s)
    win = tk.Toplevel(parent)
    win.title("Add Console Oracle Instance (Unlimited / Non-Colliding)")
    win.configure(background=colors["bg"])
    win.transient(parent.winfo_toplevel())
    win.grab_set()
    win.minsize(560, 380)

    body = ttk.Frame(win, padding=14)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)

    ttk.Label(body, text="Add Console Oracle ([consoles.<id>])", style="Title.TLabel").grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 4)
    )
    ttk.Label(
        body,
        text="Add any number of PS3 or Xbox 360 consoles. Each gets its own lock & key so same-type consoles never collide.",
        style="Muted.TLabel",
        wraplength=520,
    ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 10))

    n = 2
    while f"ps3_{n}" in existing:
        n += 1
    id_var = tk.StringVar(master=win, value=f"ps3_{n}")
    type_var = tk.StringVar(master=win, value="ps3")
    label_var = tk.StringVar(master=win, value=f"PlayStation 3 #{n}")
    ip_var = tk.StringVar(master=win, value="")
    port_var = tk.StringVar(master=win, value="6400")
    key_var = tk.StringVar(master=win, value="")
    conflict_var = tk.StringVar(master=win, value="")

    def _on_type(*_args) -> None:
        ct = type_var.get().strip().lower()
        port_var.set("6401" if ct == "x360" else "6400")

    def _check_collision(*_args) -> None:
        host = ip_var.get().strip()
        port = port_var.get().strip()
        if not host:
            conflict_var.set("")
            return
        cand_ep = f"{host}:{port}".lower()
        matches = [
            f"{cid} ({entry.get('url')})"
            for cid, entry in existing.items()
            if cand_ep in str(entry.get("url") or "").lower()
        ]
        conflict_var.set(
            f"Collision warning: {cand_ep} already used by {', '.join(matches)}" if matches else "No endpoint collision."
        )

    ip_var.trace_add("write", _check_collision)
    port_var.trace_add("write", _check_collision)

    ttk.Label(body, text="Instance ID").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
    ttk.Entry(body, textvariable=id_var).grid(row=2, column=1, sticky="ew", pady=3)

    ttk.Label(body, text="Console type").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=3)
    tb = ttk.Combobox(body, textvariable=type_var, state="readonly", values=["ps3", "x360"])
    tb.bind("<<ComboboxSelected>>", _on_type)
    tb.grid(row=3, column=1, sticky="w", pady=3)

    ttk.Label(body, text="Friendly label").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=3)
    ttk.Entry(body, textvariable=label_var).grid(row=4, column=1, sticky="ew", pady=3)

    ttk.Label(body, text="LAN IP address").grid(row=5, column=0, sticky="w", padx=(0, 8), pady=3)
    ttk.Entry(body, textvariable=ip_var).grid(row=5, column=1, sticky="ew", pady=3)

    ttk.Label(body, text="Oracle port").grid(row=6, column=0, sticky="w", padx=(0, 8), pady=3)
    ttk.Entry(body, textvariable=port_var, width=10).grid(row=6, column=1, sticky="w", pady=3)

    ttk.Label(body, text="Oracle key (optional)").grid(row=7, column=0, sticky="w", padx=(0, 8), pady=3)
    sec_holder, _entry, sec_ctrl = secret_ui.make_secret_field(body, key_var, width=22)
    sec_holder.grid(row=7, column=1, sticky="ew", pady=3)

    ttk.Label(body, textvariable=conflict_var, style="Muted.TLabel", wraplength=520).grid(
        row=8, column=0, columnspan=2, sticky="w", pady=(6, 4)
    )

    btns = ttk.Frame(body)
    btns.grid(row=9, column=0, columnspan=2, sticky="e", pady=(8, 0))

    def _save() -> None:
        sec_ctrl["mask_now"]()
        cid = _sanitize_id(id_var.get().strip(), default="ps3_2")
        ct = type_var.get().strip().lower()
        host = ip_var.get().strip()
        if not host:
            messagebox.showerror("Missing IP", "Enter the console's LAN IP address.", parent=win)
            return
        try:
            port = int(port_var.get().strip() or ("6401" if ct == "x360" else "6400"))
        except ValueError:
            messagebox.showerror("Invalid port", "Port must be a whole number.", parent=win)
            return
        url = f"http://{host}:{port}" if "://" not in host else host
        try:
            config.set_console_value_in_file(settings_file, cid, "type", ct)
            config.set_console_value_in_file(settings_file, cid, "label", label_var.get().strip() or cid)
            config.set_console_value_in_file(settings_file, cid, "url", url)
            config.set_console_value_in_file(settings_file, cid, "enabled", True)
            if key_var.get().strip():
                keys.save_console_key(settings_file, key_var.get(), cid)
                key_var.set("")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Save failed", str(exc), parent=win)
            return
        if on_saved:
            on_saved(cid)
        win.destroy()

    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right", padx=(6, 0))
    ttk.Button(btns, text="Save Console Instance", command=_save).pack(side="right")


def launch_badavatar_builder_gui(oracle_dir: Path, show: Callable[[str], None]) -> None:
    """Launch the Drive-refined BadAvatar + XeUnshackle USB Builder GUI (prefer v5.0 simple-path builder)."""
    base = Path(oracle_dir)
    script = base / "badavatar_usb_builder.py"
    if not script.is_file():
        script = base / "badavatar_unshackled_builder.py"
    if not script.is_file():
        show(f"[FAIL] Builder script not found in {base}")
        return
    try:
        subprocess.Popen([sys.executable, "-I", str(script), "--gui"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        show(f"[OK] Opened BadAvatar + XeUnshackle USB Builder GUI ({script.name}).")
    except OSError as exc:
        show(f"[FAIL] Could not open BadAvatar USB Builder: {exc}")


def launch_console_builder_studio_gui(oracle_dir: Path, show: Callable[[str], None]) -> None:
    """Launch the Dark-Mode Console Builder & FTP Studio GUI (console-oracle/console_builder_gui.py)."""
    script = Path(oracle_dir) / "console_builder_gui.py"
    if not script.is_file():
        script = Path(__file__).resolve().parent.parent / "console-oracle" / "console_builder_gui.py"
    if not script.is_file():
        show(f"[FAIL] Console Builder Studio not found at {script}")
        return
    try:
        subprocess.Popen([sys.executable, "-I", str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        show(f"[OK] Opened Console Builder & FTP Studio GUI ({script.name}).")
    except OSError as exc:
        show(f"[FAIL] Could not open Console Builder Studio: {exc}")


def launch_ps4_switcher_gui() -> str:
    """Open the PS4 Custom Fork (GRLCCST01) Model Switcher & Voice Killswitch GUI cleanly."""
    root = Path(__file__).resolve().parent.parent
    code = (
        "import sys; sys.path.insert(0, " + repr(str(root)) + "); "
        "from garlic_suite.gui.ps4_model_switcher_gui import main; raise SystemExit(main())"
    )
    try:
        subprocess.Popen([sys.executable, "-I", "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "Opened PS4 Model Switcher & Voice Killswitch GUI."
    except OSError as exc:
        return f"Could not open PS4 Model Switcher GUI: {exc}"


def build_remote_deploy_card(
    parent,
    settings_now: Callable[[], Any],
    show_line: Callable[[str], None],
    colors: dict[str, str],
    *,
    default_host_getter: Callable[[str], str] | None = None,
) -> Any:
    """Build a safe LAN Remote Network Deploy panel (Xbox 360 .xex & all ethernet consoles)."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    card = ttk.LabelFrame(
        parent,
        text="Remote Network Deploy (Xbox 360 .xex & All Ethernet Consoles — Private LAN Only)",
        padding=10,
    )
    card.columnconfigure(1, weight=1)

    types = list(console_deploy.CONSOLE_DEPLOY_DEFAULTS.keys())
    ctype_var = tk.StringVar(master=card, value="x360")
    host_var = tk.StringVar(master=card, value="")
    port_var = tk.StringVar(master=card, value="21")
    rdir_var = tk.StringVar(master=card, value="/Hdd1/Apps/GarlicOracle")
    rname_var = tk.StringVar(master=card, value="x360_oracle.xex")
    lpath_var = tk.StringVar(master=card, value="")
    user_var = tk.StringVar(master=card, value="anonymous")
    pwd_var = tk.StringVar(master=card, value="")
    ps3_install_var = tk.BooleanVar(master=card, value=True)
    note_var = tk.StringVar(master=card, value="")

    def _apply_defaults(*_args) -> None:
        ct = ctype_var.get().strip().lower()
        d = console_deploy.CONSOLE_DEPLOY_DEFAULTS.get(ct) or {}
        port_var.set(str(d.get("payload_port") or d.get("ftp_port") or 21))
        rdir_var.set(str(d.get("default_remote_dir") or "/"))
        rname_var.set(str(d.get("default_filename") or ""))
        note_var.set(str(d.get("note") or ""))
        if default_host_getter and not host_var.get().strip():
            guessed = default_host_getter(ct)
            if guessed:
                host_var.set(guessed)

    ttk.Label(card, text="Console family").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=2)
    cb = ttk.Combobox(card, textvariable=ctype_var, state="readonly", values=types, width=14)
    cb.grid(row=0, column=1, sticky="w", pady=2)
    cb.bind("<<ComboboxSelected>>", _apply_defaults)

    ttk.Label(card, text="LAN IP host").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=2)
    ttk.Entry(card, textvariable=host_var, width=20).grid(row=1, column=1, sticky="ew", pady=2)

    ttk.Label(card, text="Port").grid(row=1, column=2, sticky="w", padx=(10, 4), pady=2)
    ttk.Entry(card, textvariable=port_var, width=8).grid(row=1, column=3, sticky="w", pady=2)

    ttk.Label(card, text="Remote folder").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=2)
    ttk.Entry(card, textvariable=rdir_var).grid(row=2, column=1, sticky="ew", pady=2)

    ttk.Label(card, text="Remote filename").grid(row=2, column=2, sticky="w", padx=(10, 4), pady=2)
    ttk.Entry(card, textvariable=rname_var, width=22).grid(row=2, column=3, sticky="w", pady=2)

    ttk.Label(card, text="Local artifact (.xex/.pkg/.elf)").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=2)
    lframe = ttk.Frame(card)
    lframe.grid(row=3, column=1, columnspan=3, sticky="ew", pady=2)
    ttk.Entry(lframe, textvariable=lpath_var).pack(side="left", fill="x", expand=True)

    def _pick_artifact() -> None:
        chosen = filedialog.askopenfilename(
            parent=card,
            initialdir=str(Path.home()),
            title="Select console artifact (.xex, .pkg, .elf, .bin, .xbe, .wuhb, .nro)",
        )
        if chosen:
            lpath_var.set(chosen)
            if not rname_var.get().strip():
                rname_var.set(Path(chosen).name)

    ttk.Button(lframe, text="Browse...", command=_pick_artifact).pack(side="left", padx=(6, 0))

    ttk.Label(card, text="FTP user / key").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=2)
    cred = ttk.Frame(card)
    cred.grid(row=4, column=1, columnspan=3, sticky="ew", pady=2)
    ttk.Entry(cred, textvariable=user_var, width=14).pack(side="left", padx=(0, 6))
    sec_holder, _sec_e, sec_ctrl = secret_ui.make_secret_field(cred, pwd_var, width=18)
    sec_holder.pack(side="left", fill="x", expand=True)

    ttk.Checkbutton(
        card,
        text="Also trigger PS3 webMAN /install.ps3 after upload",
        variable=ps3_install_var,
    ).grid(row=5, column=1, columnspan=3, sticky="w", pady=2)

    ttk.Label(card, textvariable=note_var, style="Muted.TLabel", wraplength=680, justify="left").grid(
        row=6, column=0, columnspan=4, sticky="w", pady=(2, 6)
    )

    events: queue.Queue = queue.Queue()

    def _run_deploy(*, dry_run: bool) -> None:
        sec_ctrl["mask_now"]()
        s = settings_now()
        if killswitch.is_engaged(s):
            show_line("[KILL] Refused remote deploy: Master Killswitch is ON.")
            return
        ct = ctype_var.get().strip().lower()
        host = host_var.get().strip() or (default_host_getter(ct) if default_host_getter else "")
        local_file = lpath_var.get().strip()
        if not host or not local_file:
            show_line("[WARN] Enter the console LAN IP and choose a local artifact file first.")
            return
        try:
            port = int(port_var.get().strip() or "0") or None
        except ValueError:
            show_line("[WARN] Port must be a whole number.")
            return
        pwd = pwd_var.get()
        if pwd:
            logs.add_secret(pwd)
        if not dry_run:
            try:
                plan = console_deploy.build_deploy_plan(
                    ct,
                    host,
                    local_file,
                    port=port,
                    remote_dir=rdir_var.get().strip(),
                    remote_filename=rname_var.get().strip(),
                    dry_run=True,
                )
            except Exception as exc:  # noqa: BLE001
                show_line(f"[FAIL] Pre-flight check failed: {exc}")
                return
            if not messagebox.askyesno(
                "Confirm LAN Remote Deploy",
                f"Deploy {plan.local_file}\n"
                f"Magic: {plan.magic} · Size: {plan.size_bytes:,} B · SHA256: {plan.sha256[:16]}...\n"
                f"Target: {plan.method}://{plan.host}:{plan.port}{plan.remote_dir}/{plan.remote_filename}\n\n"
                "Continue?",
                parent=card,
            ):
                return

        def work() -> None:
            try:
                res = console_deploy.deploy_artifact(
                    s,
                    ct,
                    host,
                    local_file,
                    port=port,
                    remote_dir=rdir_var.get().strip(),
                    remote_filename=rname_var.get().strip(),
                    username=user_var.get().strip() or "anonymous",
                    password=pwd,
                    dry_run=dry_run,
                    trigger_ps3_install=bool(ps3_install_var.get()),
                )
                events.put(f"[OK] {res.get('message')}")
            except Exception as exc:  # noqa: BLE001
                events.put(f"[FAIL] Deploy stopped: {logs.mask(str(exc))}")

        threading.Thread(target=work, daemon=True).start()

    def _poll() -> None:
        if not card.winfo_exists():
            return
        while not events.empty():
            show_line(events.get_nowait())
        card.after(200, _poll)

    btns = ttk.Frame(card)
    btns.grid(row=7, column=0, columnspan=4, sticky="w")
    ttk.Button(btns, text="Dry-Run Preview (Verify Magic & Target)", command=lambda: _run_deploy(dry_run=True)).pack(
        side="left", padx=(0, 8)
    )
    ttk.Button(btns, text="Deploy Over LAN", command=lambda: _run_deploy(dry_run=False)).pack(side="left")

    _apply_defaults()
    _poll()
    return card
