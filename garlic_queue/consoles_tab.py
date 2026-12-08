"""The Consoles tab: set up, build, install and test the PS3 / Xbox 360 instruction oracle in garlic-queue's own
window (README section 9b).

Four numbered pages, left to right: 1 Settings, 2 Build, 3 Install, 4 Test. The oracle's own build engine does the
work (see consoles.builder); this tab only collects the settings, starts its steps and shows what it says.

Safety:
- Keys are made for you, kept hidden and never shown, copied or logged; the webMAN password too. Every line of
  output has them wiped out before it is shown.
- Anything that changes a console (sending the PS3 package, new keys) asks first, and so does deleting build files.
- One step at a time: buttons that start a step are off while one runs.
- The status check stops knocking on a console that refused the key, so it doesn't lock this PC out.
"""
import queue
import threading
import time
import webbrowser
from pathlib import Path

from . import config, console_use, consoles, logs

# How the PS3 package travels and where its files end up (README section 9b has the long version).
PS3_LAYOUT = """\
On this PC, in the oracle's folder:   ps3-math-node.gnpdrm.pkg  (or ps3-math-node.pkg)
Send to PS3 does two things through webMAN MOD:
  1. FTP upload (port 21)    ->  /dev_hdd0/packages/ps3-math-node.pkg
  2. asks webMAN to install  ->  http://<PS3>/install_ps3/dev_hdd0/packages/ps3-math-node.pkg
Installed on the PS3:
  /dev_hdd0/game/MATHV0001/          the app's folder (MATHV0001 = the App ID on page 1)
    PARAM.SFO                        name and ID the XMB shows ("PS3 Math Oracle")
    ICON0.PNG                        the icon
    USRDIR/EBOOT.BIN                 the program itself (the key is built into it)
    USRDIR/config.txt                its port, written by the app when you change it
USB stick instead: the .pkg goes in the stick's top folder (FAT32); install it with
  Game > Package Manager > Install Package Files > Standard."""

# The same for the Xbox 360: nothing is installed on the 360; XeLL starts the program from the USB stick each time.
X360_LAYOUT = """\
On this PC, in the oracle's folder:   x360/xenon_oracle.elf32
Copy to USB stick puts it on the stick (FAT32), in its top folder:
  <USB stick>/xenon.elf              the program (XeLL looks for exactly this name)
Other files and folders on the stick are fine, the PS3's .pkg too (one stick can serve both consoles).
Only these files at the top get in the way: XeLL starts kboot.conf, updxell.bin, updflash.bin (which
  re-flashes the console!), xenon.z or vmlinux instead of xenon.elf, so the copy refuses if one is there.
On the 360: stick in any USB port, network cable in, then start XeLL:
  Peer Pressure  power on with the eject button
  Bad Update     start Bad Update, then open Apps > XeLL Launch on the stick
  RGH / JTAG     power on with the eject button (or as your XeLL setup says)
First time, on a 360 that isn't modded: follow "Xbox 360: first time only" in console-oracle/README.md.
XeLL finds xenon.elf and starts it. The TV shows the oracle's address and the board.
The oracle writes nothing to the 360; start XeLL again to run it again."""

# Files XeLL Reloaded starts before xenon.elf (its README lists the search order). updflash.bin rewrites the
# console's flash memory, so the copy never runs with one on the stick.
XELL_FIRST = ("updflash.bin", "updxell.bin", "kboot.conf", "xenon.z", "vmlinux")


def xell_problem(stick):
    """Why XeLL wouldn't start the oracle from this stick (a file it prefers is there), or None."""
    try:
        # Files only: XeLL loads files by these names; a folder (PS3/, a soft mod's folders) is never started.
        names = {p.name.lower(): p.name for p in Path(stick).iterdir() if p.is_file()}
    except OSError as e:
        return f"The USB stick folder can't be read ({e})."
    found = [names[n] for n in XELL_FIRST if n in names]
    if not found:
        return None
    danger = " updflash.bin would re-flash the console's memory!" if "updflash.bin" in [f.lower() for f in found] \
        else ""
    return (f"The stick has {', '.join(found)} at its top: XeLL starts that instead of the oracle.{danger} Move it "
            "off the stick (or use another stick), then try again.")


STATUS_TEXT = {
    "online": "online and ready", "unset": "no address yet (page 1)",
    "offline": "not answering (oracle app not running, or wrong address)",
    "busy": "online, busy with another program right now (a math feed or sweep): it takes turns",
    "app-closed": "the console is on, but the oracle app isn't open: start it from the console's menu",
    "wrong-key": "refused the key: build and install again", "locked": "locked this PC out after wrong keys: wait",
    "rebuild": "runs an older program: build and install again",
    "no-key": "answers, but no key is known here: build and install from this PC, or set its key variable",
    "unused": "not used (ticked off above)",
}


def build(parent, base_settings, settings_file, colors, on_status=None, on_servers_moved=None):
    """The tab. `on_status(which, status)` (optional) hears each console check, for the window's own lights;
    `on_servers_moved(names)` (optional, on the window's thread) hears that Find my consoles saved a model server's
    new address."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from .gui import scroll_area, scrolled, status_light

    # The whole tab scrolls when the window is too short for it; the numbered pages scroll inside it too.
    outer, frame = scroll_area(parent, colors, padding=14)
    ttk.Label(frame, text="Real PS3 and Xbox 360 consoles as instruction checkers (optional)",
              style="Heading.TLabel").pack(anchor="w")
    ttk.Label(frame, wraplength=760, justify="left", style="Muted.TLabel",
              text="Your consoles run single PowerPC instructions and send back the exact result bits, to check a "
                   "decompilation, recompilation or emulator. Work through the numbered pages left to right. "
                   "Keys are made for you and never shown.").pack(anchor="w", pady=(2, 8))

    # -------------------------------------------------------------- the oracle's folder and which consoles
    top = ttk.Frame(frame)
    top.pack(fill="x")
    top.columnconfigure(1, weight=1)
    ttk.Label(top, text="Oracle folder").grid(row=0, column=0, sticky="w", padx=(0, 8))
    folder_var = tk.StringVar(master=frame, value=base_settings().oracle_dir)
    ttk.Entry(top, textvariable=folder_var).grid(row=0, column=1, sticky="ew")
    ttk.Label(top, text="blank = the copy that comes with garlic-queue", style="Muted.TLabel", wraplength=300).grid(
        row=1, column=1, sticky="w")
    use_ps3 = tk.BooleanVar(master=frame, value=True)
    use_360 = tk.BooleanVar(master=frame, value=True)
    status_var = tk.StringVar(master=frame, value="")
    tools_var = tk.StringVar(master=frame, value="")
    # A light for each console (green online, amber answering but something's wrong, red not answering, grey not
    # set up or not ticked), with what to do about it next to it.
    lights_box = ttk.Frame(frame)
    lights_box.pack(fill="x", pady=(8, 0))
    lights = {}
    for which, name in (("ps3", "PlayStation 3"), ("x360", "Xbox 360")):
        lights[which] = status_light(lights_box, colors, name)
        lights[which].pack(anchor="w")
    status_label = ttk.Label(frame, textvariable=status_var, justify="left", wraplength=700)
    tools_label = ttk.Label(frame, textvariable=tools_var, style="Muted.TLabel", justify="left", wraplength=700)
    tools_label.pack(anchor="w", pady=(2, 6))

    def say_status(text):
        """The line under the lights: shown only when there is something to say."""
        if status_var.get() != text:
            status_var.set(text)
        if text and not status_label.winfo_manager():
            status_label.pack(anchor="w", fill="x", before=tools_label)
        elif not text and status_label.winfo_manager():
            status_label.pack_forget()

    panes = ttk.PanedWindow(frame, orient="vertical")
    panes.pack(fill="both", expand=True)
    steps = ttk.Notebook(panes)
    panes.add(steps, weight=3)
    log_holder = ttk.Frame(panes)
    ttk.Label(log_holder, text="Details", style="Heading.TLabel").pack(anchor="w", pady=(6, 2))
    log_box, log = scrolled(log_holder, lambda p: tk.Text(
        p, height=5, wrap="word", relief="flat", background=colors["panel"], foreground=colors["fg"],
        insertbackground=colors["fg"], font=("TkFixedFont", 9), padx=8, pady=6))
    log_box.pack(fill="both", expand=True)
    panes.add(log_holder, weight=2)
    for tag, color in (("pass", colors["accent"]), ("fail", "#e5534b"), ("warn", "#d29922")):
        log.tag_configure(tag, foreground=color)

    state = {"backend": None, "log_index": 0, "paused": {}, "secrets": [], "watch": {}, "busy": False,
             "snapshot": None}
    wake = threading.Event()         # set to check the consoles now instead of at the next 8 s tick
    lines = queue.Queue()            # lines for the Details box from any thread
    statuses = queue.Queue()         # (console, status) from the status thread
    step_buttons = []                # off while a step runs

    console_log = logs.console_logger()

    def show(line):
        for secret in state["secrets"]:
            line = line.replace(secret, "***")
        console_log.info(line)                    # kept in console-oracle.log (masked again there)
        upper = line.upper()
        tag = ("fail" if any(w in upper for w in ("[FAIL", "[ERROR", "MISMATCH", "FAILED", "CAN'T START")) else
               "warn" if any(w in upper for w in ("[DIFF", "[WARN", "NOTE:")) else
               "pass" if any(w in upper for w in ("[PASS", "[OK", "[SAME", "[DONE", "PASSED")) else "")
        log.configure(state="normal")
        log.insert("end", line + "\n", tag)
        log.see("end")
        log.configure(state="disabled")

    # -------------------------------------------------------------- settings for the oracle's engine
    fields = {}

    def field_var(name, value=""):
        fields[name] = tk.StringVar(master=frame, value=value)
        return fields[name]

    def current_settings():
        from dataclasses import replace
        s = replace(base_settings(), oracle_dir=folder_var.get().strip())
        s.base_dir = str(Path(settings_file).parent)
        return s

    def cfg():
        data = {name: var.get().strip() for name, var in fields.items()}
        data["ftp_pass"] = fields["ftp_pass"].get()          # a password may start or end with a space
        data["ftp_user"] = data["ftp_user"] or "anonymous"
        data["use_ps3"] = "1" if use_ps3.get() else "0"
        data["use_360"] = "1" if use_360.get() else "0"
        return data

    def backend():
        """The engine, or None after saying why not."""
        if state["backend"] is None:
            try:
                state["backend"] = consoles.builder(current_settings())
            except Exception as e:  # noqa: BLE001 - say it, don't crash the window
                show(f"[FAIL] {e}")
                return None
            c = state["backend"].cfg
            saved = consoles.builder_saved(current_settings())
            for name, var in fields.items():
                # Before anything is saved the engine fills in example addresses: show blanks instead.
                var.set(c.get(name, "") if saved or name not in ("ps3_ip", "x360_ip") else "")
            use_ps3.set(c.get("use_ps3", "1") != "0")
            use_360.set(c.get("use_360", "1") != "0")
            state["secrets"] = consoles.secrets_in(c)
            state["log_index"] = 0
        return state["backend"]

    def save_settings():
        b = backend()
        if b:
            b.save_cfg(cfg())
            state["secrets"] = consoles.secrets_in(b.cfg)
            wake.set()                    # check the consoles with the new settings now
        return b

    def use_folder():
        try:
            config.set_value_in_file(settings_file, "oracle_dir", folder_var.get().strip())
        except (OSError, ValueError) as e:
            show(f"[FAIL] not saved: {e}")
            return
        state["backend"] = None
        problem = consoles.builder_problem(current_settings())
        if problem:
            show(f"[WARN] {problem}")
        elif backend():
            show("[OK] Oracle folder saved. Start with page 1.")

    def browse_folder():
        chosen = filedialog.askdirectory(parent=frame, initialdir=str(Path.home()),
                                         title="The oracle's folder (it has tools/oracle_client.py)")
        if chosen:
            folder_var.set(chosen)
            use_folder()

    ttk.Button(top, text="Browse", command=browse_folder).grid(row=0, column=2, padx=(6, 0))
    ttk.Button(top, text="Use this folder", command=use_folder).grid(row=0, column=3, padx=(6, 0))
    ticks = ttk.Frame(top)
    ticks.grid(row=2, column=1, columnspan=3, sticky="w", pady=(6, 0))
    ttk.Label(top, text="Consoles").grid(row=2, column=0, sticky="nw", pady=(6, 0))
    # One per line, so neither is cut off in a narrow window.
    ttk.Checkbutton(ticks, text="PlayStation 3 (custom firmware or HEN, with webMAN MOD)",
                    variable=use_ps3).pack(anchor="w")
    ttk.Checkbutton(ticks, text="Xbox 360 (any model that can start XeLL)", variable=use_360).pack(anchor="w")

    def start(title, work, *, needs_runtime=False, confirm=None):
        """Runs one of the engine's steps. `work(engine, settings_dict)` starts it (the engine runs it in the
        background and reports in the Details box)."""
        if confirm and not messagebox.askyesno(title, confirm, parent=frame):
            return
        b = save_settings()
        if not b:
            return
        if b.busy or state["busy"]:
            show("[WARN] another step is still running; wait for it to finish.")
            return
        show(f"--- {title} ---")
        data = cfg()

        def run():
            state["busy"] = True
            try:
                if needs_runtime and not consoles.prepare_runtime(current_settings(), lines.put):
                    return
                work(b, data)
            except (ValueError, RuntimeError) as e:
                lines.put(f"[FAIL] {e}")
            except Exception as e:  # noqa: BLE001
                lines.put(f"[FAIL] {type(e).__name__}: {e}")
            finally:
                state["busy"] = False
        threading.Thread(target=run, daemon=True).start()

    def wait_for_engine(b, started):
        """Waits for the engine's background step to end. Returns the log lines it wrote."""
        while b.busy:
            time.sleep(0.5)
        with b.lock:
            return list(b.logs[-80:])

    def ps3_steps(install):
        """The PS3 in one go: get the tools (only the first time), build the .pkg, and (install=True) send it to the
        PS3 through webMAN MOD and start its install. Each step must really have worked before the next starts."""
        def work(b, data):
            def say(text):
                lines.put(text)
            if not b.get_state()["toolchain"].startswith("Ready"):
                say("Step 1 of 3: getting the PS3 tools (only this first time; a few minutes)...")
                b.action_setup(data)
                wait_for_engine(b, time.time())
                if not b.get_state()["toolchain"].startswith("Ready"):
                    say("[FAIL] The PS3 tools didn't download. The Details above say why (often: no internet).")
                    return
            else:
                say("Step 1 of 3: the PS3 tools are already here.")
            say("Step 2 of 3: making the PS3 package (.pkg)...")
            began = time.time()
            b.action_build(data)
            wait_for_engine(b, began)
            pkg = b.get_best_pkg()
            if pkg is None or pkg.stat().st_mtime < began - 2:
                say("[FAIL] The package wasn't made. The Details above say why.")
                return
            say(f"[OK] Package made: {pkg.name}, in {pkg.parent}")
            if not install:
                say("Done. To install it from a USB stick: page 3, Copy the .pkg to a USB stick.")
                frame.after(0, lambda: open_folder(pkg.parent))
                return
            if not str(data.get("ps3_ip", "")).strip():
                say("[WARN] The package is made, but the PS3's address is empty, so it can't be sent. Put the "
                    "address on page 1 (on the PS3: Settings > Network Settings > Settings and Connection Status "
                    "List, the IP Address line), then press Send to PS3 on page 3.")
                return
            say("Step 3 of 3: sending it to the PS3 and installing it with webMAN MOD...")
            b.action_deploy(data)
            log = wait_for_engine(b, time.time())
            if any("[FTP OK]" in line for line in log):
                say("[OK] Sent and installing. On the PS3: wait for the install to finish, then start "
                    "\"PS3 Math Oracle\" from the Game column of the XMB.")
            else:
                say("[FAIL] It couldn't be sent. Check that the PS3 is on, webMAN MOD is running, and the address "
                    "and webMAN user/password on page 1 are right. Or install from a USB stick (page 3).")
        return work

    def x360_steps():
        """The 360 in one go: get the tools (only the first time: 30 to 90 minutes), build the program, copy it to
        the USB stick as xenon.elf. Each step must really have worked before the next starts."""
        def work(b, data):
            say = lines.put
            stick = str(data.get("x360_usb", "")).strip()
            if not stick:
                say("[FAIL] Pick the USB stick first: page 1, USB stick, Browse.")
                return
            problem = xell_problem(stick)
            if problem:
                say(f"[FAIL] {problem}")
                return
            if b.get_state()["x360_toolchain"] != "Ready":
                say("Step 1 of 3: getting the Xbox 360 tools (only this first time; 30 to 90 minutes)...")
                b.action_x360_toolchain(data)
                wait_for_engine(b, time.time())
                if b.get_state()["x360_toolchain"] != "Ready":
                    say("[FAIL] The 360 tools weren't made. The Details above say why.")
                    return
            else:
                say("Step 1 of 3: the 360 tools are already here.")
            say("Step 2 of 3: building the 360 program...")
            b.action_x360_build(data)
            log = wait_for_engine(b, time.time())
            if b.get_state()["x360_elf"] == "Not built" or any("[ERROR]" in line for line in log[-20:]):
                say("[FAIL] The 360 program wasn't built. The Details above say why.")
                return
            say("Step 3 of 3: copying it to the USB stick as xenon.elf...")
            b.action_x360_deploy(data)
            say("[OK] On the stick. Now: eject it, plug it into the 360 with a network cable in, and start XeLL "
                "(page 3 shows how). The TV shows the oracle's address.")
        return work

    def copy_x360():
        problem = xell_problem(fields["x360_usb"].get().strip()) if fields["x360_usb"].get().strip() else \
            "Pick the USB stick first: page 1, USB stick, Browse."
        if problem:
            show(f"[FAIL] {problem}")
            return
        start("Copy to USB stick", lambda e, d: e.action_x360_deploy(d))

    def open_folder(path):
        from .gui import open_file
        try:
            open_file(path)
        except OSError:
            pass

    def copy_to_usb():
        b = state["backend"] or save_settings()
        if not b:
            return
        pkg = b.get_best_pkg()
        if pkg is None:
            show("[WARN] There is no .pkg yet. Press Only make the .pkg file (page 2) first.")
            return
        stick = filedialog.askdirectory(parent=frame, initialdir=str(Path.home()),
                                        title="Pick the USB stick (FAT32): the .pkg goes in its top folder")
        if not stick:
            return
        target = Path(stick) / "ps3-math-node.pkg"
        try:
            import shutil
            shutil.copyfile(pkg, target)
        except OSError as e:
            show(f"[FAIL] Couldn't copy to the stick: {e}")
            return
        show(f"[OK] Copied to {target}. Eject the stick, plug it into the PS3 (the right-most USB port if it isn't found), then on the "
             "XMB: Game > Package Manager > Install Package Files > Standard > PS3 Math Oracle.")

    def step_button(parent, text, command):
        b = ttk.Button(parent, text=text, command=command)
        step_buttons.append(b)
        return b

    def page(title):
        outer, p = scroll_area(steps, colors, padding=10, height=170)      # scrolls when the window is short
        steps.add(outer, text=title)
        return p

    def box(parent, title):
        b = ttk.Frame(parent)
        b.pack(fill="x", pady=(0, 10))
        ttk.Label(b, text=title, style="Heading.TLabel").grid(row=0, column=0, columnspan=4, sticky="w")
        return b

    def row(b, r, caption, widget, note="", note_below=False):
        ttk.Label(b, text=caption).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=2)
        widget.grid(row=r, column=1, columnspan=2 if note_below else 1, sticky="w", pady=2)
        if note and note_below:          # a wide widget: its note goes under it, not far off to the right
            ttk.Label(b, text=note, style="Muted.TLabel").grid(row=r + 1, column=1, columnspan=2, sticky="w")
        elif note:
            ttk.Label(b, text=note, style="Muted.TLabel").grid(row=r, column=2, sticky="w", padx=(8, 0))

    # -------------------------------------------------------------- 1 Settings
    p1 = page("1  Settings")
    finder = ttk.Frame(p1)
    finder.pack(fill="x", pady=(0, 8))

    def find():
        # Never a silent button (owner 12-08: "the find my console one seems like it doesn't work anymore"): every
        # failure, expected or not, is said in Details and kept in console-oracle.log.
        try:
            b = save_settings()
        except Exception as e:  # noqa: BLE001 - say it, don't fail silently
            show(f"[FAIL] couldn't save the settings before searching: {type(e).__name__}: {e}")
            return
        if not b:
            return              # backend() already said why
        show("Searching your own network for running oracles and model servers...")

        def run():
            try:
                found = b.find_consoles()
            except (ValueError, RuntimeError, OSError) as e:
                lines.put(f"[FAIL] couldn't search for consoles: {e}")
            except Exception as e:  # noqa: BLE001 - an unexpected error used to end the search silently
                lines.put(f"[FAIL] the console search stopped: {type(e).__name__}: {e}")
            else:
                try:
                    frame.after(0, lambda: found_consoles(found))
                except (RuntimeError, tk.TclError):
                    pass        # the window is closing
            try:
                find_model_servers()
            except Exception as e:  # noqa: BLE001
                lines.put(f"[WARN] the model-server search stopped: {type(e).__name__}: {e}")
        threading.Thread(target=run, daemon=True).start()

    def find_model_servers():
        """The laptops and other model servers too (garlic_queue/find_servers.py): a set-up server found at a new
        address is saved; a new one is listed. Its key goes only to servers found, never shown."""
        from . import config as gq_config, find_servers
        try:
            s = gq_config.load(str(settings_file), environ={}) if Path(settings_file).is_file() else base_settings()
            results, new = find_servers.find(s)
            moved = find_servers.save_moved(s, results, settings_file) if Path(settings_file).is_file() else []
        except (ValueError, RuntimeError, OSError) as e:
            lines.put(f"[WARN] couldn't search for model servers: {e}")
            return
        for line in find_servers.report_lines(results, new, saved=bool(moved) or not any(
                state in ("moved", "paired") for state, _ in results.values())):
            lines.put(line)
        if moved and on_servers_moved:
            frame.after(0, lambda: on_servers_moved(moved))

    def found_consoles(found):
        c = state["backend"].cfg
        for name in ("ps3_ip", "port", "x360_ip", "x360_port"):
            fields[name].set(c.get(name, ""))
        names = [n for w, n in (("ps3", "PS3"), ("x360", "Xbox 360")) if found.get(w)]
        if names:
            show("[OK] Found: " + " and ".join(names) + ". Addresses filled in.")
        elif found.get("unknown"):
            show("[WARN] A console answered but refused the key: build and install again (pages 2 and 3).")
        elif found.get("busy"):
            show("[WARN] A console answered but was too busy to say which one it is (another program is using it). "
                 "Press Find my consoles again in a moment.")
        else:
            show("[WARN] No console answered. Start the oracle app on the console (its TV shows its address), and "
                 "keep it on the same network as this PC.")

    ttk.Button(finder, text="Find my consoles", command=find).pack(side="left")
    ttk.Label(finder, text="  Start the oracle app on each console first. Searches your own network only.",
              style="Muted.TLabel").pack(side="left")

    ps3_box = box(p1, "PlayStation 3")
    row(ps3_box, 1, "Address", ttk.Entry(ps3_box, textvariable=field_var("ps3_ip"), width=18),
        "shown on the oracle's TV screen")
    row(ps3_box, 2, "Port", ttk.Entry(ps3_box, textvariable=field_var("port"), width=8))
    row(ps3_box, 3, "webMAN user", ttk.Entry(ps3_box, textvariable=field_var("ftp_user"), width=18),
        "for installing; anonymous is webMAN's default")
    row(ps3_box, 4, "webMAN password", ttk.Entry(ps3_box, textvariable=field_var("ftp_pass"), width=18, show="•"),
        "blank if you never set one")
    x360_box = box(p1, "Xbox 360")
    row(x360_box, 1, "Address", ttk.Entry(x360_box, textvariable=field_var("x360_ip"), width=18),
        "shown on the oracle's TV screen")
    row(x360_box, 2, "Port", ttk.Entry(x360_box, textvariable=field_var("x360_port"), width=8))
    usb = ttk.Frame(x360_box)
    ttk.Entry(usb, textvariable=field_var("x360_usb"), width=34).pack(side="left")
    ttk.Button(usb, text="Browse", command=lambda: fields["x360_usb"].set(filedialog.askdirectory(
        parent=frame, initialdir=str(Path.home()), title="The USB stick (FAT32)") or fields["x360_usb"].get())).pack(side="left", padx=(6, 0))
    row(x360_box, 3, "USB stick", usb, "the stick the 360 starts the program from", note_below=True)
    row(x360_box, 5, "360 E", ttk.Checkbutton(x360_box, text="This 360 is a 360 E (for the Bad Update stick)",
                                              variable=field_var("x360_is_e"), onvalue="1", offvalue=""))

    def new_keys():
        b = save_settings()
        if not b:
            return
        if not messagebox.askyesno(
                "Make new keys", "Make new keys for both consoles?\n\nThe consoles only accept the key built into "
                "their program, so you must build and install again (pages 2 and 3) afterwards.", parent=frame):
            return
        from secrets import choice
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
        b.save_cfg({k: "".join(choice(alphabet) for _ in range(24)) for k in ("api_key", "x360_key")})
        state["secrets"] = consoles.secrets_in(b.cfg)
        show("[OK] New keys made and saved (hidden). Build and install again.")

    keys = ttk.Frame(p1)
    keys.pack(fill="x", pady=(4, 0))
    ttk.Label(keys, text="Keys: made for you, built into the console programs, never shown.",
              style="Muted.TLabel").pack(side="left")
    ttk.Button(keys, text="Make new keys", command=new_keys).pack(side="left", padx=(8, 0))
    ttk.Button(keys, text="Save settings", command=lambda: save_settings() and show("[OK] Settings saved.")
               ).pack(side="right")

    # -------------------------------------------------------------- 2 Build
    p2 = page("2  Build")
    easy = box(p2, "PS3 the easy way")
    ttk.Label(easy, wraplength=720, justify="left",
              text="Turn the PS3 on (to the XMB, with webMAN MOD running) and press the big button. It gets the "
                   "tools the first time, makes the package and installs it on the PS3. Takes a few minutes the "
                   "first time, under a minute after that.").grid(row=1, column=0, columnspan=3, sticky="w")
    big = ttk.Button(easy, text="Make the PS3 app and install it", style="Big.TButton", command=lambda: start(
        "Make and install on the PS3", ps3_steps(install=True), needs_runtime=True,
        confirm="This downloads the PS3 tools into the oracle's folder the first time (about 3 GB), makes the "
                f"package and installs it on the PS3 at {fields['ps3_ip'].get().strip() or '(no address yet)'}. "
                "Go?"))
    step_buttons.append(big)
    big.grid(row=2, column=0, sticky="w", pady=(6, 2))
    only = step_button(easy, "Only make the .pkg file", lambda: start(
        "Make the PS3 package", ps3_steps(install=False), needs_runtime=True))
    only.grid(row=2, column=1, sticky="w", padx=(10, 0))
    easy360 = box(p2, "Xbox 360 the easy way")
    ttk.Label(easy360, wraplength=720, justify="left",
              text="Plug the USB stick into this PC (pick it on page 1) and press the big button. It gets the tools "
                   "the first time (30 to 90 minutes, once), builds the program and puts it on the stick as "
                   "xenon.elf. Then start XeLL on the 360 with the stick in (page 3).").grid(
        row=1, column=0, columnspan=3, sticky="w")
    big360 = ttk.Button(easy360, text="Make the 360 program and put it on the stick", style="Big.TButton",
                        command=lambda: start(
                            "Make the 360 program", x360_steps(), needs_runtime=True,
                            confirm="This builds the Xbox 360 tools into the oracle's folder the first time (30 to "
                                    "90 minutes, about 12 GB while building), builds the program and copies it to "
                                    f"{fields['x360_usb'].get().strip() or '(no stick picked yet)'} as xenon.elf. "
                                    "Go?"))
    step_buttons.append(big360)
    big360.grid(row=2, column=0, sticky="w", pady=(6, 2))

    def badupdate_stick(b, data):
        # A stock 360 starts XeLL through Bad Update (console-oracle README, "Bad Update"). The oracle's builder
        # fills the stick from the user's own downloads in x360/badupdate/; an older oracle folder lacks the step.
        if not hasattr(b, "action_x360_badupdate_usb"):
            lines.put("[FAIL] This oracle folder is older than the Bad Update stick step. Update the console-oracle "
                      "folder (it comes with garlic-queue), or make the stick with BadBuilder (README: Bad Update).")
            return
        b.action_x360_badupdate_usb(data)
    ttk.Label(easy360, wraplength=720, justify="left", style="Muted.TLabel",
              text="A 360 without RGH/JTAG or Peer Pressure: first make the Bad Update stick. Put your downloads in "
                   "the oracle folder's x360/badupdate/ (its ABOUT.md lists them) and format the stick on the 360. "
                   "Bad Update has to be started again every time the 360 is turned on.").grid(
        row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
    step_button(easy360, "Or first: make the Bad Update stick (from x360/badupdate/)",
                lambda: start("Make the Bad Update stick", badupdate_stick)).grid(row=4, column=0, sticky="w",
                                                                                 pady=(4, 2))
    ttk.Label(p2, text="Doing it step by step instead:", style="Muted.TLabel").pack(anchor="w", pady=(0, 2))
    ttk.Label(p2, style="Muted.TLabel", wraplength=720, justify="left",
              text="Get the tools once, then build. Everything is downloaded into the oracle's folder; nothing is "
                   "installed on the rest of this PC. Needs about 3 GB free for the PS3 and 12 GB more while the "
                   "Xbox 360 tools build.").pack(anchor="w", pady=(0, 8))
    b2 = box(p2, "PlayStation 3")
    step_button(b2, "1. Get PS3 tools (a few minutes)",
                lambda: start("Get PS3 tools", lambda e, d: e.action_setup(d), needs_runtime=True)
                ).grid(row=1, column=0, sticky="w", pady=4)
    step_button(b2, "2. Build PS3 package",
                lambda: start("Build PS3 package", lambda e, d: e.action_build(d), needs_runtime=True)
                ).grid(row=1, column=1, sticky="w", padx=8)
    b3 = box(p2, "Xbox 360")
    step_button(b3, "1. Get 360 tools (30 to 90 minutes, once)",
                lambda: start("Get 360 tools", lambda e, d: e.action_x360_toolchain(d), needs_runtime=True)
                ).grid(row=1, column=0, sticky="w", pady=4)
    step_button(b3, "2. Build 360 program",
                lambda: start("Build 360 program", lambda e, d: e.action_x360_build(d), needs_runtime=True)
                ).grid(row=1, column=1, sticky="w", padx=8)
    step_button(p2, "Delete build files (tools are kept)",
                lambda: start("Delete build files", lambda e, d: e.action_clean(),
                              confirm="Delete the built console programs and temporary files? The tools are kept, "
                                      "so building again is quick.")).pack(anchor="w")

    # -------------------------------------------------------------- 3 Install
    p3 = page("3  Install")
    b4 = box(p3, "PlayStation 3")
    ttk.Label(b4, style="Muted.TLabel", justify="left",
              text="With the PS3 on the XMB and webMAN MOD running, this sends the package and starts its install.\n"
                   "Then start \"PS3 Math Oracle\" from the XMB; its screen shows its address.").grid(
        row=1, column=0, sticky="w")
    sends = ttk.Frame(b4)
    sends.grid(row=2, column=0, sticky="w", pady=4)
    step_button(sends, "Send to PS3", lambda: start(
        "Send to PS3", lambda e, d: e.action_deploy(d),
        confirm=f"Send the oracle package to the PS3 at {fields['ps3_ip'].get()} and start its install?")
                ).pack(side="left")
    step_button(sends, "No network? Copy the .pkg to a USB stick", copy_to_usb).pack(side="left", padx=(8, 0))
    b5 = box(p3, "Xbox 360")
    ttk.Label(b5, style="Muted.TLabel", justify="left",
              text="1. Plug in the USB stick (page 1 names it) and press Copy: the program becomes xenon.elf on it.\n"
                   "2. Start XeLL on the 360 with the stick and a network cable plugged in (RGH/JTAG: boot XeLL; "
                   "Peer Pressure: eject button; Bad Update: XeLL Launch).\n"
                   "3. XeLL starts the oracle; the TV shows its address and board.").grid(row=1, column=0, sticky="w")
    step_button(b5, "Copy to USB stick", copy_x360).grid(row=2, column=0, sticky="w", pady=4)
    ttk.Label(p3, text="What goes where (scroll for the Xbox 360)", style="Heading.TLabel").pack(anchor="w")
    from .gui import set_text, text_box
    where_box, where = text_box(p3, colors, height=10, read_only=True)
    where.configure(wrap="none", font=("TkFixedFont", 9))
    set_text(where, "PLAYSTATION 3\n" + PS3_LAYOUT + "\n\nXBOX 360\n" + X360_LAYOUT)
    where_box.pack(fill="both", expand=True, pady=(2, 10))

    # -------------------------------------------------------------- 4 Test
    p4 = page("4  Test")
    ttk.Label(p4, style="Muted.TLabel", wraplength=720, justify="left",
              text="Self-test checks answers the processor's specification defines; run it first. Compare runs the "
                   "same inputs on both consoles and lists every difference. Speed test shows cases per second."
              ).pack(anchor="w", pady=(0, 8))
    tests = ttk.Frame(p4)
    tests.pack(anchor="w")
    for col, (text, work) in enumerate((
            ("Self-test PS3", lambda e, d: e.action_selftest(d, "ps3")),
            ("Self-test 360", lambda e, d: e.action_selftest(d, "x360")),
            ("Compare PS3 vs 360", lambda e, d: e.action_compare(d)),
            ("Speed test PS3", lambda e, d: e.action_speedtest(d, "ps3")),
            ("Speed test 360", lambda e, d: e.action_speedtest(d, "x360")))):
        step_button(tests, text, lambda t=text, w=work: start(t, w, needs_runtime=True)).grid(
            row=col // 3, column=col % 3, sticky="w", padx=(0, 8), pady=4)
    pages = ttk.Frame(p4)
    pages.pack(anchor="w", pady=(8, 0))

    def open_logs():
        from .gui import open_file
        if logs.folder():
            open_file(logs.folder())
        else:
            show("[WARN] the logs folder can't be written.")

    def open_page(ip_name, port_name):
        ip, port = fields[ip_name].get().strip(), fields[port_name].get().strip()
        url = consoles.private_url(f"http://{ip}:{port}")
        if url:
            webbrowser.open(url + "/")
        else:
            show("[WARN] That console has no private-network address yet (page 1).")

    ttk.Button(pages, text="Open the logs folder", command=lambda: open_logs()).pack(side="right")
    ttk.Button(pages, text="Open the PS3's page", command=lambda: open_page("ps3_ip", "port")).pack(side="left")
    ttk.Button(pages, text="Open the 360's page", command=lambda: open_page("x360_ip", "x360_port")).pack(
        side="left", padx=(8, 0))
    ttk.Label(p4, style="Muted.TLabel", wraplength=720, justify="left",
              text="Agent apps and the terminal reach the consoles too: garlic-queue oracle ... and the oracle_* "
                   "tools (README section 9b).").pack(anchor="w", pady=(10, 0))

    # Unticked consoles: their boxes are greyed out.
    def follow_ticks(*_):
        for b, on in ((ps3_box, use_ps3.get()), (easy, use_ps3.get()), (b2, use_ps3.get()), (b4, use_ps3.get()),
                      (x360_box, use_360.get()), (easy360, use_360.get()), (b3, use_360.get()), (b5, use_360.get())):
            for w in b.winfo_children():
                if isinstance(w, (ttk.Entry, ttk.Button)):
                    w.state(["!disabled"] if on else ["disabled"])
                for inner in w.winfo_children():
                    if isinstance(inner, (ttk.Entry, ttk.Button)):
                        inner.state(["!disabled"] if on else ["disabled"])
        watch = {"ps3": use_ps3.get(), "x360": use_360.get()}
        if watch != state["watch"]:
            state["watch"] = watch
            wake.set()
    use_ps3.trace_add("write", follow_ticks)
    use_360.trace_add("write", follow_ticks)

    # -------------------------------------------------------------- live state
    def take_snapshot():
        """What the status thread works from, read here on the window's thread (Tk isn't safe to read from
        another thread)."""
        try:
            settings_now = current_settings()
        except Exception:  # noqa: BLE001 - a half-typed form: keep the last good one
            return
        previous = state["snapshot"]
        state["snapshot"] = (settings_now, dict(state["watch"]))
        if previous is None or (previous[0].oracle_dir, previous[1]) != (settings_now.oracle_dir, state["watch"]):
            wake.set()

    def check_console(settings_now, which, watch):
        """One console's status, or None when it isn't asked this time (it refused this key already)."""
        if not watch.get(which):
            return {"state": "unused"}
        b = state["backend"]
        # The builder knows USB links and its own saved settings; without it (Windows, macOS, or not set up
        # yet) the addresses and keys garlic-queue knows are checked directly. Before anything is saved the
        # builder holds example addresses, which may be someone else's device on this network: those are
        # never asked.
        if b is not None and consoles.builder_saved(settings_now):
            ident, ask = b.console_ident(which), (lambda: b.console_status(which))
        else:
            ident = consoles.console_ident(settings_now, which)
            ask = (lambda: consoles.console_status(settings_now, which))
        if ident is not None and state["paused"].get(which) == ident:
            return None
        try:
            st = ask()
        except Exception:  # noqa: BLE001
            st = {"state": "offline"}
        if st.get("state") == "offline" and b is not None and consoles.builder_saved(settings_now):
            # The builder says "offline" for any missed answer; a busy console (a math feed) or a closed oracle
            # app is told apart here (consoles.why_silent). Not for a USB link: its bridge is on this PC.
            try:
                if not str(b.cfg.get(f"{which}_link", "")).strip() and ident:
                    st = dict(st, state=consoles.why_silent(ident[0], ident[1]))
            except Exception:  # noqa: BLE001 - keep "offline"
                pass
        if st.get("state") in ("wrong-key", "locked"):
            state["paused"][which] = ident          # don't knock again with a refused key (it locks this PC out)
        else:
            state["paused"].pop(which, None)
        return st

    def status_loop():
        """Asks each ticked console how it is every 8 s, or at once after a change."""
        while True:
            snapshot = state["snapshot"]
            if snapshot is not None:
                settings_now, watch = snapshot
                for which in ("ps3", "x360"):
                    try:
                        st = check_console(settings_now, which, watch)
                    except Exception:  # noqa: BLE001 - one bad check must never stop the lights for good
                        st = {"state": "offline"}
                    if st is not None:
                        statuses.put((which, st))
            wake.wait(8)
            wake.clear()

    console_lines = {}

    def poll():
        try:
            if not frame.winfo_exists():
                return
        except Exception:  # noqa: BLE001 - the window closed
            return
        take_snapshot()
        b = state["backend"]
        while not lines.empty():
            show(lines.get_nowait())
        busy = state["busy"]
        if b is not None:
            s = b.get_state(state["log_index"])
            for line in s["logs"]:
                show(line)
            state["log_index"] = s["next_index"]
            busy = busy or s["busy"]
            tools_var.set(f"PS3: tools {s['toolchain'].split(' (')[0].lower()}, package {s['pkg'].lower()}.   "
                          f"Xbox 360: tools {s['x360_toolchain'].lower()}, program {s['x360_elf'].lower()}."
                          + ("   Working... (see Details)" if busy else ""))
        while not statuses.empty():
            which, st = statuses.get_nowait()
            text = STATUS_TEXT.get(st.get("state"), consoles.light(st.get("state"))[1])
            model = str(st.get("model") or "")
            console_lines[which] = st.get("state")
            used = console_use.summary(base_settings().data_path, which).split(": ", 1)[1]
            lights[which].show(st.get("state"), text + (f" ({model})" if st.get("state") == "online" and model
                                                        else "") + f"   [{used}]")
            if on_status:
                try:
                    on_status(which, st)
                except Exception:  # noqa: BLE001 - the window's light failing mustn't stop this tab
                    pass
        if b is None:
            problem = consoles.builder_problem(current_settings())
            say_status(problem and f"Not ready: {problem}" or "")
        elif not console_lines and not consoles.builder_saved(current_settings()):
            say_status("Next: fill in page 1 (or press Find my consoles), then Save.")
        else:
            say_status("")
        for button in step_buttons:
            button.state(["disabled"] if busy else ["!disabled"])
        if not busy:
            follow_ticks()
        frame.after(300, poll)

    if not consoles.builder_problem(current_settings()):
        backend()
    follow_ticks()
    take_snapshot()
    threading.Thread(target=status_loop, daemon=True).start()
    poll()
    return outer
