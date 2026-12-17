"""Beginner-Friendly Visual Console FTP Client, App Builder & Setup Instructions GUI (Pure-Stdlib Tkinter).

Designed for maximum user-friendliness:
- Zero raw JSON walls: formats every console's setup, FTP login, post-upload install steps,
  USB fallback, and build recipe into plain English with clear visual icons.
- Pinned top bar with live Master OFF status and red Emergency Stop button.
- Friendly troubleshooting hints when FTP fails (e.g. PS4 Rest Mode, PS3 Enable HEN, X360 BadUpdate).
- Explicit Yes/No confirmation modal before any live FTP upload (always safe dry-run first).
- 100% unit-testable `FriendlyFtpBuilderPresenter` backing the GUI + `--plain <console>` CLI mode.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from garlic_suite.core.killswitch import MasterKillSwitch
from garlic_suite.ops.setup_and_builder_wizard import SetupAndBuilderWizard
from garlic_suite.oracles.console_app_builder import APP_BUILD_RECIPES, ConsoleAppBuilder
from garlic_suite.oracles.ftp_client_manager import CONSOLE_FTP_GUIDES, ConsoleFtpClient
from garlic_suite.oracles.badavatar_usb_builder import BadAvatarUsbBuilder, list_detected_usb_mounts
from garlic_suite.oracles.remote_deploy import Xbox360BadUpdateVerifier


FRIENDLY_CONSOLE_LABELS: dict[str, str] = {
    "x360": "Xbox 360 (BadUpdate 1.3 / ABadAvatar + XeUnshackle + Aurora)",
    "ps3": "PlayStation 3 (PS3HEN / CFW + webMAN MOD)",
    "ps4": "PlayStation 4 (GoldHEN FTP :2121 + Garlic-LLM :8080)",
    "ps5": "PlayStation 5 (etaHEN FTP :2121)",
    "ps2": "PlayStation 2 (FreeMCBoot + wLaunchELF PS2Net / USB)",
    "xbox": "Original Xbox (Rocky5 / UnleashX / XBMC)",
    "wiiu": "Wii U (Aroma + FTPiiU Everywhere)",
    "switch": "Nintendo Switch (Atmosphere + ftpd)",
    "pc_oracle_c11": "PC Network Oracle (<4 MB RAM, Loopback 127.0.0.1:8083)",
}

FRIENDLY_ERROR_TIPS: dict[str, str] = {
    "non_private_lan_host_blocked": "Safety Block: Only local home-network IPs (like 192.168.x.x or 10.x.x.x) are allowed so console apps are never sent over the public internet.",
    "blocked_protected_console_path": "Safety Block: That folder is protected system/flash memory (or Xbox 360 root default.xex E71 hazard). Pick the recommended safe homebrew/packages folder instead.",
    "invalid_binary_magic": "File Check Failed: The selected file does not have a valid console header for its extension. Double-check you picked the built .pkg / .xex / .elf / .xbe file.",
    "local_file_not_found": "File Not Found: Please click 'Browse...' and select an existing app file on your computer.",
    "ConnectionRefusedError": "Console Refused Connection: Make sure the FTP server is turned ON on the console (PS4: GoldHEN -> Enable FTP & keep awake; PS3: Enable HEN; X360: enable Aurora FTP after XeUnshackle).",
    "TimeoutError": "Connection Timed Out: Check that your PC and console are on the same home router/LAN and that the IP address matches what the console shows on screen.",
}


class FriendlyFtpBuilderPresenter:
    """Plain-English formatter and safe controller for the Visual FTP Client & App Builder."""

    def __init__(self, suite_root: str | Path | None = None) -> None:
        self.suite_root = Path(suite_root).resolve() if suite_root else Path(__file__).resolve().parents[2]
        self.killswitch = MasterKillSwitch(self.suite_root)
        self.ftp = ConsoleFtpClient(self.suite_root)
        self.builder = ConsoleAppBuilder(self.suite_root)
        self.wizard = SetupAndBuilderWizard(self.suite_root)
        self.x360_verifier = Xbox360BadUpdateVerifier()
        self.badavatar = BadAvatarUsbBuilder()

    @staticmethod
    def explain_error(raw_error: str) -> str:
        low = str(raw_error or "")
        for key, tip in FRIENDLY_ERROR_TIPS.items():
            if key.lower() in low.lower():
                return f"{tip}\n(Details: {low})"
        return f"Transfer/Action could not complete: {low}"

    def render_plain_guide(self, target_id: str) -> str:
        """Turns build, FTP, and on-console installation steps into clean, beginner-friendly plain English."""
        tid = target_id.strip().lower()
        info = self.builder.get_full_instructions(tid)
        rec = info["recipe"]
        ftp_g = info.get("ftp_guide")

        lines = [
            f"======================================================================",
            f"  {rec['display_name']}",
            f"======================================================================",
            f"  App Output File : {rec['output_artifact']}",
            f"  App Runtime Port: :{rec['app_runtime_port']}",
            f"  Gamepad / Keys  : {rec['controls_summary']}",
            "",
            "--- STEP-BY-STEP APP SETUP ---",
            *rec["app_setup_steps"],
            "",
        ]
        if ftp_g:
            lines.extend([
                "--- EASY FTP CLIENT SETTINGS ---",
                f"  Console FTP App : {ftp_g['ftp_server_app']}",
                f"  Port            : {ftp_g['default_port']} (1-stream safe mode)",
                f"  Username        : {ftp_g['default_user']}",
                f"  Password Hint   : {ftp_g['default_password_hint']}",
                f"  Safe Upload Dir : {ftp_g['default_remote_dir']}",
                f"  Allowed Files   : {', '.join(ftp_g['allowed_extensions'])}",
                "",
                "--- HOW TO TURN ON FTP ON THIS CONSOLE ---",
                *ftp_g["enable_ftp_steps"],
                "",
                "--- AFTER UPLOAD: HOW TO INSTALL / RUN ON CONSOLE ---",
                *ftp_g["post_upload_install_steps"],
                "",
                "--- OFFLINE USB FALLBACK (IF NO ETHERNET) ---",
                *ftp_g["usb_fallback_steps"],
                "",
            ])
        lines.extend([
            "--- BUILDER & VALIDATION INFO ---",
            f"  Toolchain       : {rec['toolchain_name']}",
            f"  Build Command   : {rec['build_command']}",
            f"  Safety Check    : {rec['binary_validation_rule']}",
        ])
        if "x360_badupdate_xeunshackle" in info:
            lines.extend([
                "",
                "--- DOUBLE-CHECKED XBOX 360 BADUPDATE 1.3 + XEUNSHACKLE CHECKLIST ---",
                *info["x360_badupdate_xeunshackle"]["preflight_checklist"],
            ])
        return "\n".join(lines) + "\n"

    def render_toolchain_summary(self) -> str:
        tc = self.builder.detect_toolchains()
        lines = ["=== Local App Builder Toolchains on This Machine ===", ""]
        for tid, row in tc.items():
            mark = "✓ READY  " if row["ready_to_compile_locally"] else "○ NOT SET"
            bins = ", ".join(row["detected_binaries"]) if row["detected_binaries"] else "not installed (only needed if compiling for this console)"
            lines.append(f"  [{mark}] {tid:<14} -> {row['output_artifact']:<30} | {bins}")
        return "\n".join(lines) + "\n"

    def launch_tk(self) -> int:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        BG, PANEL, FG, MUTED, OK_C, DANGER = "#181a20", "#23262f", "#f3f4f6", "#9ca3af", "#22c55e", "#dc2626"
        root = tk.Tk()
        root.title("Garlic Easy Console FTP Client, App Builder & Setup Guide (v4.2)")
        root.geometry("1080x720")
        root.configure(bg=BG)

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("TNotebook", background=BG)
        style.configure("TNotebook.Tab", padding=(12, 6))

        # Top pinned Master OFF & Status bar
        top = tk.Frame(root, bg=PANEL, padx=12, pady=8)
        top.pack(fill="x")
        status_lbl = tk.Label(top, text="", bg=PANEL, fg=OK_C, font=("TkDefaultFont", 11, "bold"))
        status_lbl.pack(side="left")

        def refresh_top() -> None:
            if self.killswitch.is_off():
                status_lbl.config(text="✖ MASTER OFF ENGAGED — All FTP transfers and builds are safely blocked", fg=DANGER)
            else:
                status_lbl.config(text="● READY — Private LAN 1-Stream FTP & Safe App Builders Armed", fg=OK_C)

        tk.Button(top, text="Re-Arm", bg="#374151", fg="white", command=lambda: (self.killswitch.reset(), refresh_top())).pack(side="right", padx=(6, 0))
        tk.Button(top, text="✖ EMERGENCY MASTER OFF", bg=DANGER, fg="white", font=("TkDefaultFont", 10, "bold"),
                  command=lambda: (self.killswitch.engage("ftp_builder_gui_red_button"), refresh_top())).pack(side="right")

        # Console Picker Bar
        pick_bar = ttk.Frame(root, padding=(12, 8))
        pick_bar.pack(fill="x")
        ttk.Label(pick_bar, text="Choose Your Console / Target:", font=("TkDefaultFont", 10, "bold")).pack(side="left")
        keys = list(FRIENDLY_CONSOLE_LABELS.keys())
        display_vals = [f"{k} — {FRIENDLY_CONSOLE_LABELS[k]}" for k in keys]
        sel_var = tk.StringVar(value=display_vals[0])
        combo = ttk.Combobox(pick_bar, textvariable=sel_var, values=display_vals, width=64, state="readonly")
        combo.pack(side="left", padx=8)

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # TAB 1: PLAIN-ENGLISH SETUP & APP INSTRUCTIONS
        t_guide = ttk.Frame(nb, padding=10)
        nb.add(t_guide, text="1. Step-by-Step Setup & App Guide")
        guide_txt = tk.Text(t_guide, bg=PANEL, fg=FG, font=("TkFixedFont", 10), relief="flat", wrap="word")
        guide_txt.pack(fill="both", expand=True)

        # TAB 2: EASY FTP CLIENT
        t_ftp = ttk.Frame(nb, padding=12)
        nb.add(t_ftp, text="2. Easy Console FTP Client")
        form = ttk.Frame(t_ftp)
        form.pack(fill="x", pady=(0, 8))
        v_ip = tk.StringVar(value="192.168.1.50")
        v_port = tk.StringVar(value="21")
        v_user = tk.StringVar(value="anonymous")
        v_pass = tk.StringVar(value="")
        v_file = tk.StringVar(value="")
        v_rdir = tk.StringVar(value="/dev_hdd0/packages/")

        rows = [
            ("Console LAN IP:", v_ip, 18, "FTP Port:", v_port, 8),
            ("FTP Username:", v_user, 18, "Password (optional):", v_pass, 18),
        ]
        for r_i, (l1, var1, w1, l2, var2, w2) in enumerate(rows):
            ttk.Label(form, text=l1).grid(row=r_i, column=0, sticky="w", pady=4)
            ttk.Entry(form, textvariable=var1, width=w1).grid(row=r_i, column=1, sticky="w", padx=6, pady=4)
            ttk.Label(form, text=l2).grid(row=r_i, column=2, sticky="w", padx=(14, 0), pady=4)
            show_ch = "*" if "Password" in l2 else ""
            ttk.Entry(form, textvariable=var2, width=w2, show=show_ch).grid(row=r_i, column=3, sticky="w", padx=6, pady=4)

        ttk.Label(form, text="App File to Send:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=v_file, width=48).grid(row=2, column=1, columnspan=2, sticky="ew", padx=6, pady=4)
        ttk.Button(form, text="Browse File...", command=lambda: v_file.set(filedialog.askopenfilename(title="Choose .pkg / .xex / .elf / .xbe / .wuhb / .nro") or v_file.get())).grid(row=2, column=3, sticky="w", padx=6)

        ttk.Label(form, text="Safe Console Folder:").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=v_rdir, width=48).grid(row=3, column=1, columnspan=2, sticky="ew", padx=6, pady=4)

        ftp_out = tk.Text(t_ftp, bg="#0f1117", fg=FG, font=("TkFixedFont", 10), relief="flat", wrap="word")
        ftp_out.pack(fill="both", expand=True, pady=(8, 0))

        def current_cid() -> str:
            return sel_var.get().split(" — ", 1)[0].strip()

        def log_ftp(msg: str) -> None:
            ftp_out.insert("end", msg + "\n")
            ftp_out.see("end")

        def on_test_ftp() -> None:
            cid = current_cid()
            if cid not in CONSOLE_FTP_GUIDES:
                log_ftp("This target runs locally on your PC — no FTP needed!")
                return
            res = self.ftp.test_connection(console_id=cid, host=v_ip.get(), port=int(v_port.get() or 21), user=v_user.get(), password=v_pass.get(), remote_dir=v_rdir.get())
            if res.get("ok"):
                log_ftp(f"✓ CONNECTED to {res['endpoint']} ({res['welcome']})\n  Folder {res['listed_dir']}: {len(res['entries_preview'])} item(s) visible.")
            else:
                log_ftp("✖ " + self.explain_error(str(res.get("error", ""))))

        def on_dry_ftp() -> None:
            cid = current_cid()
            if cid not in CONSOLE_FTP_GUIDES:
                log_ftp("This target runs locally on your PC — no FTP upload needed.")
                return
            rpath = v_rdir.get().rstrip("/") + "/" + Path(v_file.get() or "app.bin").name
            res = self.ftp.upload_file(console_id=cid, host=v_ip.get(), local_file=v_file.get(), remote_path=rpath, port=int(v_port.get() or 21), dry_run=True)
            if res.get("ok"):
                log_ftp(f"✓ DRY-RUN SAFE PREVIEW PASSED:\n  File: {Path(res['local_file']).name} ({res['size_bytes']:,} bytes, SHA-256: {res['sha256'][:16]}...)\n  Target: ftp://{res['host']}:{res['port']}{res['remote_path']} (1-stream safe)")
            else:
                log_ftp("✖ " + self.explain_error(str(res.get("error", ""))))

        def on_live_ftp() -> None:
            cid = current_cid()
            if cid not in CONSOLE_FTP_GUIDES:
                return
            rpath = v_rdir.get().rstrip("/") + "/" + Path(v_file.get() or "app.bin").name
            if not messagebox.askyesno("Confirm Console FTP Upload", f"Send:\n  {v_file.get()}\n\nTo {cid.upper()} at:\n  ftp://{v_ip.get()}:{v_port.get()}{rpath}\n\nProceed with 1-stream safe transfer?"):
                return
            try:
                res = self.ftp.upload_file(console_id=cid, host=v_ip.get(), local_file=v_file.get(), remote_path=rpath, port=int(v_port.get() or 21), user=v_user.get(), password=v_pass.get(), dry_run=False)
                if res.get("ok"):
                    log_ftp(f"✓ UPLOAD COMPLETE ({res['bytes_sent']:,} bytes) -> {res['remote_path']}\nNext on console:\n  " + "\n  ".join(res["post_upload_install_steps"]))
                else:
                    log_ftp("✖ " + self.explain_error(str(res.get("error", ""))))
            except Exception as exc:  # noqa: BLE001
                log_ftp("✖ " + self.explain_error(str(exc)))

        btns = ttk.Frame(t_ftp)
        btns.pack(fill="x", pady=4)
        ttk.Button(btns, text="1. Test FTP Connection", command=on_test_ftp).pack(side="left", padx=4)
        ttk.Button(btns, text="2. Safe Preview (Dry Run)", command=on_dry_ftp).pack(side="left", padx=4)
        ttk.Button(btns, text="3. Send File Over LAN...", command=on_live_ftp).pack(side="left", padx=4)

        # TAB 3: EASY APP BUILDER & ANTI-GRAVITY SETUP
        t_bld = ttk.Frame(nb, padding=12)
        nb.add(t_bld, text="3. Easy App Builder & Anti-Gravity")
        b_bar = ttk.Frame(t_bld)
        b_bar.pack(fill="x", pady=(0, 8))
        bld_out = tk.Text(t_bld, bg="#0f1117", fg=FG, font=("TkFixedFont", 10), relief="flat", wrap="word")
        bld_out.pack(fill="both", expand=True)

        def on_build_pc() -> None:
            res = self.builder.build_host_c_oracles(self.suite_root / "build" / "native")
            bld_out.insert("end", ("\n✓ Built host C11 PC Oracle cleanly:\n" if res.get("ok") else "\n✖ Build failed:\n") + json.dumps(res, indent=2) + "\n")

        def on_audit_usb() -> None:
            d = filedialog.askdirectory(title="Pick Xbox 360 FAT32 USB Stick to Audit")
            if d:
                res = self.x360_verifier.audit_usb_directory(d)
                mark = "✓ USB LAYOUT SAFE" if res["ok"] else "✖ ISSUES FOUND"
                bld_out.insert("end", f"\n{mark} ({d}):\n" + ("\n".join("  - " + i for i in res["issues"]) if res["issues"] else "  No E71 or NAND flash hazards detected.") + "\n")

        def on_setup_ag() -> None:
            d = filedialog.askdirectory(title="Pick Workspace Folder for Anti-Gravity (.agents/ Rules, Skills, Workflows, MCP)")
            if d:
                res = self.wizard.bootstrap_antigravity_workspace(d, dry_run=False)
                bld_out.insert("end", f"\n✓ Anti-Gravity workspace ready in {d} ({res['written_count']} files staged — open this folder in Anti-Gravity!)\n")

        ttk.Button(b_bar, text="Build Host PC Oracle (<4 MB C11)", command=on_build_pc).pack(side="left", padx=4)
        ttk.Button(b_bar, text="Audit Xbox 360 BadUpdate USB...", command=on_audit_usb).pack(side="left", padx=4)
        ttk.Button(b_bar, text="Setup Anti-Gravity Workspace...", command=on_setup_ag).pack(side="left", padx=4)
        bld_out.insert("end", self.render_toolchain_summary())


        # TAB 4: WORKING XBOX 360 BADAVATAR + SIMPLE USB/FOLDER PATH STAGER
        t_usb = ttk.Frame(nb, padding=12)
        nb.add(t_usb, text="4. BadAvatar & USB Path Stager")
        u_form = ttk.Frame(t_usb)
        u_form.pack(fill="x", pady=(0, 8))
        u_detected = [m["path"] for m in list_detected_usb_mounts()]
        uv_dest = tk.StringVar(value=u_detected[0] if u_detected else str(Path.home() / "Desktop" / "x360_usb_ready"))
        uv_src = tk.StringVar(value="")
        uv_sub = tk.StringVar(value="")
        uv_auto = tk.BooleanVar(value=True)
        uv_create = tk.BooleanVar(value=True)
        uv_mode = tk.StringVar(value="usb")

        ttk.Label(u_form, text="Target USB or Any Folder Path:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(u_form, textvariable=uv_dest, values=u_detected, width=52).grid(row=0, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Button(u_form, text="Browse Path...", command=lambda: uv_dest.set(filedialog.askdirectory(title="Point to ANY USB Drive or Local Staging Folder") or uv_dest.get())).grid(row=0, column=3, sticky="w")

        ttk.Label(u_form, text="Local Zips / Source Folder (optional):").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(u_form, textvariable=uv_src, width=54).grid(row=1, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Button(u_form, text="Browse Source...", command=lambda: uv_src.set(filedialog.askdirectory(title="Pick Folder with ABadAvatar/XeUnshackle Zips") or uv_src.get())).grid(row=1, column=3, sticky="w")

        u_opts = ttk.Frame(t_usb)
        u_opts.pack(fill="x", pady=4)
        ttk.Checkbutton(u_opts, text="Auto-Download ABadAvatar v1.3-beta + XeUnshackle v1.03", variable=uv_auto).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(u_opts, text="Create folder if missing", variable=uv_create).pack(side="left", padx=(0, 10))
        ttk.Label(u_opts, text="Storage:").pack(side="left")
        ttk.Combobox(u_opts, textvariable=uv_mode, values=("usb", "hdd", "mu0"), width=5, state="readonly").pack(side="left", padx=4)
        ttk.Label(u_opts, text="Optional Subfolder (Place Files):").pack(side="left", padx=(10, 0))
        ttk.Entry(u_opts, textvariable=uv_sub, width=18).pack(side="left", padx=4)

        usb_out = tk.Text(t_usb, bg="#0f1117", fg=FG, font=("TkFixedFont", 10), relief="flat", wrap="word")
        usb_out.pack(fill="both", expand=True, pady=(8, 0))

        def run_badavatar_gui(execute: bool) -> None:
            srcs = [uv_src.get().strip()] if uv_src.get().strip() else []
            if uv_auto.get():
                dl = self.badavatar.auto_download_releases()
                for item in dl.get("fetched", []):
                    srcs.append(item["file"])
                    usb_out.insert("end", f"  ✓ Downloaded: {item['component']} ({item['tag']})\n")
            plan = self.badavatar.build_plan(dest_dir=uv_dest.get(), source_paths=srcs, storage_mode=uv_mode.get(), create_dir=uv_create.get())
            if not plan.get("ok"):
                usb_out.insert("end", f"✖ {plan.get('error')}\n")
                return
            if execute and not messagebox.askyesno("Confirm Write", f"Write {plan['file_count']} files to:\n{plan['dest_dir']}?"):
                return
            res = self.badavatar.execute_plan(plan, dry_run=not execute)
            usb_out.insert("end", (f"✓ DRY-RUN: {res['file_count']} files ready for {res['dest_dir']}\n" if res.get("dry_run") else f"✓ DONE & SHA-256 VERIFIED: {res['verified_sha256_count']} files written to {res['dest_dir']}\n"))
            usb_out.see("end")

        def run_place_any_gui() -> None:
            picked = filedialog.askopenfilenames(title="Pick Any Console Files (.pkg, .elf, .xex, .xbe, .wuhb, .nro)")
            if not picked:
                return
            res = self.badavatar.place_files_at_path(files=list(picked), dest_dir=uv_dest.get(), subdir=uv_sub.get(), dry_run=False, create_dir=uv_create.get())
            usb_out.insert("end", (f"✓ Copied & SHA-256 verified {res['copied_count']} file(s) -> {res['dest_dir']}\n" if res.get("ok") else f"✖ {res.get('error')}\n"))
            usb_out.see("end")

        u_btns = ttk.Frame(t_usb)
        u_btns.pack(fill="x", pady=4)
        ttk.Button(u_btns, text="1. Preview BadAvatar Build (Dry Run)", command=lambda: run_badavatar_gui(False)).pack(side="left", padx=4)
        ttk.Button(u_btns, text="2. Build BadAvatar to Path...", command=lambda: run_badavatar_gui(True)).pack(side="left", padx=4)
        ttk.Button(u_btns, text="Place Any Files onto USB/Path...", command=run_place_any_gui).pack(side="left", padx=4)
        usb_out.insert("end", "Point directly to ANY mounted USB drive OR any local staging folder (no drive-picker lockouts).\n")

        def on_select_console(_evt=None) -> None:
            cid = current_cid()
            guide_txt.delete("1.0", "end")
            guide_txt.insert("end", self.render_plain_guide(cid))
            if cid in CONSOLE_FTP_GUIDES:
                g = CONSOLE_FTP_GUIDES[cid]
                v_port.set(str(g.default_port))
                v_user.set(g.default_user)
                v_rdir.set(g.default_remote_dir)

        combo.bind("<<ComboboxSelected>>", on_select_console)
        refresh_top()
        on_select_console()
        root.mainloop()
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Easy Visual Console FTP Client, App Builder & Plain-English Setup Guide.")
    parser.add_argument("--plain", default="", help="Print plain-English Setup + FTP + Builder guide for a target (x360/ps3/ps4/ps5/ps2/xbox/wiiu/switch/pc_oracle_c11)")
    parser.add_argument("--toolchains", action="store_true", help="Print plain-English local toolchain summary")
    args = parser.parse_args(argv)
    pres = FriendlyFtpBuilderPresenter()
    if args.plain:
        print(pres.render_plain_guide(args.plain))
        return 0
    if args.toolchains:
        print(pres.render_toolchain_summary())
        return 0
    return pres.launch_tk()


if __name__ == "__main__":
    raise SystemExit(main())
