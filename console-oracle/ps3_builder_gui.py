#!/usr/bin/env python3
"""PS3 + Xbox 360 instruction oracle: a simple dark setup wizard.

Five steps: pick your consoles, enter their settings, build, install, test.
Everything it needs is downloaded into this folder; nothing is installed system-wide.
Uses the same password as the builder's web page (set on first start).
"""
from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox

from builder_auth import AuthError, AuthManager
from ps3_oracle_core import BT_ADDR_RE, LOCAL_STATE, BuilderBackend, ensure_local_state_dirs, is_lan_ipv4, new_api_key

BG, PANEL, FIELD, BORDER = "#0d1117", "#161b22", "#0b0f14", "#30363d"
FG, MUTED, GREEN, BLUE, RED, AMBER = "#e6edf3", "#8b949e", "#22c55e", "#2563eb", "#f87171", "#f59e0b"
FONT, BOLD, TITLE, MONO = ("Sans", 11), ("Sans", 11, "bold"), ("Sans", 16, "bold"), ("Monospace", 10)

STEPS = ("Consoles", "Settings", "Build", "Install", "Test")

# Console status badge: text and colour per state (from BuilderBackend.console_status)
BADGES = {
    "online": ("● {n} online", GREEN), "offline": ("○ {n} offline", MUTED), "unset": ("○ {n}: no address yet", MUTED),
    "wrong-key": ("● {n}: wrong key", RED), "locked": ("● {n}: locked out (too many wrong keys)", RED),
    "rebuild": ("● {n}: old program, rebuild + install", AMBER), "checking": ("… {n}: checking", MUTED),
}


# ------------------------------------------------------------------ small widgets

def label(parent, text, fg=FG, font=FONT, **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=fg, font=font, anchor="w", justify="left", **kw)


def button(parent, text, command, color=BORDER, **kw):
    b = tk.Button(parent, text=text, command=command, bg=color, fg="#ffffff", activebackground=color,
                  activeforeground="#ffffff", relief="flat", bd=0, padx=14, pady=7, font=BOLD,
                  highlightthickness=0, cursor="hand2", disabledforeground="#6b7280", **kw)
    return b


def entry(parent, var, width=28, show=None):
    return tk.Entry(parent, textvariable=var, width=width, show=show, bg=FIELD, fg=FG, insertbackground=FG,
                    relief="flat", highlightthickness=1, highlightbackground=BORDER, highlightcolor=BLUE, font=MONO)


def panel(parent, **kw):
    return tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, **kw)


# ------------------------------------------------------------------ password

class PasswordDialog(tk.Toplevel):
    """Unlock with the builder password, or set it the first time."""

    def __init__(self, root, auth: AuthManager):
        super().__init__(root, bg=BG, padx=24, pady=20)
        self.auth, self.ok = auth, False
        self.first = not auth.configured()
        self.title("Set a password" if self.first else "Unlock")
        self.resizable(False, False)
        label(self, "Set a password" if self.first else "Enter your builder password", font=TITLE).pack(anchor="w")
        label(self, "It protects the keys and passwords this builder stores.\nThe web page uses the same one."
              if self.first else "Forgot it? Run:  bash launch_webui.sh --reset-password",
              fg=MUTED).pack(anchor="w", pady=(4, 12))
        self.pw, self.pw2 = tk.StringVar(), tk.StringVar()
        label(self, "Password" + (" (10+ characters)" if self.first else "")).pack(anchor="w")
        e = entry(self, self.pw, 34, show="•")
        e.pack(anchor="w", pady=(2, 8), ipady=4)
        if self.first:
            label(self, "Repeat password").pack(anchor="w")
            entry(self, self.pw2, 34, show="•").pack(anchor="w", pady=(2, 8), ipady=4)
        self.msg = label(self, "", fg=RED)
        self.msg.pack(anchor="w")
        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        button(row, "Set password" if self.first else "Unlock", self.submit, GREEN).pack(side="left")
        button(row, "Quit", self.cancel).pack(side="right")
        self.bind("<Return>", lambda _e: self.submit())
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        # Not transient: the main window is still hidden, and a transient of a hidden window stays hidden.
        self.update_idletasks()
        x = (self.winfo_screenwidth() - self.winfo_reqwidth()) // 2
        y = (self.winfo_screenheight() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.deiconify()
        self.lift()
        self.wait_visibility()
        self.grab_set()
        e.focus_force()

    def submit(self):
        try:
            if self.first:
                code = self.auth.new_setup_code()  # this window is the local, trusted path
                self.auth.set_first_password(code, self.pw.get(), self.pw2.get())
            else:
                self.auth.login(self.pw.get())
        except AuthError as exc:
            self.msg.config(text=str(exc))
            self.pw.set("")
            return
        self.ok = True
        self.destroy()

    def cancel(self):
        self.destroy()


# ------------------------------------------------------------------ the wizard

class Wizard:
    def __init__(self, root: tk.Tk, backend: BuilderBackend):
        self.root, self.b = root, backend
        self.step = 0
        self.log_idx = 0
        self.busy_buttons: list[tk.Button] = []
        c = backend.cfg
        self.v = {k: tk.StringVar(value=c.get(k, "")) for k in (
            "ps3_ip", "port", "api_key", "ftp_user", "ftp_pass", "title", "appid",
            "x360_ip", "x360_port", "x360_key", "x360_usb", "x360_devkit", "ps3_link", "x360_link")}
        self.use_ps3 = tk.BooleanVar(value=c.get("use_ps3", "1") != "0")
        self.use_360 = tk.BooleanVar(value=c.get("use_360", "1") != "0")
        self.x360_is_e = tk.BooleanVar(value=c.get("x360_is_e", "") == "1")
        self.status = tk.StringVar(value="")

        root.title("PS3 + Xbox 360 Instruction Oracle")
        root.configure(bg=BG)
        root.geometry("1000x760")
        root.minsize(900, 680)

        side = tk.Frame(root, bg=PANEL, width=190)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        label(side, "  Oracle Builder", fg=GREEN, font=("Sans", 13, "bold")).pack(anchor="w", pady=(18, 14))
        self.step_labels = []
        for i, name in enumerate(STEPS):
            lb = tk.Label(side, text=f"  {i + 1}   {name}", bg=PANEL, fg=MUTED, font=BOLD, anchor="w",
                          padx=10, pady=8, cursor="hand2")
            lb.pack(fill="x")
            lb.bind("<Button-1>", lambda _e, i=i: self.go(i))
            self.step_labels.append(lb)
        label(side, "", fg=MUTED).pack(expand=True)
        label(side, "  Consoles", fg=MUTED, font=("Sans", 9, "bold")).pack(anchor="w", padx=2)
        self.badges = {}
        for which in ("ps3", "x360"):
            b = tk.Label(side, text="", bg=PANEL, fg=MUTED, font=("Sans", 9), anchor="w", justify="left", wraplength=170)
            b.pack(anchor="w", padx=12)
            self.badges[which] = b
        self.pills = label(side, "", fg=MUTED, font=("Sans", 9))
        self.pills.config(bg=PANEL)
        self.pills.pack(anchor="w", padx=12, pady=12)

        main = tk.Frame(root, bg=BG, padx=22, pady=16)
        main.pack(side="left", fill="both", expand=True)

        self.log = tk.Text(main, height=7, bg="#070a0f", fg="#cbd5e1", insertbackground=FG, relief="flat",
                           font=MONO, highlightthickness=1, highlightbackground=BORDER, wrap="word")
        self.log.pack(side="bottom", fill="x")
        logbar = tk.Frame(main, bg=BG)
        logbar.pack(side="bottom", fill="x")
        label(logbar, "Details", fg=MUTED, font=("Sans", 9, "bold")).pack(side="left")
        for text, cmd in (("Clear", lambda: self.log.delete("1.0", "end")), ("Save log…", self.save_log)):
            tk.Button(logbar, text=text, command=cmd, bg=BG, fg=MUTED, bd=0, highlightthickness=0,
                      activebackground=BG, activeforeground=FG, font=("Sans", 9), cursor="hand2").pack(side="right")

        nav = tk.Frame(main, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(8, 8))
        self.back_btn = button(nav, "‹ Back", lambda: self.go(self.step - 1))
        self.back_btn.pack(side="left")
        label(nav, "", textvariable=self.status, fg=AMBER).pack(side="left", padx=14)
        self.next_btn = button(nav, "Next ›", lambda: self.go(self.step + 1), BLUE)
        self.next_btn.pack(side="right")

        self.page = tk.Frame(main, bg=BG)
        self.page.pack(side="top", fill="both", expand=True)

        for tag, color in (("pass", GREEN), ("fail", RED), ("warn", AMBER), ("cmd", "#38bdf8")):
            self.log.tag_configure(tag, foreground=color)

        # Console status: a background thread asks each ticked console every 8 s; poll() shows the answers.
        self.status_q: queue.Queue = queue.Queue()
        self.watch = {"ps3": self.use_ps3.get(), "x360": self.use_360.get()}
        self.paused: dict[str, tuple] = {}  # a console that said "wrong key" isn't asked again until its settings change
        threading.Thread(target=self.status_loop, daemon=True).start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.go(0)
        self.root.after(200, self.poll)

    # ---------------------------------------------------------------- plumbing
    def cfg(self) -> dict:
        d = {k: v.get().strip() for k, v in self.v.items()}
        d["ftp_pass"] = self.v["ftp_pass"].get()
        d["appid"] = d["appid"].upper()
        d["ftp_user"] = d["ftp_user"] or "anonymous"
        d["use_ps3"] = "1" if self.use_ps3.get() else "0"
        d["use_360"] = "1" if self.use_360.get() else "0"
        d["x360_is_e"] = "1" if self.x360_is_e.get() else ""
        return d

    def save(self):
        self.b.save_cfg(self.cfg())

    def run(self, fn, *args):
        """Start a backend action; show validation problems in plain words."""
        try:
            fn(*args)
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("Can't do that yet", str(exc), parent=self.root)

    def act(self, fn):
        return lambda: self.run(fn, self.cfg())

    def busy_button(self, parent, text, command, color=BORDER):
        b = button(parent, text, command, color)
        self.busy_buttons.append(b)
        return b

    def poll(self):
        s = self.b.get_state(self.log_idx)
        if s["logs"]:
            for line in s["logs"]:
                self.log.insert("end", line + "\n", self.tag_for(line))
            self.log.see("end")
            self.log_idx = s["next_index"]
        self.watch = {"ps3": self.use_ps3.get(), "x360": self.use_360.get()}
        for which, on in self.watch.items():
            if not on:
                self.badges[which].config(text="")
        while not self.status_q.empty():
            which, st = self.status_q.get_nowait()
            self.show_badge(which, st)
        self.status.set("Working… (details below)" if s["busy"] else "")
        for btn in list(self.busy_buttons):
            if btn.winfo_exists():
                btn.config(state="disabled" if s["busy"] else "normal")
            else:
                self.busy_buttons.remove(btn)
        self.pills.config(text=f"PS3 tools: {s['toolchain'].split(' (')[0]}\nPS3 package: {s['pkg']}\n"
                               f"360 tools: {s['x360_toolchain']}\n360 program: {s['x360_elf']}")
        self.root.after(300, self.poll)

    @staticmethod
    def tag_for(line: str) -> str:
        u = line.upper()
        if "[FAIL" in u or "[ERROR" in u or "MISMATCH" in u or "FAILED" in u:
            return "fail"
        if "[DIFF" in u or "[WARN" in u or "LOAD ERROR" in u:
            return "warn"
        if "[PASS" in u or "[OK" in u or "[SAME" in u or "[DONE" in u or "PASSED" in u:
            return "pass"
        return "cmd" if line.startswith("$ ") else ""

    def show_badge(self, which: str, st: dict):
        name = "PS3" if which == "ps3" else "360"
        if not self.watch.get(which):
            self.badges[which].config(text="")
            return
        text, color = BADGES.get(st["state"], (f"● {{n}}: {st['state']}", AMBER))
        text = text.format(n=name)
        model = str(st.get("model") or "")
        if st["state"] == "online" and model.startswith("Xbox 360 "):
            text += " · " + model[len("Xbox 360 "):].split(" (CPU")[0]  # e.g. "· Jasper"
        self.badges[which].config(text=text, fg=color)

    def status_loop(self):
        while True:
            for which in ("ps3", "x360"):
                if not self.watch.get(which):
                    continue
                if self.paused.get(which) == self.b.console_ident(which):
                    continue  # this key was refused: don't keep knocking with it (it would stay locked out)
                try:
                    st = self.b.console_status(which)
                except Exception:
                    st = {"state": "offline", "ident": self.b.console_ident(which)}
                if st["state"] in ("wrong-key", "locked"):
                    self.paused[which] = st["ident"]
                else:
                    self.paused.pop(which, None)
                self.status_q.put((which, st))
            for _ in range(16):  # 8 s, but notice new settings sooner
                time.sleep(0.5)

    def save_log(self):
        path = filedialog.asksaveasfilename(parent=self.root, title="Save the details log",
                                            defaultextension=".txt", initialfile="oracle-builder-log.txt")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log.get("1.0", "end"))
            self.status.set("Log saved.")

    def on_close(self):
        if self.b.busy and not messagebox.askyesno(
                "Still working", "A task is still running and will stop if you close the window. Close anyway?",
                parent=self.root):
            return
        self.root.destroy()

    def go(self, i: int):
        if not 0 <= i < len(STEPS):
            return
        if self.step == 1 and i > 1 and not self.check_settings():
            return
        if self.step == 0 and i > 0 and not (self.use_ps3.get() or self.use_360.get()):
            messagebox.showinfo("Pick a console", "Tick at least one console.", parent=self.root)
            return
        if self.step in (0, 1):
            self.save()
        self.step = i
        for k, lb in enumerate(self.step_labels):
            lb.config(fg=GREEN if k == i else (FG if k < i else MUTED), bg="#1f2937" if k == i else PANEL)
        for w in self.page.winfo_children():
            w.destroy()
        self.busy_buttons = [b for b in self.busy_buttons if b.winfo_exists()]
        (self.page_consoles, self.page_settings, self.page_build, self.page_install, self.page_test)[i]()
        self.back_btn.config(state="normal" if i > 0 else "disabled")
        self.next_btn.config(state="normal" if i < len(STEPS) - 1 else "disabled")

    def check_settings(self) -> bool:
        try:
            self.save()
            if self.use_ps3.get():
                self.b.validate(self.cfg(), require_ip=True)
            if self.use_360.get():
                self.b.validate_x360(self.cfg())
        except ValueError as exc:
            messagebox.showerror("Check the settings", str(exc), parent=self.root)
            return False
        return True

    def heading(self, title, sub):
        label(self.page, title, font=TITLE).pack(anchor="w")
        label(self.page, sub, fg=MUTED, wraplength=700).pack(anchor="w", pady=(2, 14))

    def console_box(self, title, enabled):
        box = panel(self.page, padx=16, pady=12)
        box.pack(fill="x", pady=(0, 12))
        label(box, title, fg=GREEN if enabled else MUTED, font=BOLD).pack(anchor="w")
        return box

    # ---------------------------------------------------------------- pages
    def page_consoles(self):
        self.heading("Which consoles do you have?",
                     "Each console runs a small program that executes single PowerPC instructions for your PC. "
                     "The tools it needs are downloaded into this folder; nothing is installed system-wide.")
        for var, name, need in (
                (self.use_ps3, "PlayStation 3", "Needs custom firmware or HEN, with webMAN MOD."),
                (self.use_360, "Xbox 360", "Any model (original, S or E). Needs XeLL: RGH/JTAG, the Peer Pressure "
                                           "soft mod, or Bad Update with XeLL Launch (README: \"Xbox 360: first "
                                           "time only\").")):
            box = panel(self.page, padx=16, pady=12)
            box.pack(fill="x", pady=(0, 12))
            tk.Checkbutton(box, text=name, variable=var, bg=PANEL, fg=FG, selectcolor=FIELD, activebackground=PANEL,
                           activeforeground=FG, font=("Sans", 13, "bold"), highlightthickness=0).pack(anchor="w")
            label(box, need, fg=MUTED, wraplength=640).pack(anchor="w", padx=26)
        label(self.page, "Keep the consoles on your own network only. They answer private LAN addresses and need "
                         "their key; never forward their ports to the internet.", fg=MUTED, wraplength=700
              ).pack(anchor="w", pady=(6, 0))

    def key_row(self, box, var):
        row = tk.Frame(box, bg=PANEL)
        e = entry(row, var, 30, show="•")
        e.pack(side="left", ipady=3)
        shown = tk.BooleanVar(value=False)

        def toggle():
            shown.set(not shown.get())
            e.config(show="" if shown.get() else "•")

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(var.get())
            self.status.set("Key copied.")

        for text, cmd in (("New", lambda: var.set(new_api_key())), ("Show", toggle), ("Copy", copy)):
            tk.Button(row, text=text, command=cmd, bg=BORDER, fg=FG, relief="flat", bd=0, padx=8, pady=3,
                      activebackground=BORDER, activeforeground=FG, cursor="hand2").pack(side="left", padx=(6, 0))
        return row

    def ip_port(self, g, ip_key, port_key):
        row = tk.Frame(g, bg=PANEL)
        entry(row, self.v[ip_key], 18).pack(side="left", ipady=3)
        label(row, "   Port", fg=MUTED).pack(side="left")
        tk.Label(row, bg=PANEL, width=1).pack(side="left")
        entry(row, self.v[port_key], 7).pack(side="left", ipady=3)
        return row

    def form(self, box, rows):
        grid = tk.Frame(box, bg=PANEL)
        grid.pack(anchor="w", pady=(8, 0))
        for r, (text, widget) in enumerate(rows):
            label(grid, text, fg=MUTED, width=16).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            widget(grid).grid(row=r, column=1, sticky="w", pady=3)

    # ---------------------------------------------------------------- connecting
    def find_consoles(self):
        """Search this PC's network for running oracles (in the background) and fill in what it finds."""
        self.save()
        self.find_btn.config(state="disabled", text="Searching…")

        def work():
            try:
                found = self.b.find_consoles()
                err = None
            except (ValueError, RuntimeError, OSError) as exc:
                found, err = None, str(exc)
            self.root.after(0, lambda: self.found_consoles(found, err))

        threading.Thread(target=work, daemon=True).start()

    def found_consoles(self, found, err):
        if err:
            messagebox.showerror("Couldn't search", err, parent=self.root)
        else:
            c = self.b.cfg
            for k in ("ps3_ip", "port", "x360_ip", "x360_port", "ps3_link", "x360_link"):
                self.v[k].set(c.get(k, ""))
            names = [n for w, n in (("ps3", "PS3"), ("x360", "Xbox 360")) if found[w]]
            if names:
                self.status.set("Found: " + " and ".join(names) + ". Settings filled in.")
            elif found["unknown"]:
                messagebox.showwarning("Wrong key", "A console answered but didn't accept the key in Settings.\n\n"
                                       "The key is built into the console program and never shown on the TV: "
                                       "rebuild and reinstall the console program.", parent=self.root)
            elif found.get("busy"):
                messagebox.showinfo("Console busy", "A console answered but was too busy to say which one it is "
                                    "(another program is using it).\n\nPress Find my consoles again in a moment.",
                                    parent=self.root)
            else:
                messagebox.showinfo("Nothing found", "No console answered on this network.\n\n"
                                    "• Start the oracle app on the console (its TV screen shows its address).\n"
                                    "• Keep the console and this PC on the same network (same router).\n"
                                    "• Or connect by USB cable or Bluetooth (PS3) below.", parent=self.root)
        self.go(self.step)

    def test_connection(self, which: str):
        """Ask one console right now and say what to do, in plain words."""
        self.save()
        name = "PS3" if which == "ps3" else "Xbox 360"
        self.status.set(f"Checking the {name}…")

        def work():
            st = self.b.console_status(which)
            self.status_q.put((which, st))
            tips = {
                "online": (f"The {name} is connected and ready.", "info"),
                "unset": (f"Enter the {name}'s address (it's on the oracle's TV screen), or press "
                          "\"Find my consoles\".", "warn"),
                "offline": (f"The {name} didn't answer.\n\nIs the oracle app running on it? Over the network, "
                            "check the address on its TV screen. Over a cable, check the cable is plugged in. "
                            "Over Bluetooth, start the Bluetooth link on this PC first.", "warn"),
                "wrong-key": (f"The {name} refused the key. Build the program and install it again, so it "
                              "gets the key that's in Settings.", "warn"),
                "locked": (f"The {name} locked this PC out after wrong keys. Wait a few minutes, fix the key, "
                           "then try again.", "warn"),
                "rebuild": (f"The {name} runs an older program. Build and Install again.", "warn"),
            }
            text, kind = tips.get(st["state"], (f"The {name} answered: {st['state']}", "warn"))

            def show():
                self.status.set("")
                (messagebox.showinfo if kind == "info" else messagebox.showwarning)("Connection", text, parent=self.root)

            self.root.after(0, show)

        threading.Thread(target=work, daemon=True).start()

    def connect_row(self, g, which: str, ip_key: str, port_key: str):
        """How the PC reaches a console: network address, USB cable, a Bluetooth adapter in the console,
        or Bluetooth as a keyboard (PS3 only)."""
        link = self.v[f"{which}_link"]
        modes = ["Network", "USB cable", "BT adapter"] + (["Bluetooth"] if which == "ps3" else [])
        cur = ("Bluetooth" if link.get() == "bluetooth" else "BT adapter" if BT_ADDR_RE.fullmatch(link.get().strip())
               else "USB cable" if link.get() else "Network")
        mode = tk.StringVar(value=cur)
        row = tk.Frame(g, bg=PANEL)
        menu = tk.OptionMenu(row, mode, *modes)
        menu.config(bg=BORDER, fg=FG, activebackground=BORDER, activeforeground=FG, relief="flat",
                    highlightthickness=0, width=10)
        menu["menu"].config(bg=PANEL, fg=FG)
        menu.pack(side="left")
        detail = tk.Frame(row, bg=PANEL)
        detail.pack(side="left", padx=(8, 0))

        def show(*_):
            for w in detail.winfo_children():
                w.destroy()
            m = mode.get()
            if m == "Network":
                if link.get():
                    link.set("")
                self.ip_port(detail, ip_key, port_key).pack(side="left")
            elif m == "USB cable":
                ports = self.b.serial_ports()
                if link.get() in ("", "bluetooth"):
                    link.set(ports[0] if ports else "")
                choices = ports or ["(no USB serial adapter found)"]
                pm = tk.OptionMenu(detail, link, *choices)
                pm.config(bg=FIELD, fg=FG, activebackground=BORDER, activeforeground=FG, relief="flat",
                          highlightthickness=0)
                pm["menu"].config(bg=PANEL, fg=FG)
                pm.pack(side="left")
                tk.Button(detail, text="Refresh", command=show, bg=BORDER, fg=FG, relief="flat", bd=0, padx=8,
                          pady=3, activebackground=BORDER, activeforeground=FG, cursor="hand2"
                          ).pack(side="left", padx=(6, 0))
                if not ports:
                    link.set("")
            elif m == "BT adapter":
                if not BT_ADDR_RE.fullmatch(link.get().strip()):
                    link.set("")
                e = tk.Entry(detail, textvariable=link, width=19, bg=FIELD, fg=FG, insertbackground=FG, relief="flat")
                e.pack(side="left")
                label(detail, " the address on the TV (USB Bluetooth adapter in the console)", fg=MUTED,
                      font=("Sans", 9)).pack(side="left")
            else:
                link.set("bluetooth")

                def copy():
                    try:
                        self.b.ensure_bt_deps()
                    except RuntimeError:
                        pass  # busy with another task: the bridge says what's missing if it is
                    key = self.v["api_key"].get().strip()
                    cmd = self.b.bt_command().replace("<key>", key)
                    self.root.clipboard_clear()
                    self.root.clipboard_append(cmd)
                    self.status.set("Bluetooth start command copied: paste it into a terminal.")

                tk.Button(detail, text="Copy start command", command=copy, bg=BORDER, fg=FG, relief="flat", bd=0,
                          padx=8, pady=3, activebackground=BORDER, activeforeground=FG, cursor="hand2"
                          ).pack(side="left")
                label(detail, " first time: see README \"Bluetooth link\"", fg=MUTED, font=("Sans", 9)
                      ).pack(side="left")

        mode.trace_add("write", show)
        show()
        return row

    def page_settings(self):
        self.heading("Settings", "How your PC reaches each console, and the key that lets it in. "
                                 "The key is built into the console program, so rebuild after changing it.")
        v = self.v
        top = panel(self.page, padx=16, pady=12)
        top.pack(fill="x", pady=(0, 12))
        row = tk.Frame(top, bg=PANEL)
        row.pack(anchor="w")
        self.find_btn = button(row, "Find my consoles", self.find_consoles, GREEN)
        self.find_btn.pack(side="left")
        label(row, "  Start the oracle app on each console first. This searches your own network only.",
              fg=MUTED).pack(side="left")
        if self.use_ps3.get():
            box = self.console_box("PlayStation 3", True)
            self.form(box, [
                ("Connect by", lambda g: self.connect_row(g, "ps3", "ps3_ip", "port")),
                ("Key", lambda g: self.key_row(g, v["api_key"])),
                ("webMAN user", lambda g: entry(g, v["ftp_user"], 18)),
                ("webMAN password", lambda g: entry(g, v["ftp_pass"], 18, show="•")),
            ])
            button(box, "Test connection", lambda: self.test_connection("ps3"), BLUE).pack(anchor="w", pady=(8, 0))
        if self.use_360.get():
            box = self.console_box("Xbox 360", True)

            def usb_row(g):
                row = tk.Frame(g, bg=PANEL)
                entry(row, v["x360_usb"], 30).pack(side="left", ipady=3)
                tk.Button(row, text="Browse", bg=BORDER, fg=FG, relief="flat", bd=0, padx=8, pady=3,
                          activebackground=BORDER, activeforeground=FG, cursor="hand2",
                          command=lambda: v["x360_usb"].set(filedialog.askdirectory(
                              parent=self.root, title="USB stick (FAT32) root folder") or v["x360_usb"].get())
                          ).pack(side="left", padx=(6, 0))
                return row

            self.form(box, [
                ("Connect by", lambda g: self.connect_row(g, "x360", "x360_ip", "x360_port")),
                ("Key", lambda g: self.key_row(g, v["x360_key"])),
                ("USB stick folder", usb_row),
            ])
            button(box, "Test connection", lambda: self.test_connection("x360"), BLUE).pack(anchor="w", pady=(8, 0))
        tk.Button(self.page, text="Advanced settings…", command=self.advanced, bg=BG, fg=MUTED, bd=0,
                  highlightthickness=0, activebackground=BG, activeforeground=FG, cursor="hand2").pack(anchor="w")

    def advanced(self):
        win = tk.Toplevel(self.root, bg=BG, padx=20, pady=16)
        win.title("Advanced settings")
        win.transient(self.root)
        label(win, "Advanced settings", font=TITLE).pack(anchor="w", pady=(0, 10))
        box = panel(win, padx=14, pady=10)
        box.pack(fill="x")
        self.form(box, [
            ("PS3 app title (XMB)", lambda g: entry(g, self.v["title"], 28)),
            ("PS3 app ID (9 chars)", lambda g: entry(g, self.v["appid"], 12)),
            ("360 toolchain folder", lambda g: entry(g, self.v["x360_devkit"], 34)),
        ])
        label(win, "360 toolchain folder: an existing libxenon toolchain (DEVKITXENON).\n"
                   "Leave it blank to build one in .xenondev/ (Build step).\n\n"
                   "USB cable (Settings > Connect by): two USB-to-TTL serial adapters (PL2303 at the console\n"
                   "end) wired as in the README. Never join a console and the PC with a plain USB cable:\n"
                   "it can damage the USB ports.",
              fg=MUTED).pack(anchor="w", pady=8)
        button(win, "Done", lambda: (self.save(), win.destroy()), GREEN).pack(anchor="e")

    def page_build(self):
        self.heading("Build", "Get the tools once, then build each console program. Building again is quick.")
        if self.use_ps3.get():
            box = self.console_box("PlayStation 3", True)
            label(box, "Tools: downloads the PS3 toolchain (a few minutes).", fg=MUTED).pack(anchor="w")
            row = tk.Frame(box, bg=PANEL)
            row.pack(anchor="w", pady=(8, 0))
            self.busy_button(row, "1. Get PS3 tools", self.act(self.b.action_setup)).pack(side="left")
            self.busy_button(row, "2. Build PS3 package", self.act(self.b.action_build), GREEN).pack(side="left", padx=8)
        if self.use_360.get():
            box = self.console_box("Xbox 360", True)
            label(box, "Tools: compiles the libxenon toolchain once (30–90 minutes; you can leave it running).",
                  fg=MUTED).pack(anchor="w")
            row = tk.Frame(box, bg=PANEL)
            row.pack(anchor="w", pady=(8, 0))
            self.busy_button(row, "1. Get 360 tools", self.act(self.b.action_x360_toolchain)).pack(side="left")
            self.busy_button(row, "2. Build 360 program", self.act(self.b.action_x360_build), GREEN).pack(side="left", padx=8)
        self.busy_button(self.page, "Clean build files", lambda: messagebox.askyesno(
            "Clean", "Delete built programs and temporary files? Tools are kept.", parent=self.root)
            and self.run(self.b.action_clean)).pack(anchor="w")

    def page_install(self):
        self.heading("Install", "Put the program on each console and start it. Its screen shows the address to use.")
        if self.use_ps3.get():
            box = self.console_box("PlayStation 3", True)
            label(box, "With the PS3 on the XMB and webMAN MOD running, this uploads the package and starts\n"
                       "the install. Then start \"" + (self.v["title"].get() or "PS3 Math Oracle") +
                  "\" from the XMB.", fg=MUTED).pack(anchor="w")
            self.busy_button(box, "Send to PS3", lambda: messagebox.askyesno(
                "Send to PS3", f"Upload and install on {self.v['ps3_ip'].get()}?", parent=self.root)
                and self.run(self.b.action_deploy, self.cfg()), GREEN).pack(anchor="w", pady=(8, 0))
        if self.use_360.get():
            box = self.console_box("Xbox 360", True)
            label(box, "First time on a 360 that isn't modded? Press \"Put Peer Pressure on the stick\" and follow\n"
                       "\"Xbox 360: first time only\" in the README (once, about 30 minutes).\n"
                       "1. Plug in the USB stick and press Copy: it becomes xenon.elf on the stick.\n"
                       "2. On the 360, with the stick plugged in, start XeLL: Peer Pressure: power on with the eject\n"
                       "    button. Bad Update: start it, then open XeLL Launch. RGH/JTAG: boot XeLL.\n"
                       "3. XeLL starts the oracle; the TV shows its address and board model.", fg=MUTED).pack(anchor="w")
            def confirm_usb(title, fn):
                def go():
                    stick = self.v["x360_usb"].get().strip()
                    if not stick:
                        messagebox.showerror("Pick a USB stick", "Set the USB stick folder in Settings first.", parent=self.root)
                        return
                    if messagebox.askyesno(title, f"{title} on this FAT32 USB stick?\n\n{stick}", parent=self.root):
                        self.run(fn, self.cfg())
                return go
            self.busy_button(box, "Put Peer Pressure on the stick (first time only)",
                             confirm_usb("Put Peer Pressure on stick", self.b.action_x360_softmod_usb)).pack(anchor="w", pady=(8, 0))
            tk.Checkbutton(box, text="This 360 is a 360 E (for the Bad Update stick)", variable=self.x360_is_e,
                           bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL, activeforeground=FG
                           ).pack(anchor="w", pady=(8, 0))
            self.busy_button(box, "Or: make the Bad Update stick (from x360/badupdate/)",
                             confirm_usb("Make the Bad Update stick", self.b.action_x360_badupdate_usb)).pack(anchor="w", pady=(4, 0))
            self.busy_button(box, "Copy to USB stick", confirm_usb("Copy xenon.elf to stick", self.b.action_x360_deploy), GREEN
                             ).pack(anchor="w", pady=(8, 0))

    def page_test(self):
        self.heading("Test", "Self-tests check answers the architecture defines (fused rounding, saturation, carry, "
                             "vector maths). Compare runs the same inputs on both consoles and lists differences. "
                             "Speed test runs 4 million console-generated cases and shows cases per second.")
        box = panel(self.page, padx=16, pady=12)
        box.pack(fill="x", pady=(0, 12))
        row = tk.Frame(box, bg=PANEL)
        row.pack(anchor="w")
        if self.use_ps3.get():
            self.busy_button(row, "Self-test PS3", lambda: self.run(self.b.action_selftest, self.cfg(), "ps3"),
                             GREEN).pack(side="left", padx=(0, 8))
        if self.use_360.get():
            self.busy_button(row, "Self-test 360", lambda: self.run(self.b.action_selftest, self.cfg(), "x360"),
                             GREEN).pack(side="left", padx=(0, 8))
        if self.use_ps3.get() and self.use_360.get():
            self.busy_button(row, "Compare PS3 vs 360", self.act(self.b.action_compare), BLUE).pack(side="left")
        row_speed = tk.Frame(box, bg=PANEL)
        row_speed.pack(anchor="w", pady=(10, 0))
        for which, name, on in (("ps3", "PS3", self.use_ps3.get()), ("x360", "360", self.use_360.get())):
            if on:
                self.busy_button(row_speed, f"Speed test {name}",
                                 lambda w=which: self.run(self.b.action_speedtest, self.cfg(), w)).pack(side="left", padx=(0, 8))
        row2 = tk.Frame(box, bg=PANEL)
        row2.pack(anchor="w", pady=(10, 0))
        def open_console_page(ip_key, port_key):
            ip, port = self.v[ip_key].get().strip(), self.v[port_key].get().strip()
            if not is_lan_ipv4(ip) or not port.isdigit() or not (1024 <= int(port) <= 65535):
                messagebox.showwarning("Invalid address", "Enter a private LAN IPv4 address and valid port first.", parent=self.root)
                return
            webbrowser.open(f"http://{ip}:{port}/")
        if self.use_ps3.get():
            button(row2, "Open PS3 page", lambda: open_console_page("ps3_ip", "port")).pack(side="left", padx=(0, 8))
        if self.use_360.get():
            button(row2, "Open 360 page", lambda: open_console_page("x360_ip", "x360_port")).pack(side="left", padx=(0, 8))
        self.busy_button(row2, "Export MCP tools", self.act(self.b.action_export_mcp)).pack(side="left")
        label(self.page, "More: tools/oracle_client.py records cases, exports Rust and C tables, and checks your own "
                         "emulator or recompiler against the hardware (see README.md).", fg=MUTED, wraplength=700
              ).pack(anchor="w")


def main():
    ensure_local_state_dirs()
    root = tk.Tk()
    root.configure(bg=BG)
    root.withdraw()
    dlg = PasswordDialog(root, AuthManager(LOCAL_STATE / "builder_auth.json"))
    root.wait_window(dlg)
    if not dlg.ok:
        root.destroy()
        return 0
    root.deiconify()
    Wizard(root, BuilderBackend())
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
