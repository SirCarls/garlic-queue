"""5-Year-Old-Easy Dark-Mode Setup, Secret Key & Encrypted Console/LLM/Agent Studio (`easy_connect_gui.py`)."""
from __future__ import annotations

import ctypes
import json
from pathlib import Path
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import easy_connect, secret_ui  # noqa: E402

DARK = {
    "bg": "#1e1f22",
    "panel": "#2b2d31",
    "fg": "#e6e6e6",
    "muted": "#a0a4ab",
    "accent": "#4c8dff",
    "select": "#3a5f9e",
    "border": "#45474d",
    "ok": "#2ea043",
    "warn": "#d29922",
}


def _apply_dark_theme(root: tk.Tk) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(background=DARK["bg"])
    style.configure(
        ".",
        background=DARK["bg"],
        foreground=DARK["fg"],
        fieldbackground=DARK["panel"],
        bordercolor=DARK["border"],
        selectbackground=DARK["select"],
        selectforeground=DARK["fg"],
    )
    style.configure("TFrame", background=DARK["bg"])
    style.configure("TLabel", background=DARK["bg"], foreground=DARK["fg"])
    style.configure("Muted.TLabel", background=DARK["bg"], foreground=DARK["muted"])
    style.configure("Title.TLabel", background=DARK["bg"], foreground=DARK["fg"], font=("TkDefaultFont", 14, "bold"))
    style.configure("Step.TLabel", background=DARK["bg"], foreground=DARK["accent"], font=("TkDefaultFont", 11, "bold"))
    style.configure("TButton", background=DARK["panel"], foreground=DARK["fg"], padding=(10, 5))
    style.configure("Big.TButton", font=("TkDefaultFont", 10, "bold"), padding=(14, 7), background=DARK["accent"], foreground="#ffffff")
    style.configure("TEntry", fieldbackground=DARK["panel"], foreground=DARK["fg"], insertcolor=DARK["fg"])
    style.configure("TCombobox", fieldbackground=DARK["panel"], foreground=DARK["fg"], background=DARK["panel"])


class EasyConnectStudioGui:
    """5-year-old-easy setup, key, and encrypted delivery studio."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("garlic-queue — Easy Setup, Secret Key & Encrypted Delivery")
        self.root.geometry("820x700")
        self.root.minsize(720, 560)
        _apply_dark_theme(self.root)

        self.key_badge_var = tk.StringVar(value="Checking secret key...")
        self.custom_key_var = tk.StringVar(value="")
        self.client_var = tk.StringVar(value="ps4")
        self.target_var = tk.StringVar(value="ps4")
        self.title_id_var = tk.StringVar(value="GRLCCST01")
        self.stage_dir_var = tk.StringVar(value=str(Path.cwd() / "data" / "easy_stage"))
        self.artifact_var = tk.StringVar(value="")
        self.host_var = tk.StringVar(value="192.168.1.20")
        self.port_var = tk.StringVar(value="8083")
        self.send_net_var = tk.BooleanVar(value=False)

        self._build_ui()
        self._refresh_key_badge()
        self._show_client_steps()

    def _build_ui(self) -> None:
        pad = {"padx": 8, "pady": 4}
        frm = ttk.Frame(self.root, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)
        frm.columnconfigure(1, weight=1)

        ttk.Label(frm, text="garlic-queue Easy Setup & Encrypted Delivery", style="Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w"
        )
        ttk.Label(
            frm,
            text="1. Make your secret key   ->   2. Pick your console/AI/agent   ->   3. Build & send encrypted!",
            style="Muted.TLabel",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(frm, text="Step 1: Your Secret Key (Locks all network traffic)", style="Step.TLabel").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(4, 2)
        )
        ttk.Label(frm, textvariable=self.key_badge_var).grid(row=3, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(frm, text="Make My Secret Key", style="Big.TButton", command=self.on_make_key).grid(
            row=3, column=2, sticky="e", **pad
        )
        ttk.Label(frm, text="Or paste key from other PC:").grid(row=4, column=0, sticky="w", **pad)
        _custom_key_entry = ttk.Entry(frm, textvariable=self.custom_key_var, show="•")
        secret_ui.attach_focus_mask(_custom_key_entry)
        _custom_key_entry.grid(row=4, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Save Pasted Key", command=self.on_save_pasted_key).grid(row=4, column=2, sticky="e", **pad)

        ttk.Label(frm, text="Step 2: Connect a Console, Local AI, Cloud API, or AI Agent", style="Step.TLabel").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(10, 2)
        )
        ttk.Label(frm, text="Choose what to connect:").grid(row=6, column=0, sticky="w", **pad)
        cb = ttk.Combobox(
            frm,
            textvariable=self.client_var,
            state="readonly",
            values=sorted(easy_connect.EasyClientConnector.CATALOG),
        )
        cb.grid(row=6, column=1, sticky="ew", **pad)
        cb.bind("<<ComboboxSelected>>", lambda _e: self._show_client_steps())
        ttk.Button(frm, text="Copy AI Agent MCP JSON", command=self.on_copy_agent_json).grid(
            row=6, column=2, sticky="e", **pad
        )

        ttk.Label(frm, text="Step 3: Build, Encrypt (.gpkg) & Send Package (.pkg / .xex / .elf / .xbe)", style="Step.TLabel").grid(
            row=7, column=0, columnspan=3, sticky="w", pady=(10, 2)
        )
        ttk.Label(frm, text="Target Console:").grid(row=8, column=0, sticky="w", **pad)
        ttk.Combobox(
            frm,
            textvariable=self.target_var,
            state="readonly",
            values=sorted(easy_connect.UniversalArtifactDeliverer.TARGET_SPECS),
        ).grid(row=8, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Browse File...", command=self._browse_artifact).grid(row=8, column=2, sticky="e", **pad)

        ttk.Label(frm, text="Package File (optional):").grid(row=9, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.artifact_var).grid(row=9, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Stage, Encrypt & Send", style="Big.TButton", command=self.on_build_and_encrypt).grid(
            row=9, column=2, sticky="e", **pad
        )

        ttk.Label(frm, text="Target LAN IP & GLK1 Port:").grid(row=10, column=0, sticky="w", **pad)
        ip_row = ttk.Frame(frm)
        ip_row.grid(row=10, column=1, columnspan=2, sticky="ew", **pad)
        ttk.Entry(ip_row, textvariable=self.host_var, width=20).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(ip_row, textvariable=self.port_var, width=8).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(
            ip_row,
            text="Also stream encrypted over GLK1 LAN now",
            variable=self.send_net_var,
        ).pack(side=tk.LEFT)

        frm.rowconfigure(11, weight=1)
        self.out_box = tk.Text(
            frm,
            height=12,
            wrap=tk.WORD,
            background=DARK["panel"],
            foreground=DARK["fg"],
            insertbackground=DARK["fg"],
            relief="flat",
            font=("TkFixedFont", 9),
            padx=8,
            pady=6,
        )
        self.out_box.grid(row=11, column=0, columnspan=3, sticky="nsew", pady=(8, 0))

    def _log(self, text: str) -> None:
        self.out_box.insert(tk.END, text + "\n")
        self.out_box.see(tk.END)

    def _refresh_key_badge(self) -> None:
        st = easy_connect.EasyKeyManager.check_key_status()
        if st.get("configured"):
            self.key_badge_var.set(f"Secret Key Ready!  Key Badge ID: [{st['key_id']}]")
        else:
            self.key_badge_var.set("No Secret Key yet — click 'Make My Secret Key' on the right!")

    def on_make_key(self) -> None:
        res = easy_connect.EasyKeyManager.save_easy_key(None)
        self._refresh_key_badge()
        self._log(f"[OK] {res['easy_tip']}")

    def on_save_pasted_key(self) -> None:
        raw = self.custom_key_var.get().strip()
        if not raw:
            self._log("[WARN] Paste a key first, or click 'Make My Secret Key'.")
            return
        try:
            res = easy_connect.EasyKeyManager.save_easy_key(raw)
            self.custom_key_var.set("")
            self._refresh_key_badge()
            self._log(f"[OK] {res['easy_tip']}")
        except ValueError as exc:
            self._log(f"[FAIL] {exc}")

    def _show_client_steps(self) -> None:
        g = easy_connect.EasyClientConnector.get_guide(self.client_var.get())
        self.out_box.delete("1.0", tk.END)
        self._log(f"=== {g['display_name']} ===")
        self._log(f"Endpoint  : {g['default_endpoint']}")
        self._log(f"Security  : {g['encryption_mode']}\n")
        for step in g["three_easy_steps"]:
            self._log("  " + step)
        self._log(f"\nQuick Command: {g['quick_command']}")
        self._log(f"Safety Rule  : {g['silicon_or_safety_note']}")

    def on_copy_agent_json(self) -> None:
        cfg = json.dumps(easy_connect.EasyClientConnector.mcp_agent_config(), indent=2)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(cfg)
            self._log("[OK] Copied AI Agent MCP JSON config to clipboard!\n" + cfg)
        except tk.TclError:
            self._log(cfg)

    def _browse_artifact(self) -> None:
        chosen = filedialog.askopenfilename(initialdir=str(Path.cwd()))
        if chosen:
            self.artifact_var.set(chosen)

    def on_build_and_encrypt(self) -> None:
        tgt = self.target_var.get().strip()
        sdir = self.stage_dir_var.get().strip()
        art = self.artifact_var.get().strip() or None
        host = self.host_var.get().strip()
        port = int(self.port_var.get().strip() or "8083")
        send_net = bool(self.send_net_var.get())

        def work() -> None:
            try:
                res = easy_connect.UniversalArtifactDeliverer.stage_seal_and_deliver(
                    target=tgt,
                    stage_dir=sdir,
                    artifact_file=art,
                    host=host,
                    port=port,
                    seal_bundle=True,
                    transmit_glk1=send_net,
                    title_id=self.title_id_var.get().strip() or "GRLCCST01",
                )
                self.root.after(0, lambda: self._log("[OK] Build & Encryption Result:\n" + json.dumps(res, indent=2)))
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, lambda: self._log(f"[FAIL] {exc}"))

        threading.Thread(target=work, daemon=True).start()


def main() -> int:
    root = tk.Tk()
    EasyConnectStudioGui(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
