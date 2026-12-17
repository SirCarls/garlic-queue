#!/usr/bin/env python3
"""Redesigned Dark-Mode Console Builder, Simple USB Path Stager & Private-LAN FTP Studio (v4.4).

Replaces cramped comboboxes & text walls with a clean 2-pane visual workflow:
- Left Sidebar: Clean console cards (Xbox 360, PS3, PS4, PS5, PS2, OG Xbox, Wii U, Switch, PC Oracle).
- Card 1 (Simple Destination Path): Type/paste ANY folder or USB drive (`E:\\`, `/media/<you>/USB360`,
  `~/Desktop/x360_usb`) or click Browse — live green/red safety badge (never locks out valid paths).
- Card 2 (Action Deck):
  * Xbox 360: 1-click Auto-Download & Build ABadAvatar v1.3-beta + XeUnshackle v1.03 (Dry-Run -> Build),
    optional xenon_oracle.elf32, plus 1-click Place Any Files/Folder onto USB/Path.
  * All Consoles: 1-click Place Any Console Files onto USB/Path (`.pkg`, `.elf`, `.xex`, `.xbe`, `.wuhb`,
    `.nro`) OR Private-LAN 1-Stream FTP Upload (Test -> Dry-Run -> Send).
- Card 3 (Readable Checklist & Compact Live Log): Clear step-by-step summary without raw JSON dumps.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.oracles.badavatar_usb_builder import (
    BadAvatarUsbBuilder,
    list_detected_usb_mounts,
    validate_destination_dir,
)
from garlic_suite.oracles.console_app_builder import APP_BUILD_RECIPES, ConsoleAppBuilder
from garlic_suite.oracles.ftp_client_manager import CONSOLE_FTP_GUIDES, ConsoleFtpClient


DARK = {
    "bg": "#12151c",
    "sidebar": "#161a23",
    "card": "#1c212c",
    "input": "#252c3b",
    "fg": "#eef2f8",
    "muted": "#9aa4b8",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "ok": "#22c55e",
    "warn": "#f59e0b",
    "danger": "#ef4444",
    "border": "#2f3747",
}

CONSOLE_CARDS: tuple[tuple[str, str, str], ...] = (
    ("x360", "Xbox 360", "ABadAvatar v1.3 + XeUnshackle + XeLL"),
    ("ps3", "PlayStation 3", "PS3HEN / CFW + webMAN FTP :21"),
    ("ps4", "PlayStation 4", "GoldHEN FTP :2121 + Garlic LLM :8080"),
    ("ps5", "PlayStation 5", "etaHEN FTP :2121 + ELF :9021"),
    ("ps2", "PlayStation 2", "FreeMCBoot USB / PS2Net FTP :21"),
    ("xbox", "Original Xbox", "Rocky5 / UnleashX FTP :21"),
    ("wiiu", "Wii U", "Aroma + FTPiiU :21 / SD"),
    ("switch", "Nintendo Switch", "Atmosphere + ftpd :5000"),
    ("pc_oracle_c11", "PC Oracle (<4 MB)", "Native C11 Loopback 127.0.0.1:8083"),
)


class ConsoleBuilderStudioModel:
    """Testable headless model backing the redesigned Dark-Mode Console Builder Studio."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.badavatar = BadAvatarUsbBuilder()
        self.ftp = ConsoleFtpClient(self.suite_root)
        self.builder = ConsoleAppBuilder(self.suite_root)

    def check_path_badge(self, dest_path: str, *, create_if_missing: bool = True) -> dict[str, Any]:
        res = validate_destination_dir(dest_path, create_if_missing=create_if_missing)
        if res.get("ok"):
            note = "Will create folder on write" if res.get("will_create") else "Ready & writable"
            return {"ok": True, "badge": f"✓ Path Safe ({note})", "path": res["path"]}
        return {"ok": False, "badge": f"✖ {res.get('error', 'Invalid path')}", "path": dest_path}

    def console_summary(self, cid: str) -> dict[str, Any]:
        rec = APP_BUILD_RECIPES[cid]
        ftp_g = CONSOLE_FTP_GUIDES.get(cid)
        return {
            "id": cid,
            "title": rec.display_name,
            "artifact": rec.output_artifact,
            "steps": list(rec.app_setup_steps),
            "has_ftp": ftp_g is not None,
            "ftp_port": ftp_g.default_port if ftp_g else 0,
            "ftp_user": ftp_g.default_user if ftp_g else "",
            "ftp_dir": ftp_g.default_remote_dir if ftp_g else "",
            "post_install": list(ftp_g.post_upload_install_steps) if ftp_g else [],
        }

    def build_and_ftp_custom_garlic_llm(
        self,
        repo_dir: str | Path,
        ps4_host: str,
        *,
        ftp_port: int = 2121,
        embed_models: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """1-button automated Custom Garlic LLM (GRLCCST01) patch -> build .pkg -> 1-stream FTP to /data/pkg/."""
        self.killswitch.assert_running()
        repo = Path(repo_dir).resolve()
        if not (repo / "build_chat.py").is_file():
            return {"ok": False, "error": f"garlic-llm build_chat.py not found in {repo}"}
        from tools.apply_garlic_custom_fork import patch_garlic_llm_repo

        patch_res = patch_garlic_llm_repo(repo, dry_run=dry_run)
        if not patch_res.get("ok"):
            return {"ok": False, "stage": "patch", "error": "Custom fork patch failed", "details": patch_res}

        cmd = [sys.executable, str(repo / "build_chat.py"), "--custom"]
        clean_embed = (embed_models or "").strip()
        if clean_embed:
            cmd.append(f"--embed-models={clean_embed}")
        pkg_path = repo / "build" / "chat" / "IV0000-GRLCCST01_00-GARLICCUSTOM0001.pkg"
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "patch": patch_res,
                "build_cmd": cmd,
                "expected_pkg": str(pkg_path),
                "ftp_target": f"ftp://{ps4_host}:{int(ftp_port)}/data/pkg/Garlic-LLM-Custom.pkg",
            }
        proc = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True)
        if proc.returncode != 0 or not pkg_path.is_file():
            return {
                "ok": False,
                "stage": "build",
                "error": (proc.stderr or proc.stdout or f"build_chat.py exited {proc.returncode}")[-600:],
            }
        ftp_res = self.ftp.upload_file(
            console_id="ps4",
            host=ps4_host,
            local_file=pkg_path,
            remote_path="/data/pkg/Garlic-LLM-Custom.pkg",
            port=int(ftp_port),
            dry_run=False,
        )
        return {"ok": bool(ftp_res.get("ok")), "pkg": str(pkg_path), "ftp": ftp_res, "patch": patch_res}


def launch_console_builder_studio(suite_root: str | Path | None = None) -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass

    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    model = ConsoleBuilderStudioModel(suite_root)
    root = tk.Tk()
    root.title("Garlic Console Builder, Simple USB Path Stager & FTP Studio (Dark Mode v4.4)")
    root.geometry("1120x740")
    root.minsize(860, 580)
    root.configure(bg=DARK["bg"])

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=DARK["bg"], foreground=DARK["fg"], fieldbackground=DARK["input"], bordercolor=DARK["border"])
    style.configure("TFrame", background=DARK["bg"])
    style.configure("TLabel", background=DARK["bg"], foreground=DARK["fg"])
    style.configure("TCheckbutton", background=DARK["card"], foreground=DARK["fg"])
    style.map("TCheckbutton", background=[("active", DARK["card"])])
    style.configure("TButton", background=DARK["input"], foreground=DARK["fg"], padding=(10, 5))
    style.map("TButton", background=[("active", DARK["accent"])], foreground=[("active", "#ffffff")])
    style.configure("Primary.TButton", background=DARK["accent"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(14, 7))
    style.map("Primary.TButton", background=[("active", DARK["accent_hover"])])
    style.configure("Danger.TButton", background=DARK["danger"], foreground="#ffffff", font=("TkDefaultFont", 10, "bold"), padding=(12, 6))
    style.configure("TEntry", fieldbackground=DARK["input"], foreground=DARK["fg"], insertcolor=DARK["fg"])
    style.configure("TCombobox", fieldbackground=DARK["input"], foreground=DARK["fg"], background=DARK["input"], arrowcolor=DARK["fg"])

    # --- Top Bar ---
    top = tk.Frame(root, bg=DARK["sidebar"], padx=14, pady=9, highlightthickness=1, highlightbackground=DARK["border"])
    top.pack(fill="x")
    tk.Label(top, text="Console Builder & Simple USB / FTP Studio", bg=DARK["sidebar"], fg=DARK["fg"], font=("TkDefaultFont", 12, "bold")).pack(side="left")
    ms_lbl = tk.Label(top, text="", bg=DARK["sidebar"], fg=DARK["ok"], font=("TkDefaultFont", 10, "bold"))
    ms_lbl.pack(side="left", padx=(18, 0))

    def _refresh_master() -> None:
        if model.killswitch.is_off():
            ms_lbl.config(text="✖ MASTER OFF (ALL WRITES BLOCKED)", fg=DARK["danger"])
        else:
            ms_lbl.config(text="● READY", fg=DARK["ok"])

    ttk.Button(top, text="Re-Arm", command=lambda: (model.killswitch.reset(), _refresh_master())).pack(side="right", padx=(6, 0))
    ttk.Button(top, text="✖ MASTER OFF", style="Danger.TButton", command=lambda: (model.killswitch.engage("console_studio"), _refresh_master())).pack(side="right")

    # --- Main Split: Left Console Sidebar | Right Clean 3-Card Workspace ---
    main_pane = tk.Frame(root, bg=DARK["bg"])
    main_pane.pack(fill="both", expand=True, padx=12, pady=12)
    main_pane.columnconfigure(1, weight=1)
    main_pane.rowconfigure(0, weight=1)

    sidebar = tk.Frame(main_pane, bg=DARK["sidebar"], width=230, padx=8, pady=8, highlightthickness=1, highlightbackground=DARK["border"])
    sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 12))
    sidebar.grid_propagate(False)
    tk.Label(sidebar, text="SELECT CONSOLE", bg=DARK["sidebar"], fg=DARK["muted"], font=("TkDefaultFont", 8, "bold")).pack(anchor="w", padx=6, pady=(2, 8))

    active_cid = tk.StringVar(value="x360")
    sidebar_btns: dict[str, tk.Button] = {}

    right = tk.Frame(main_pane, bg=DARK["bg"])
    right.grid(row=0, column=1, sticky="nsew")
    right.columnconfigure(0, weight=1)
    right.rowconfigure(3, weight=1)

    # Header inside right workspace
    hdr_lbl = tk.Label(right, text="", bg=DARK["bg"], fg=DARK["fg"], font=("TkDefaultFont", 13, "bold"), anchor="w")
    hdr_lbl.grid(row=0, column=0, sticky="ew", pady=(0, 8))

    # CARD 1: Simple Point-to-Directory / USB Path
    c1 = tk.Frame(right, bg=DARK["card"], padx=14, pady=12, highlightthickness=1, highlightbackground=DARK["border"])
    c1.grid(row=1, column=0, sticky="ew", pady=(0, 10))
    c1.columnconfigure(0, weight=1)
    tk.Label(c1, text="1. Destination USB Stick or Any Folder Path (Simple Point-to-Path)", bg=DARK["card"], fg=DARK["fg"], font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")

    detected = [m["path"] for m in list_detected_usb_mounts()]
    v_dest = tk.StringVar(value=detected[0] if detected else str(Path.home() / "Desktop" / "console_usb_ready"))
    v_create = tk.BooleanVar(value=True)
    dest_combo = ttk.Combobox(c1, textvariable=v_dest, values=detected)
    dest_combo.grid(row=1, column=0, sticky="ew", pady=(6, 4))
    ttk.Button(c1, text="Browse Folder / USB...", style="Primary.TButton", command=lambda: _pick_dest()).grid(row=1, column=1, padx=(8, 0), pady=(6, 4))
    ttk.Checkbutton(c1, text="Create folder if missing", variable=v_create).grid(row=1, column=2, padx=(10, 0), pady=(6, 4))
    path_badge = tk.Label(c1, text="", bg=DARK["card"], fg=DARK["ok"], anchor="w", font=("TkDefaultFont", 9))
    path_badge.grid(row=2, column=0, columnspan=3, sticky="w")

    def _update_path_badge(*_a) -> None:
        b = model.check_path_badge(v_dest.get(), create_if_missing=v_create.get())
        path_badge.config(text=b["badge"], fg=DARK["ok"] if b["ok"] else DARK["danger"])

    def _pick_dest() -> None:
        d = filedialog.askdirectory(title="Pick ANY USB Stick or Local Staging Folder")
        if d:
            v_dest.set(d)
            _update_path_badge()

    v_dest.trace_add("write", _update_path_badge)

    # CARD 2: Context-Aware Build / USB Place / Private-LAN FTP Deck
    c2 = tk.Frame(right, bg=DARK["card"], padx=14, pady=12, highlightthickness=1, highlightbackground=DARK["border"])
    c2.grid(row=2, column=0, sticky="ew", pady=(0, 10))
    c2.columnconfigure(1, weight=1)
    tk.Label(c2, text="2. Build, Stage to USB/Path, or Push Over LAN FTP", bg=DARK["card"], fg=DARK["fg"], font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))

    # Row A: Xbox 360 BadAvatar controls (shown cleanly when x360 selected)
    x360_bar = tk.Frame(c2, bg=DARK["card"])
    x360_bar.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 8))
    v_auto_dl = tk.BooleanVar(value=True)
    v_src_zips = tk.StringVar(value="")
    v_elf = tk.StringVar(value="")
    v_mode = tk.StringVar(value="usb")

    xr1 = tk.Frame(x360_bar, bg=DARK["card"])
    xr1.pack(fill="x", pady=2)
    ttk.Checkbutton(xr1, text="Auto-Download ABadAvatar v1.3-beta + XeUnshackle v1.03", variable=v_auto_dl).pack(side="left")
    tk.Label(xr1, text="Target:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left", padx=(14, 4))
    ttk.Combobox(xr1, textvariable=v_mode, values=("usb", "hdd", "mu0"), width=6, state="readonly").pack(side="left")

    xr2 = tk.Frame(x360_bar, bg=DARK["card"])
    xr2.pack(fill="x", pady=3)
    tk.Label(xr2, text="Local Zips (opt):", bg=DARK["card"], fg=DARK["muted"], width=14, anchor="w").pack(side="left")
    ttk.Entry(xr2, textvariable=v_src_zips).pack(side="left", fill="x", expand=True, padx=4)
    ttk.Button(xr2, text="Browse...", command=lambda: v_src_zips.set(filedialog.askdirectory(title="Folder with Local Zips") or v_src_zips.get())).pack(side="left")
    tk.Label(xr2, text="xenon.elf32 (opt):", bg=DARK["card"], fg=DARK["muted"]).pack(side="left", padx=(10, 4))
    ttk.Entry(xr2, textvariable=v_elf, width=18).pack(side="left", padx=2)
    ttk.Button(xr2, text="Pick...", command=lambda: v_elf.set(filedialog.askopenfilename(title="Pick xenon_oracle.elf32") or v_elf.get())).pack(side="left")

    xr3 = tk.Frame(x360_bar, bg=DARK["card"])
    xr3.pack(fill="x", pady=(6, 0))
    ttk.Button(xr3, text="Preview BadAvatar Plan (Dry Run)", command=lambda: _run_badavatar(False)).pack(side="left")
    ttk.Button(xr3, text="Build ABadAvatar + XeUnshackle to Path", style="Primary.TButton", command=lambda: _run_badavatar(True)).pack(side="left", padx=8)

    # Row B: Simple Place Any Files onto USB/Path (works for ALL consoles!)
    usb_row = tk.Frame(c2, bg=DARK["card"])
    usb_row.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(4, 6))
    v_subdir = tk.StringVar(value="")
    tk.Label(usb_row, text="Optional Subfolder on USB/Path:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left")
    ttk.Entry(usb_row, textvariable=v_subdir, width=22).pack(side="left", padx=6)
    ttk.Button(usb_row, text="Place Any Files onto USB / Path...", style="Primary.TButton", command=lambda: _place_files()).pack(side="left", padx=4)
    ttk.Button(usb_row, text="Auto-Download Payloads (Backups)...", command=lambda: _auto_download_console_deps()).pack(side="left", padx=4)
    ttk.Button(usb_row, text="Build Host PC C11 Oracle", command=lambda: _build_host_pc()).pack(side="right")

    # Row C: Compact Private-LAN FTP Bar
    ftp_row = tk.Frame(c2, bg=DARK["card"])
    ftp_row.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(6, 0))
    v_ip = tk.StringVar(value="192.168.1.50")
    v_port = tk.StringVar(value="21")
    v_user = tk.StringVar(value="anonymous")
    v_rdir = tk.StringVar(value="/dev_hdd0/packages/")
    tk.Label(ftp_row, text="LAN FTP IP:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left")
    ttk.Entry(ftp_row, textvariable=v_ip, width=14).pack(side="left", padx=4)
    tk.Label(ftp_row, text="Port:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left")
    ttk.Entry(ftp_row, textvariable=v_port, width=6).pack(side="left", padx=4)
    tk.Label(ftp_row, text="Remote Dir:", bg=DARK["card"], fg=DARK["muted"]).pack(side="left")
    ttk.Entry(ftp_row, textvariable=v_rdir, width=22).pack(side="left", padx=4)
    ttk.Button(ftp_row, text="Test FTP", command=lambda: _test_ftp()).pack(side="left", padx=4)
    ttk.Button(ftp_row, text="Send File via FTP...", command=lambda: _send_ftp()).pack(side="left", padx=4)
    ttk.Button(ftp_row, text="Auto Custom Garlic PKG + FTP", style="Primary.TButton", command=lambda: _auto_custom_ps4()).pack(side="left", padx=4)

    # CARD 3: Clean Quick Checklist & Live Activity Log
    c3 = tk.Frame(right, bg=DARK["card"], padx=14, pady=10, highlightthickness=1, highlightbackground=DARK["border"])
    c3.grid(row=3, column=0, sticky="nsew")
    c3.columnconfigure(0, weight=1)
    c3.rowconfigure(1, weight=1)
    tk.Label(c3, text="3. Quick Steps & Live Activity Log", bg=DARK["card"], fg=DARK["fg"], font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 6))
    log = tk.Text(c3, bg="#0b0e14", fg="#e2e8f0", font=("TkFixedFont", 9), relief="flat", wrap="word")
    log.grid(row=1, column=0, sticky="nsew")

    def _log(msg: str) -> None:
        log.insert("end", msg + "\n")
        log.see("end")

    def _run_badavatar(execute: bool) -> None:
        srcs = [v_src_zips.get().strip()] if v_src_zips.get().strip() else []
        if v_auto_dl.get():
            _log("Fetching latest ABadAvatar v1.3-beta (bibarub) + XeUnshackle v1.03 from GitHub...")
            dl = model.badavatar.auto_download_releases()
            for f in dl.get("fetched", []):
                srcs.append(f["file"])
                _log(f"  ✓ Ready: {f['component']} ({f['tag']}) -> {Path(f['file']).name}")
            for e in dl.get("errors", []):
                _log(f"  ! Download note: {e}")
        plan = model.badavatar.build_plan(
            dest_dir=v_dest.get(), source_paths=srcs, storage_mode=v_mode.get(),
            xenon_elf=v_elf.get().strip() or None, create_dir=v_create.get(),
        )
        if not plan.get("ok"):
            _log(f"✖ {plan.get('error')}")
            return
        if execute and not messagebox.askyesno("Confirm Write", f"Write {plan['file_count']} verified files ({plan['total_bytes']:,} bytes) to:\n\n{plan['dest_dir']}\n\n(Never formats or wipes unrelated files.)"):
            return
        res = model.badavatar.execute_plan(plan, dry_run=not execute)
        if res.get("dry_run"):
            _log(f"✓ DRY-RUN PREVIEW: {res['file_count']} files ({res['total_bytes']:,} B) ready for {res['dest_dir']}")
            for item in res["plan"][:20]:
                _log(f"    + {item['rel_path']} ({item['size_bytes']:,} B)")
        else:
            _log(f"✓ COMPLETE & SHA-256 VERIFIED: {res['verified_sha256_count']}/{res['written_count']} files in {res['dest_dir']}")

    def _place_files() -> None:
        files = filedialog.askopenfilenames(title="Pick Console Files to Place on USB / Path")
        if not files:
            return
        res = model.badavatar.place_files_at_path(files=list(files), dest_dir=v_dest.get(), subdir=v_subdir.get(), dry_run=False, create_dir=v_create.get())
        if res.get("ok"):
            _log(f"✓ Placed & SHA-256 verified {res['copied_count']} file(s) into {res['dest_dir']}")
        else:
            _log(f"✖ {res.get('error')}")

    def _build_host_pc() -> None:
        res = model.builder.build_host_c_oracles(model.suite_root / "build" / "native")
        _log("✓ Host C11 PC Oracle built & self-tested!" if res.get("ok") else f"✖ {res.get('error') or res.get('stderr')}")

    def _auto_download_console_deps() -> None:
        cid = active_cid.get()
        from tools import sync_deps_and_unify as sdu

        deps_dir = sdu.default_portable_deps_dir(model.suite_root)
        dry = sdu.download_dependencies(deps_dir, consoles={cid}, dry_run=True)
        items = dry.get("results", [])
        if not items:
            _log(f"No external upstream packages listed for console '{cid}'.")
            return
        if not messagebox.askyesno(
            "Auto-Download Console Payloads",
            f"Check/download {len(items)} upstream package(s) for '{cid}' (with backup URLs) into portable cache:\n{deps_dir}?",
        ):
            return
        _log(f"Checking/downloading payloads for '{cid}' into portable {deps_dir} ...")
        try:
            res = sdu.download_dependencies(deps_dir, consoles={cid}, dry_run=False)
        except Exception as exc:  # noqa: BLE001
            _log(f"✖ Download failed (zero .part leftovers kept): {exc}")
            return
        for r in res.get("results", []):
            note = " (used backup URL)" if r.get("used_backup") else ""
            _log(f"  ✓ {r.get('dep_id')}: {r.get('action')}{note} -> {r.get('path', r.get('url', ''))}")

    def _test_ftp() -> None:
        cid = active_cid.get()
        if cid not in CONSOLE_FTP_GUIDES:
            _log("PC Oracle runs locally on 127.0.0.1:8083 — no FTP needed.")
            return
        res = model.ftp.test_connection(console_id=cid, host=v_ip.get(), port=int(v_port.get() or 21), user=v_user.get(), remote_dir=v_rdir.get())
        _log(f"✓ FTP Connected to {res['endpoint']} ({len(res.get('entries_preview', []))} items)" if res.get("ok") else f"✖ FTP failed: {res.get('error')}")

    def _send_ftp() -> None:
        cid = active_cid.get()
        if cid not in CONSOLE_FTP_GUIDES:
            return
        f = filedialog.askopenfilename(title="Pick File to Push Over Private-LAN FTP")
        if not f:
            return
        rpath = v_rdir.get().rstrip("/") + "/" + Path(f).name
        dry = model.ftp.upload_file(console_id=cid, host=v_ip.get(), local_file=f, remote_path=rpath, port=int(v_port.get() or 21), dry_run=True)
        if not dry.get("ok"):
            _log(f"✖ Pre-flight blocked: {dry.get('error')}")
            return
        if not messagebox.askyesno("Confirm FTP Push", f"Send {Path(f).name} ({dry['size_bytes']:,} B) to:\nftp://{dry['host']}:{dry['port']}{dry['remote_path']}?"):
            return
        res = model.ftp.upload_file(console_id=cid, host=v_ip.get(), local_file=f, remote_path=rpath, port=int(v_port.get() or 21), user=v_user.get(), dry_run=False)
        _log(f"✓ Uploaded {res['bytes_sent']:,} B -> {res['remote_path']}" if res.get("ok") else f"✖ Upload error: {res.get('error')}")

    def _auto_custom_ps4() -> None:
        repo_dir = filedialog.askdirectory(title="Select garlic-llm-main Folder (contains build_chat.py)")
        if not repo_dir:
            return
        host = v_ip.get().strip() or "192.168.1.20"
        port = int(v_port.get() or 2121)
        dry = model.build_and_ftp_custom_garlic_llm(repo_dir, host, ftp_port=port, dry_run=True)
        if not dry.get("ok"):
            _log(f"✖ Custom Garlic PKG pre-flight failed: {dry.get('error')}")
            return
        if not messagebox.askyesno("Auto-Build & FTP Custom Garlic LLM", f"Patch & build GRLCCST01 .pkg from:\n{repo_dir}\n\nand send via 1-stream FTP to:\n{dry['ftp_target']}?"):
            return
        _log("Building Custom Garlic LLM (GRLCCST01) and pushing via FTP...")
        res = model.build_and_ftp_custom_garlic_llm(repo_dir, host, ftp_port=port, dry_run=False)
        _log(f"✓ Custom PKG built & uploaded -> {res.get('ftp', {}).get('remote_path')}" if res.get("ok") else f"✖ {res.get('error') or res.get('ftp', {}).get('error')}")

    def _select_console(cid: str) -> None:
        active_cid.set(cid)
        for k, b in sidebar_btns.items():
            b.config(bg=DARK["accent"] if k == cid else DARK["sidebar"], fg="#ffffff" if k == cid else DARK["fg"])
        info = model.console_summary(cid)
        hdr_lbl.config(text=info["title"])
        if cid == "x360":
            x360_bar.grid()
        else:
            x360_bar.grid_remove()
        if info["has_ftp"]:
            ftp_row.grid()
            v_port.set(str(info["ftp_port"]))
            v_user.set(info["ftp_user"])
            v_rdir.set(info["ftp_dir"])
        else:
            ftp_row.grid_remove()
        log.delete("1.0", "end")
        _log(f"=== {info['title']} (Output: {info['artifact']}) ===")
        for s in info["steps"]:
            _log("  " + s)
        if info["post_install"]:
            _log("\nAfter Upload / On Console:")
            for s in info["post_install"]:
                _log("  " + s)

    for cid, label, sub in CONSOLE_CARDS:
        btn = tk.Button(
            sidebar, text=f"{label}\n{sub}", anchor="w", justify="left",
            bg=DARK["sidebar"], fg=DARK["fg"], activebackground=DARK["accent"], activeforeground="#ffffff",
            relief="flat", padx=8, pady=6, font=("TkDefaultFont", 9),
            command=lambda c=cid: _select_console(c),
        )
        btn.pack(fill="x", pady=2)
        sidebar_btns[cid] = btn

    _refresh_master()
    _update_path_badge()
    _select_console("x360")
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Redesigned Dark-Mode Console Builder & Simple USB/FTP Studio.")
    parser.add_argument("--check-path", default="", help="Check any USB/folder path badge without opening GUI")
    parser.add_argument("--console", default="", help="Print console summary JSON without opening GUI")
    args = parser.parse_args(argv)
    m = ConsoleBuilderStudioModel()
    if args.check_path:
        print(json.dumps(m.check_path_badge(args.check_path), indent=2))
        return 0
    if args.console:
        print(json.dumps(m.console_summary(args.console), indent=2))
        return 0
    return launch_console_builder_studio()


if __name__ == "__main__":
    raise SystemExit(main())
