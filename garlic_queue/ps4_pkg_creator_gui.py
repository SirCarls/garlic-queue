"""Dark-Mode Tkinter GUI for PS4 Custom `.pkg` Build, Prebuilt Delivery & Safe LAN Discovery.

Fixes applied in this version:
1. Direct-to-PS4 default: Delivery Mode defaults to **Direct GoldHEN FTP (:2121)** (NOT GLK1 :8083),
   with clear labels separating Direct PS4 Delivery (GoldHEN FTP :2121 / exFAT USB) from PC-to-PC
   encrypted relays (`GLK1 :8083` / `.gpkg`).
2. Clear PS4 IP guidance & zero hardcoded personal IPs: reads `PS4_IP` env var or stays blank with
   exact instructions on where to find the PS4 IP on TV, plus **Test PS4 FTP (:2121)** and a
   strictly bounded, cancelable **Scan Home LAN (1 pass)** helper (never scans infinitely; stops
   immediately on Stop button, window close, or Master Killswitch).
3. Real delivery paths: supports (A) **Prebuilt .pkg File** direct upload, (B) compiling from a
   local **garlic-llm Repo** (`build_chat.py --custom`), and (C) standalone helper staging +
   external builder binary (`OrbisPkgTool` / `orbis-pub-cmd`), plus **Delete Staged /data/pkg/*.pkg**.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garlic_queue import build_work, ps4_pkg_builder  # noqa: E402

DARK = {
    "bg": "#1e1f22",
    "panel": "#2b2d31",
    "fg": "#e6e6e6",
    "muted": "#a0a4ab",
    "accent": "#4c8dff",
    "select": "#3a5f9e",
    "border": "#45474d",
    "disabled": "#6b6e75",
    "ok": "#2ea043",
    "warn": "#d29922",
    "bad": "#e5534b",
}
MAX_LOG_LINES = 1000

MODE_DIRECT_FTP = "Direct GoldHEN FTP (:2121 — Direct to PS4 on Home LAN)"
MODE_EXFAT_USB = "Copy to exFAT USB Stick (>4 GB .pkg — Direct to PS4)"
MODE_GLK1_RELAY = "GLK1 Mutual-Auth AEAD (:8083 — PC-to-PC Relay ONLY, NOT direct to PS4)"
MODE_SEAL_GPKG = "Seal Encrypted .gpkg Archive (Offline / Multi-PC Storage)"

DELIVERY_MODES: tuple[str, ...] = (
    MODE_DIRECT_FTP,
    MODE_EXFAT_USB,
    MODE_GLK1_RELAY,
    MODE_SEAL_GPKG,
)


def detect_local_lan_subnet() -> str | None:
    """Return the host PC's private IPv4 /24 prefix (e.g. '192.168.1'), or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            local_ip = s.getsockname()[0]
        addr = ipaddress.IPv4Address(local_ip)
        if addr.is_private and not addr.is_loopback:
            parts = local_ip.split(".")
            return ".".join(parts[:3])
    except OSError:
        pass
    return None


def scan_lan_for_ps4_once(
    subnet_prefix: str,
    *,
    ftp_port: int = 2121,
    llm_port: int = 8080,
    timeout: float = 0.25,
    stop_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """Bounded single-pass scan of hosts .1..254 in `subnet_prefix` for PS4 GoldHEN FTP :2121 or Garlic LLM :8080."""
    test_ip = ipaddress.IPv4Address(f"{subnet_prefix}.1")
    if not test_ip.is_private:
        raise ValueError(f"Refused non-private LAN subnet: {subnet_prefix}.0/24")

    found: list[dict[str, Any]] = []
    ev = stop_event or threading.Event()

    def _probe(ip_str: str) -> dict[str, Any] | None:
        if ev.is_set() or ps4_pkg_builder._killswitch_engaged():
            return None
        open_ports: list[int] = []
        for p in (int(ftp_port), int(llm_port)):
            if ev.is_set():
                return None
            try:
                with socket.create_connection((ip_str, p), timeout=timeout):
                    open_ports.append(p)
            except OSError:
                continue
        if open_ports:
            return {"ip": ip_str, "ports": open_ports}
        return None

    targets = [f"{subnet_prefix}.{i}" for i in range(1, 255)]
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs = [ex.submit(_probe, ip) for ip in targets]
        for fut in as_completed(futs):
            if ev.is_set():
                break
            res = fut.result()
            if res is not None:
                found.append(res)
    found.sort(key=lambda r: tuple(int(x) for x in r["ip"].split(".")))
    return found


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
    style.configure("Hint.TLabel", background=DARK["bg"], foreground=DARK["warn"])
    style.configure("Title.TLabel", background=DARK["bg"], foreground=DARK["fg"], font=("TkDefaultFont", 13, "bold"))
    style.configure("TButton", background=DARK["panel"], foreground=DARK["fg"], padding=(10, 5))
    style.map("TButton", background=[("disabled", DARK["bg"]), ("active", DARK["select"])])
    style.configure(
        "Big.TButton",
        font=("TkDefaultFont", 10, "bold"),
        padding=(14, 7),
        background=DARK["accent"],
        foreground="#ffffff",
    )
    style.map("Big.TButton", background=[("disabled", DARK["panel"]), ("active", DARK["select"])])
    style.configure("TEntry", fieldbackground=DARK["panel"], foreground=DARK["fg"], insertcolor=DARK["fg"])
    style.configure("TCombobox", fieldbackground=DARK["panel"], foreground=DARK["fg"], background=DARK["panel"])
    style.configure("TCheckbutton", background=DARK["bg"], foreground=DARK["fg"])


class Ps4PkgCreatorGui:
    """Dark-mode, non-blocking desktop GUI wrapper around `ps4_pkg_builder`."""

    def __init__(self, root: tk.Tk, *, default_stage_root: Path | None = None) -> None:
        self.root = root
        self.root.title("garlic-queue — PS4 Custom PKG Builder & GoldHEN FTP (:2121)")
        self.root.geometry("900x800")
        self.root.minsize(780, 640)
        _apply_dark_theme(self.root)

        base_root = Path(default_stage_root) if default_stage_root else build_work.resolve_work_dir("ps4", subdir="stage")

        self.preset_var = tk.StringVar(value="custom_garlic_llm")
        self.delivery_mode_var = tk.StringVar(value=MODE_DIRECT_FTP)
        self.stage_root_var = tk.StringVar(value=str(base_root))
        self.title_id_var = tk.StringVar(value="GRLCCST01")
        self.app_title_var = tk.StringVar(value="Garlic LLM Custom Multi-Model")
        self.llm_port_var = tk.StringVar(value=str(ps4_pkg_builder.DEFAULT_LLM_PORT))
        self.helper_port_var = tk.StringVar(value=str(ps4_pkg_builder.DEFAULT_HELPER_PORT))
        self.include_helper_var = tk.BooleanVar(value=True)
        self.blocked_ids_var = tk.StringVar(value="")
        self.prebuilt_pkg_var = tk.StringVar(value="")
        self.garlic_repo_var = tk.StringVar(value="")
        self.extra_file_var = tk.StringVar(value="")
        self.builder_bin_var = tk.StringVar(value="")
        self.out_dir_var = tk.StringVar(value=str(base_root.parent / "pkg_out"))
        self.usb_dest_var = tk.StringVar(value="")
        self.run_builder_var = tk.BooleanVar(value=False)

        # Zero hardcoded personal IP: reads PS4_IP env var or prompts user clearly
        self.ps4_host_var = tk.StringVar(value=os.environ.get("PS4_IP", "").strip())
        self.host_label_var = tk.StringVar(value="PS4 Console IP (LAN):")
        self.mode_note_var = tk.StringVar(value="")
        self.ftp_port_var = tk.StringVar(value=str(ps4_pkg_builder.DEFAULT_FTP_PORT))
        self.secure_port_var = tk.StringVar(value=str(ps4_pkg_builder.DEFAULT_SECURE_TUNNEL_PORT))
        self.ftp_remote_var = tk.StringVar(value="/data/pkg/Garlic-LLM-Custom.pkg")
        self.ps3_url_var = tk.StringVar(value="")
        self.x360_url_var = tk.StringVar(value="")
        self.pc_url_var = tk.StringVar(value="http://127.0.0.1:8083")
        self._suite_oracles: dict[str, str] = {}
        self._load_suite_defaults()

        self._busy = False
        self._log_lines = 0
        self._scan_stop = threading.Event()
        self._action_buttons: list[ttk.Button] = []
        self._stop_scan_btn: ttk.Button | None = None
        self._helper_port_entry: ttk.Entry | None = None
        self._host_entry: ttk.Entry | None = None
        self._ftp_port_entry: ttk.Entry | None = None
        self._ftp_remote_entry: ttk.Entry | None = None
        self._secure_port_entry: ttk.Entry | None = None
        self._usb_dest_entry: ttk.Entry | None = None

        self._build_ui()
        self.root.bind("<Destroy>", lambda _e: self._scan_stop.set(), add="+")

    def _build_ui(self) -> None:
        pad = {"padx": 8, "pady": 3}
        frm = ttk.Frame(self.root, padding=14)
        frm.pack(fill=tk.BOTH, expand=True)
        frm.columnconfigure(1, weight=1)

        ttk.Label(frm, text="PS4 Custom .pkg Builder & Direct GoldHEN Delivery", style="Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 2)
        )
        ttk.Label(
            frm,
            text=(
                "Direct to PS4: use GoldHEN FTP (:2121 -> /data/pkg/) on your private LAN or an exFAT USB drive. "
                "GLK1 (:8083) encryption is ONLY for PC-to-PC relays — a PS4 does not run GLK1 natively."
            ),
            style="Muted.TLabel",
            wraplength=840,
            justify="left",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 6))

        ttk.Label(frm, text="Build Preset:").grid(row=2, column=0, sticky="w", **pad)
        preset_cb = ttk.Combobox(
            frm,
            textvariable=self.preset_var,
            state="readonly",
            values=sorted(ps4_pkg_builder.PS4_BUILD_PRESETS),
        )
        preset_cb.grid(row=2, column=1, sticky="ew", **pad)
        preset_cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_preset())
        ttk.Button(frm, text="Apply Preset", command=self._apply_preset).grid(row=2, column=2, **pad)

        ttk.Label(frm, text="Delivery Mode:").grid(row=3, column=0, sticky="w", **pad)
        mode_cb = ttk.Combobox(
            frm,
            textvariable=self.delivery_mode_var,
            state="readonly",
            values=DELIVERY_MODES,
        )
        mode_cb.grid(row=3, column=1, columnspan=2, sticky="ew", **pad)
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: self._sync_delivery_mode_state())

        ttk.Label(frm, textvariable=self.mode_note_var, style="Hint.TLabel", wraplength=840, justify="left").grid(
            row=4, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4)
        )

        # Prominent Console IP row with Test FTP + Bounded Scan buttons
        ttk.Label(frm, textvariable=self.host_label_var, font=("TkDefaultFont", 9, "bold")).grid(row=5, column=0, sticky="w", **pad)
        host_bar = ttk.Frame(frm)
        host_bar.grid(row=5, column=1, columnspan=2, sticky="ew", **pad)
        host_bar.columnconfigure(0, weight=1)
        self._host_entry = ttk.Entry(host_bar, textvariable=self.ps4_host_var, width=24)
        self._host_entry.grid(row=0, column=0, sticky="ew")
        b_test_ftp = ttk.Button(host_bar, text="Test PS4 FTP (:2121)", command=self.on_test_ps4_ftp_async)
        b_test_ftp.grid(row=0, column=1, padx=(6, 0))
        b_scan = ttk.Button(host_bar, text="Scan LAN Once", command=self.on_scan_lan_once_async)
        b_scan.grid(row=0, column=2, padx=(6, 0))
        self._stop_scan_btn = ttk.Button(host_bar, text="Stop Scan", command=self._cancel_scan)
        self._stop_scan_btn.grid(row=0, column=3, padx=(6, 0))
        self._stop_scan_btn.state(["disabled"])
        self._action_buttons.extend([b_test_ftp, b_scan])

        ttk.Label(
            frm,
            text=(
                "Where to find your PS4 IP: PS4 Settings -> Network -> View Connection Status, "
                "or enable GoldHEN -> Server Settings -> Enable FTP Server (shows IP:2121). Enter IP only (e.g. 192.168.1.20)."
            ),
            style="Muted.TLabel",
            wraplength=840,
            justify="left",
        ).grid(row=6, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 4))

        rows = [
            ("Prebuilt .pkg File (opt):", self.prebuilt_pkg_var, self._browse_prebuilt_pkg),
            ("garlic-llm Repo (opt):", self.garlic_repo_var, self._browse_garlic_repo),
            ("Title ID (9 chars):", self.title_id_var, None),
            ("App Title:", self.app_title_var, None),
            ("GoldHEN FTP Port:", self.ftp_port_var, None),
            ("Remote FTP Path:", self.ftp_remote_var, None),
            ("exFAT USB Folder:", self.usb_dest_var, self._browse_usb_dest),
            ("GLK1 Port (PC relay):", self.secure_port_var, None),
            ("PS4 LLM / Helper Ports:", None, None),
            ("Staging Root:", self.stage_root_var, self._browse_stage_root),
            ("Builder Binary (opt):", self.builder_bin_var, self._browse_builder_bin),
            ("Output Dir:", self.out_dir_var, self._browse_out_dir),
        ]

        row_idx = 7
        for label_text, var, cmd in rows:
            ttk.Label(frm, text=label_text).grid(row=row_idx, column=0, sticky="w", **pad)
            if label_text == "PS4 LLM / Helper Ports:":
                pf = ttk.Frame(frm)
                pf.grid(row=row_idx, column=1, columnspan=2, sticky="ew", **pad)
                ttk.Label(pf, text="LLM :").pack(side=tk.LEFT)
                ttk.Entry(pf, textvariable=self.llm_port_var, width=8).pack(side=tk.LEFT, padx=(4, 12))
                ttk.Label(pf, text="Helper :").pack(side=tk.LEFT)
                self._helper_port_entry = ttk.Entry(pf, textvariable=self.helper_port_var, width=8)
                self._helper_port_entry.pack(side=tk.LEFT, padx=(4, 12))
                ttk.Label(pf, text="Extra Blocked IDs:").pack(side=tk.LEFT)
                ttk.Entry(pf, textvariable=self.blocked_ids_var, width=22).pack(side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True)
            else:
                entry = ttk.Entry(frm, textvariable=var, width=48)
                entry.grid(row=row_idx, column=1, sticky="ew", **pad)
                if label_text == "GoldHEN FTP Port:":
                    self._ftp_port_entry = entry
                elif label_text == "Remote FTP Path:":
                    self._ftp_remote_entry = entry
                elif label_text == "GLK1 Port (PC relay):":
                    self._secure_port_entry = entry
                elif label_text == "exFAT USB Folder:":
                    self._usb_dest_entry = entry
                if cmd is not None:
                    ttk.Button(frm, text="Browse...", command=cmd).grid(row=row_idx, column=2, **pad)
            row_idx += 1

        chk_frame = ttk.Frame(frm)
        chk_frame.grid(row=row_idx, column=0, columnspan=3, sticky="w", pady=(4, 4))
        ttk.Checkbutton(
            chk_frame,
            text="Include :8082 helper config (yields Not assessed when LLM busy)",
            variable=self.include_helper_var,
            command=self._sync_helper_port_state,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(
            chk_frame,
            text="Run external builder binary after staging",
            variable=self.run_builder_var,
        ).pack(side=tk.LEFT)
        row_idx += 1

        btn_frame = ttk.Frame(frm)
        btn_frame.grid(row=row_idx, column=0, columnspan=3, sticky="ew", pady=(6, 6))
        b_auto = ttk.Button(
            btn_frame,
            text="Build / Deliver .pkg",
            style="Big.TButton",
            command=self.on_build_and_ftp_async,
        )
        b_auto.pack(side=tk.LEFT, padx=(0, 8))
        b_stage = ttk.Button(btn_frame, text="Stage / Build Only", command=self.on_stage_or_build_async)
        b_stage.pack(side=tk.LEFT, padx=(0, 8))
        b_clean = ttk.Button(btn_frame, text="Delete Staged /data/pkg/*.pkg", command=self.on_cleanup_remote_async)
        b_clean.pack(side=tk.LEFT, padx=(0, 8))
        b_oracle = ttk.Button(btn_frame, text="Check PS4 & Oracles", command=self.on_check_oracles_async)
        b_oracle.pack(side=tk.LEFT, padx=(0, 8))
        b_probe = ttk.Button(btn_frame, text="Probe Tools", command=self.on_probe_tools)
        b_probe.pack(side=tk.LEFT)
        self._action_buttons.extend([b_auto, b_stage, b_clean, b_oracle, b_probe])
        row_idx += 1

        frm.rowconfigure(row_idx, weight=1)
        self.log_text = tk.Text(
            frm,
            height=9,
            wrap=tk.WORD,
            background=DARK["panel"],
            foreground=DARK["fg"],
            insertbackground=DARK["fg"],
            relief="flat",
            font=("TkFixedFont", 9),
            padx=8,
            pady=6,
        )
        self.log_text.grid(row=row_idx, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
        self._sync_helper_port_state()
        self._sync_delivery_mode_state()

    def _sync_delivery_mode_state(self) -> None:
        mode = self.delivery_mode_var.get()
        is_ftp = mode == MODE_DIRECT_FTP
        is_usb = mode == MODE_EXFAT_USB
        is_glk1 = mode == MODE_GLK1_RELAY
        if is_ftp:
            self.host_label_var.set("PS4 Console IP (LAN):")
            self.mode_note_var.set(
                "GoldHEN FTP (:2121) transfers plaintext TCP on your private LAN -> /data/pkg/. "
                "Keep PS4 awake, ensure >=2x free HDD space, install from Package Installer (HDD/All), then delete staged .pkg."
            )
        elif is_usb:
            self.host_label_var.set("PS4 Console IP (optional):")
            self.mode_note_var.set(
                "Copies .pkg to the root of a pre-formatted exFAT USB stick (never formats or deletes existing files)."
            )
        elif is_glk1:
            self.host_label_var.set("Target PC IP (NOT PS4):")
            self.mode_note_var.set(
                "GLK1 (:8083) is encrypted PC-to-PC transport (HMAC-SHA256 + BLAKE2b-512 AEAD). "
                "A PS4 does NOT listen on :8083 — enter the receiving PC's LAN IP running AuthenticatedLanServer."
            )
        else:
            self.host_label_var.set("Target IP (unused):")
            self.mode_note_var.set(
                "Encrypts the .pkg into a local .gpkg archive (GLKPKG01) using your garlic-queue secret key."
            )

        for widget, enabled in (
            (self._ftp_port_entry, is_ftp),
            (self._ftp_remote_entry, is_ftp),
            (self._usb_dest_entry, is_usb),
            (self._secure_port_entry, is_glk1),
        ):
            if widget is not None:
                widget.state(["!disabled"] if enabled else ["disabled"])

    def _load_suite_defaults(self) -> None:
        """Populate PS4 IP & suite oracle endpoints (PS3/X360/PC/PS2/Xbox) from garlic-queue settings if present."""
        try:
            from garlic_queue import config, consoles
            import urllib.parse

            s = config.load()
            found = consoles.consoles(s)
            for key, info in (found or {}).items():
                url = str((info or {}).get("url") or "").strip()
                if not url:
                    continue
                self._suite_oracles[str(key)] = url
                if key == "ps3" and not self.ps3_url_var.get().strip():
                    self.ps3_url_var.set(url)
                elif key == "x360" and not self.x360_url_var.get().strip():
                    self.x360_url_var.set(url)
                elif key in ("pc", "pc_x86") and not self.pc_url_var.get().strip():
                    self.pc_url_var.set(url)
            if not self.ps4_host_var.get().strip():
                base = str(getattr(s, "base_url", "") or "").strip()
                sname = str(getattr(s, "server_name", "") or "").lower()
                if base and ("ps4" in sname or "garlic" in sname):
                    host = urllib.parse.urlparse(base).hostname or ""
                    if host and ps4_pkg_builder.is_private_or_loopback_host(host):
                        self.ps4_host_var.set(host)
        except Exception:  # noqa: BLE001
            pass

    def _collect_network_oracles(self) -> dict[str, str]:
        nets = dict(self._suite_oracles)
        for k, v in (
            ("ps3", self.ps3_url_var.get().strip()),
            ("x360", self.x360_url_var.get().strip()),
            ("pc_x86", self.pc_url_var.get().strip()),
        ):
            if v:
                nets[k] = v
        return nets

    def _apply_preset(self) -> None:
        key = self.preset_var.get().strip()
        p = ps4_pkg_builder.PS4_BUILD_PRESETS.get(key)
        if not p:
            return
        self.title_id_var.set(p["title_id"])
        self.app_title_var.set(p["app_title"])
        self.llm_port_var.set(str(p["llm_port"]))
        self.helper_port_var.set(str(p["helper_port"]))
        self.include_helper_var.set(bool(p["include_helper"]))
        self.ftp_remote_var.set(p["remote_ftp_path"])
        self._sync_helper_port_state()
        self._append_log(f"[PRESET] {key}: {p['note']}")

    def _sync_helper_port_state(self) -> None:
        if self._helper_port_entry is not None:
            self._helper_port_entry.state(["!disabled"] if self.include_helper_var.get() else ["disabled"])

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn in self._action_buttons:
            btn.state(["disabled"] if busy else ["!disabled"])

    def _append_log(self, msg: str) -> None:
        self.log_text.insert(tk.END, msg + "\n")
        self._log_lines += 1
        if self._log_lines > MAX_LOG_LINES:
            self.log_text.delete("1.0", "201.0")
            self._log_lines = max(0, self._log_lines - 200)
        self.log_text.see(tk.END)

    def _log_safe(self, msg: str) -> None:
        try:
            self.root.after(0, lambda m=msg: self._append_log(m))
        except tk.TclError:
            pass

    def _cancel_scan(self) -> None:
        self._scan_stop.set()
        self._append_log("[NOTE] Stopping LAN scan...")

    def _browse_prebuilt_pkg(self) -> None:
        chosen = filedialog.askopenfilename(
            initialdir=str(Path.cwd()),
            filetypes=[("PS4 Package", "*.pkg"), ("All files", "*.*")],
        )
        if chosen:
            self.prebuilt_pkg_var.set(chosen)
            self.ftp_remote_var.set(f"/data/pkg/{Path(chosen).name}")

    def _browse_garlic_repo(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.garlic_repo_var.get() or str(Path.cwd()))
        if chosen:
            self.garlic_repo_var.set(chosen)

    def _browse_usb_dest(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.usb_dest_var.get() or str(Path.cwd()))
        if chosen:
            self.usb_dest_var.set(chosen)

    def _browse_stage_root(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.stage_root_var.get() or str(Path.cwd()))
        if chosen:
            self.stage_root_var.set(chosen)

    def _browse_out_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.out_dir_var.get() or str(Path.cwd()))
        if chosen:
            self.out_dir_var.set(chosen)

    def _browse_builder_bin(self) -> None:
        chosen = filedialog.askopenfilename(initialdir=str(Path.cwd()))
        if chosen:
            self.builder_bin_var.set(chosen)

    def on_probe_tools(self) -> dict[str, str | None]:
        found = ps4_pkg_builder.probe_pkg_builder_tools()
        self._append_log(f"Builder tools on PATH: {json.dumps(found)}")
        return found

    def _parse_int_field(self, raw: str, label: str) -> int:
        cleaned = (raw or "").strip()
        try:
            return int(cleaned)
        except ValueError as exc:
            raise ValueError(f"{label} must be a valid integer; got {raw!r}.") from exc

    def _collect_stage_kwargs(self) -> dict[str, Any]:
        llm_port = self._parse_int_field(self.llm_port_var.get(), "PS4 LLM Port")
        helper_port = (
            self._parse_int_field(self.helper_port_var.get(), "PS4 Helper Port")
            if (self.include_helper_var.get() and self.helper_port_var.get().strip())
            else None
        )
        blocked = [tok.strip() for tok in self.blocked_ids_var.get().split(",") if tok.strip()]
        extra = [self.extra_file_var.get().strip()] if self.extra_file_var.get().strip() else []
        builder_bin = self.builder_bin_var.get().strip() or None
        return {
            "stage_root": self.stage_root_var.get().strip() or "data/ps4_pkg_stage",
            "title_id": self.title_id_var.get().strip(),
            "app_title": self.app_title_var.get().strip(),
            "llm_port": llm_port,
            "helper_port": helper_port,
            "include_helper": self.include_helper_var.get(),
            "blocked_title_ids": blocked,
            "extra_files": extra,
            "run_builder": self.run_builder_var.get(),
            "builder_bin": builder_bin,
            "out_dir": self.out_dir_var.get().strip() or None,
        }

    def on_test_ps4_ftp_async(self) -> None:
        if self._busy:
            return
        host = self.ps4_host_var.get().strip()
        if not host or not ps4_pkg_builder.is_private_or_loopback_host(host):
            self._append_log(
                "[ERROR] Enter your PS4's private LAN IPv4 first (PS4 Settings -> Network -> View Connection Status)."
            )
            return
        try:
            ftp_port = self._parse_int_field(self.ftp_port_var.get(), "GoldHEN FTP Port")
        except ValueError as exc:
            self._append_log(f"[ERROR] {exc}")
            return
        self._set_busy(True)
        self._append_log(f"--- Testing GoldHEN FTP on {host}:{ftp_port} ---")

        def work() -> None:
            try:
                import ftplib
                with ftplib.FTP() as ftp:
                    banner = ftp.connect(host, ftp_port, timeout=4.0)
                    ftp.login("anonymous", "")
                self._log_safe(f"[OK] GoldHEN FTP reachable at {host}:{ftp_port} ({banner.strip()})")
            except Exception as exc:  # noqa: BLE001
                self._log_safe(
                    f"[FAIL] Cannot reach FTP at {host}:{ftp_port} ({type(exc).__name__}: {exc}). "
                    "Enable Settings -> GoldHEN -> Server Settings -> Enable FTP Server on the PS4."
                )
            finally:
                try:
                    self.root.after(0, lambda: self._set_busy(False))
                except tk.TclError:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def on_scan_lan_once_async(self) -> None:
        if self._busy:
            return
        prefix = detect_local_lan_subnet()
        if not prefix:
            self._append_log("[WARN] Could not auto-detect private LAN /24 subnet; enter your PS4 IP manually.")
            return
        try:
            ftp_port = self._parse_int_field(self.ftp_port_var.get(), "GoldHEN FTP Port")
            llm_port = self._parse_int_field(self.llm_port_var.get(), "PS4 LLM Port")
        except ValueError as exc:
            self._append_log(f"[ERROR] {exc}")
            return

        self._scan_stop.clear()
        self._set_busy(True)
        if self._stop_scan_btn is not None:
            self._stop_scan_btn.state(["!disabled"])
        self._append_log(f"--- Single-pass bounded scan of {prefix}.1..254 for PS4 (:2121 / :8080) ---")

        def work() -> None:
            try:
                hits = scan_lan_for_ps4_once(prefix, ftp_port=ftp_port, llm_port=llm_port, stop_event=self._scan_stop)
                if not hits:
                    self._log_safe(
                        f"[NOTE] No hosts answered on :{ftp_port} or :{llm_port} in {prefix}.0/24. "
                        "Make sure GoldHEN FTP Server is enabled or Garlic LLM is open, or type your PS4 IP manually."
                    )
                else:
                    for h in hits:
                        self._log_safe(f"[FOUND] {h['ip']} open ports: {h['ports']}")
                    if not self.ps4_host_var.get().strip():
                        first_ip = hits[0]["ip"]
                        self.root.after(0, lambda ip=first_ip: self.ps4_host_var.set(ip))
                        self._log_safe(f"[OK] Auto-filled PS4 Console IP -> {first_ip}")
            except Exception as exc:  # noqa: BLE001
                self._log_safe(f"[FAIL] Scan error: {exc}")
            finally:
                def _done() -> None:
                    self._set_busy(False)
                    if self._stop_scan_btn is not None:
                        self._stop_scan_btn.state(["disabled"])
                try:
                    self.root.after(0, _done)
                except tk.TclError:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def on_cleanup_remote_async(self) -> None:
        if self._busy:
            return
        host = self.ps4_host_var.get().strip()
        remote = self.ftp_remote_var.get().strip()
        if not host:
            self._append_log("[ERROR] Enter your PS4 Console IP first.")
            return
        try:
            ftp_port = self._parse_int_field(self.ftp_port_var.get(), "GoldHEN FTP Port")
        except ValueError as exc:
            self._append_log(f"[ERROR] {exc}")
            return
        if not messagebox.askyesno("Confirm Cleanup", f"Delete {remote} on {host}:{ftp_port}?", parent=self.root):
            return
        self._set_busy(True)

        def work() -> None:
            try:
                res = ps4_pkg_builder.cleanup_remote_pkg_via_ftp(host, remote, port=ftp_port)
                self._log_safe(f"[OK] Deleted staged PKG: {res['deleted']}")
            except Exception as exc:  # noqa: BLE001
                self._log_safe(f"[FAIL] Cleanup failed: {exc}")
            finally:
                try:
                    self.root.after(0, lambda: self._set_busy(False))
                except tk.TclError:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def on_stage_or_build_async(self) -> None:
        if self._busy:
            return
        try:
            kw = self._collect_stage_kwargs()
        except ValueError as exc:
            self._append_log(f"[ERROR] {exc}")
            return
        self._set_busy(True)
        self._append_log("--- Staging / Building PS4 .pkg in background ---")

        def work() -> None:
            try:
                res = ps4_pkg_builder.stage_custom_pkg(**kw)
                self._log_safe(
                    f"[OK] Staged {res['plan']['title_id']} (binary_sfo={res['binary_sfo_present']}) "
                    f"-> {res['plan']['stage_dir']}"
                )
            except Exception as exc:  # noqa: BLE001
                self._log_safe(f"[FAIL] {exc}")
            finally:
                try:
                    self.root.after(0, lambda: self._set_busy(False))
                except tk.TclError:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def on_check_oracles_async(self) -> None:
        if self._busy:
            return
        host = self.ps4_host_var.get().strip()
        try:
            lport = self._parse_int_field(self.llm_port_var.get(), "PS4 LLM Port")
            hport = self._parse_int_field(self.helper_port_var.get(), "PS4 Helper Port")
        except ValueError as exc:
            self._append_log(f"[ERROR] {exc}")
            return
        nets = self._collect_network_oracles()
        self._set_busy(True)
        self._append_log(f"--- Checking PS4 ({host or 'unset'}) & Network Oracles ---")

        def work() -> None:
            try:
                rep = ps4_pkg_builder.assess_ps4_and_network_oracles(
                    ps4_host=host, llm_port=lport, helper_port=hport, network_oracles=nets
                )
                self._log_safe(json.dumps(rep, indent=2))
            except Exception as exc:  # noqa: BLE001
                self._log_safe(f"[FAIL] Oracle check error: {exc}")
            finally:
                try:
                    self.root.after(0, lambda: self._set_busy(False))
                except tk.TclError:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def on_build_and_ftp_async(self) -> None:
        if self._busy:
            return
        try:
            kw = self._collect_stage_kwargs()
            ftp_port = self._parse_int_field(self.ftp_port_var.get(), "GoldHEN FTP Port")
            secure_port = self._parse_int_field(self.secure_port_var.get(), "GLK1 AEAD Port")
        except ValueError as exc:
            self._append_log(f"[ERROR] {exc}")
            return
        mode = self.delivery_mode_var.get()
        host = self.ps4_host_var.get().strip()
        remote = self.ftp_remote_var.get().strip()
        prebuilt = self.prebuilt_pkg_var.get().strip()
        repo_dir = self.garlic_repo_var.get().strip()
        usb_dest = self.usb_dest_var.get().strip()

        if mode in (MODE_DIRECT_FTP, MODE_GLK1_RELAY) and not host:
            self._append_log(
                "[ERROR] Enter the target private LAN IP first. "
                "(For PS4: Settings -> Network -> View Connection Status, or GoldHEN FTP popup.)"
            )
            return
        if mode == MODE_EXFAT_USB and (not usb_dest or not Path(usb_dest).is_dir()):
            self._append_log("[ERROR] Pick an existing mounted exFAT USB folder first.")
            return
        if not messagebox.askyesno(
            "Confirm Build & Delivery",
            f"Mode: {mode}\nTarget: {host or usb_dest or 'local'}\n\nProceed?",
            parent=self.root,
        ):
            return

        self._set_busy(True)
        self._append_log(f"--- Build / Delivery: {mode} ---")

        def work() -> None:
            try:
                nets = self._collect_network_oracles()
                if mode == MODE_DIRECT_FTP and host:
                    oracle_rep = ps4_pkg_builder.assess_ps4_and_network_oracles(
                        ps4_host=host,
                        llm_port=kw["llm_port"],
                        helper_port=kw["helper_port"] or 8082,
                        network_oracles=nets,
                    )
                    if not oracle_rep["ps4"].get("safe_for_ftp_deploy", True):
                        self._log_safe("[WARN] PS4 Garlic-LLM is busy or host blocked; aborting network push cleanly.")
                        for w in oracle_rep.get("warnings", []):
                            self._log_safe(" ! " + w)
                        return
                    for oname, oinfo in (oracle_rep.get("network_oracles") or {}).items():
                        self._log_safe(f"[ORACLE] {oname}: {'reachable' if oinfo.get('reachable') else 'offline'} ({oinfo.get('url', '')})")

                out_pkg: Path | None = None
                if prebuilt:
                    p = Path(prebuilt).expanduser().resolve()
                    if not p.is_file():
                        self._log_safe(f"[FAIL] Prebuilt .pkg not found: {p}")
                        return
                    out_pkg = p
                    self._log_safe(f"[OK] Using prebuilt .pkg -> {out_pkg.name}")
                elif repo_dir and (Path(repo_dir) / "build_chat.py").is_file():
                    repo_p = Path(repo_dir).expanduser().resolve()
                    try:
                        from tools.apply_garlic_custom_fork import patch_garlic_llm_repo
                        pr = patch_garlic_llm_repo(repo_p, dry_run=False)
                        if pr.get("ok"):
                            self._log_safe("[OK] Custom GRLCCST01 fork patches verified/applied.")
                    except Exception as pexc:  # noqa: BLE001
                        self._log_safe(f"[WARN] Fork patch helper skipped: {pexc}")
                    self._log_safe(f"[BUILD] Running build_chat.py --custom inside {repo_p} ...")
                    proc = subprocess.run(
                        [sys.executable, str(repo_p / "build_chat.py"), "--custom"],
                        cwd=str(repo_p),
                        capture_output=True,
                        text=True,
                        timeout=1800,
                    )
                    if proc.returncode != 0:
                        self._log_safe(f"[FAIL] build_chat.py failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-500:]}")
                        return
                    if hasattr(ps4_pkg_builder, "find_compiled_pkg"):
                        out_pkg = ps4_pkg_builder.find_compiled_pkg(search_dirs=[repo_p / "build" / "chat", repo_p / "build"])
                else:
                    res = ps4_pkg_builder.stage_custom_pkg(**kw)
                    self._log_safe(f"[OK] Staged {res['plan']['title_id']} (binary_sfo={res['binary_sfo_present']})")
                    cand = Path(res["plan"]["out_pkg_path"])
                    if cand.is_file():
                        out_pkg = cand

                if out_pkg is None or not out_pkg.is_file():
                    self._log_safe(
                        "[NOTE] No compiled .pkg available yet. Either pick an existing .pkg in 'Prebuilt .pkg File', "
                        "set 'garlic-llm Repo', or configure 'Builder Binary' + tick 'Run external builder binary'."
                    )
                    return

                if mode == MODE_GLK1_RELAY:
                    up = ps4_pkg_builder.deliver_pkg_authenticated_lan(
                        out_pkg, host, port=secure_port, dry_run=False
                    )
                    self._log_safe(
                        f"[OK] Encrypted GLK1 PC-to-PC transfer complete ({up['size_bytes']:,} B, key_id={up['key_id']}) -> {up['endpoint']}"
                    )
                elif mode == MODE_SEAL_GPKG:
                    sealed = ps4_pkg_builder.seal_pkg_for_safe_storage_or_transfer(
                        out_pkg, title_id=kw["title_id"]
                    )
                    self._log_safe(
                        f"[OK] Sealed encrypted .gpkg ({sealed['sealed_bytes']:,} B, key_id={sealed['key_id']}) -> {sealed['sealed_path']}"
                    )
                elif mode == MODE_EXFAT_USB:
                    dst = Path(usb_dest).expanduser().resolve() / out_pkg.name
                    shutil.copyfile(out_pkg, dst)
                    self._log_safe(f"[OK] Copied {out_pkg.name} -> {dst} (exFAT USB; never formatted drive).")
                else:
                    up = ps4_pkg_builder.deliver_pkg_via_ftp(
                        out_pkg, host, port=ftp_port, remote_path=remote, dry_run=False
                    )
                    self._log_safe(f"[OK] Uploaded {up['size_bytes']:,} bytes -> {up['uploaded']} ({up.get('size_verification', 'OK')})")
                    if nets:
                        try:
                            synced = ps4_pkg_builder.sync_oracles_manifest_via_ftp(host, nets, port=ftp_port)
                            self._log_safe(f"[OK] Synced {len(synced['oracles'])} suite oracle(s) -> {synced['target']}")
                        except Exception as oexc:  # noqa: BLE001
                            self._log_safe(f"[WARN] Could not sync /data/garlic_custom/oracles.json: {oexc}")
                    self._log_safe(" [SECURITY] " + up["security_notice"])
                    for step in up.get("post_install_steps", []):
                        self._log_safe(" " + step)
            except Exception as exc:  # noqa: BLE001
                self._log_safe(f"[FAIL] {exc}")
            finally:
                try:
                    self.root.after(0, lambda: self._set_busy(False))
                except tk.TclError:
                    pass

        threading.Thread(target=work, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    _ = argv
    root = tk.Tk()
    Ps4PkgCreatorGui(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
