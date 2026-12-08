"""The garlic-queue window. Tabs:

- Connect: for first-time users: one button finds the model program on this computer (or connects to a typed
  address), asks it a test question and saves the settings. The detailed form is under "Show advanced settings".
- Ask: type a question, get the answer in the window (or put it in the queue to be answered later).
- Jobs: what the server is doing and this app's queue: run or stop the queue, read each job's result, cancel or
  try a job again. Refreshes by itself.
- Your own tabs: every Python file in the panels folder (see `panels_path`) becomes one more tab, for watching
  other work that uses the same model. A panel file defines `TITLE` and `build(parent, colors)`. Panel files are
  your own code and run with your rights: only put files there that you wrote or trust.

Uses Tkinter, which comes with Python on Windows and macOS (on some Linux systems it is a separate package, such as
python3-tk). Everything the window does can also be done with `garlic-queue init`, a text editor and
`garlic-queue doctor`.

The API key is never typed into this window or saved by it: the window only says whether the environment variable
that holds it is set.
"""
import importlib.util
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

from . import config, logs
from . import queue as job_queue
from .client import Client, LLMError, ReplyCutOff

# name: (address, what to tell the user about it)
PRESETS = {
    "LM Studio (on this computer)": (
        "http://localhost:1234/v1",
        "Start the server in LM Studio's Developer tab first. Set the context to the length you loaded the model "
        "with."),
    "Ollama (on this computer)": (
        "http://localhost:11434/v1",
        "Ollama needs the model name. Its default context is small (often 4096); set the number it really uses."),
    "llama.cpp server (on this computer)": (
        "http://localhost:8080",
        "llama.cpp reports its context, so you can leave the context at 0."),
    "Google Gemini (cloud)": (
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "Cloud: what you send goes to Google. Needs an API key in an environment variable (see "
        "docs/LOCAL-LLMS.md, section 5)."),
    "Garlic LLM on a PS4": (
        "http://",
        "On the PS4, press L3 on the chat screen to turn the API on; the top of the screen then shows its address. "
        "Type it here as http://<that address>:8080 and leave the context at 0 (it is read from the PS4). Long "
        "questions are read slowly on a PS4: set timeout_seconds = 1800 in the settings file."),
    "Another server": (
        "http://",
        "Type the server's address and port, for example http://<its network address>:8080, as its README says."),
}
CHOOSE = "Choose one..."

# Window colors. Dark is the default; `garlic-queue setup --light` uses the light set.
THEMES = {
    "dark": {"bg": "#1e1f22", "panel": "#2b2d31", "fg": "#e6e6e6", "muted": "#a0a4ab", "accent": "#4c8dff",
             "select": "#3a5f9e", "border": "#45474d", "disabled": "#6b6e75"},
    "light": {"bg": "#f4f4f5", "panel": "#ffffff", "fg": "#1e1f22", "muted": "#5b5f66", "accent": "#2563eb",
              "select": "#bfd4ff", "border": "#c9cbd0", "disabled": "#9a9da3"},
}


def apply_theme(root, ttk, colors):
    """Colors every widget the window uses. 'clam' is a built-in ttk theme that accepts custom colors on every
    platform (the native Windows and macOS themes ignore most of them)."""
    style = ttk.Style(root)
    style.theme_use("clam")
    c = colors
    root.configure(background=c["bg"])
    style.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["panel"], bordercolor=c["border"],
                    lightcolor=c["border"], darkcolor=c["border"], troughcolor=c["panel"], focuscolor=c["accent"],
                    selectbackground=c["select"], selectforeground=c["fg"], insertcolor=c["fg"])
    style.configure("TFrame", background=c["bg"])
    style.configure("TLabel", background=c["bg"], foreground=c["fg"])
    style.configure("Muted.TLabel", background=c["bg"], foreground=c["muted"])
    style.configure("Heading.TLabel", background=c["bg"], foreground=c["fg"], font=("TkDefaultFont", 10, "bold"))
    style.configure("TButton", background=c["panel"], foreground=c["fg"], padding=(10, 4))
    style.map("TButton", background=[("disabled", c["bg"]), ("active", c["select"]), ("pressed", c["accent"])],
              foreground=[("disabled", c["disabled"])])
    for widget in ("TEntry", "TCombobox"):
        style.configure(widget, fieldbackground=c["panel"], foreground=c["fg"], insertcolor=c["fg"],
                        arrowcolor=c["fg"], background=c["panel"])
        style.map(widget, fieldbackground=[("readonly", c["panel"]), ("disabled", c["bg"])],
                  foreground=[("readonly", c["fg"]), ("disabled", c["disabled"])],
                  selectbackground=[("readonly", c["panel"])], selectforeground=[("readonly", c["fg"])])
    # The drop-down list of a combobox is a plain Tk listbox: it takes its colors from the option database.
    root.option_add("*TCombobox*Listbox.background", c["panel"])
    root.option_add("*TCombobox*Listbox.foreground", c["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["select"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["fg"])
    style.configure("Treeview", background=c["panel"], fieldbackground=c["panel"], foreground=c["fg"],
                    rowheight=22, bordercolor=c["border"])
    style.configure("Treeview.Heading", background=c["bg"], foreground=c["fg"], relief="flat")
    style.map("Treeview", background=[("selected", c["select"])])
    style.map("Treeview.Heading", background=[("active", c["panel"])])
    style.configure("Sash", background=c["border"], sashthickness=6, gripcount=0)
    style.configure("TPanedwindow", background=c["bg"])
    for bar in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(bar, background=c["panel"], troughcolor=c["bg"], arrowcolor=c["fg"], bordercolor=c["border"])
        style.map(bar, background=[("active", c["select"])])
    # The one button that matters on each tab: bigger, in the accent color.
    style.configure("Big.TButton", font=("TkDefaultFont", 12, "bold"), padding=(18, 9), background=c["accent"],
                    foreground="#ffffff")
    style.map("Big.TButton", background=[("disabled", c["panel"]), ("active", c["select"])],
              foreground=[("disabled", c["disabled"])])
    style.configure("Big.TLabel", background=c["bg"], foreground=c["fg"], font=("TkDefaultFont", 12))
    style.configure("Title.TLabel", background=c["bg"], foreground=c["fg"], font=("TkDefaultFont", 15, "bold"))
    style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"])
    style.map("TCheckbutton", background=[("active", c["bg"])])
    style.configure("TNotebook", background=c["bg"], bordercolor=c["border"])
    style.configure("TNotebook.Tab", background=c["panel"], foreground=c["muted"], padding=(12, 4))
    style.map("TNotebook.Tab", background=[("selected", c["bg"])], foreground=[("selected", c["fg"])])


# Settings the window writes. Anything else in the file is kept as it is.
FORM_FIELDS = ("base_url", "model", "context_tokens", "api_key_env")


def form_to_settings(form, base=None):
    """The form's text fields as validated Settings. Raises ValueError with a message for the user."""
    text = {k: str(form.get(k, "")).strip() for k in FORM_FIELDS}
    try:
        context = int(text["context_tokens"] or "0")
    except ValueError:
        raise ValueError("the context must be a whole number of tokens, such as 8192 (or 0 to ask the server)") \
            from None
    s = replace(base or config.Settings(), base_url=text["base_url"], model=text["model"],
                context_tokens=context, api_key_env=text["api_key_env"] or "GARLIC_QUEUE_API_KEY")
    return config.validate(s)


def key_status(settings, environ=None):
    """Whether the key's environment variable is set. Never returns or shows the value."""
    environ = os.environ if environ is None else environ
    if environ.get(settings.api_key_env):
        return f"{settings.api_key_env} is set (its value is never shown)"
    return f"{settings.api_key_env} is not set; that's fine unless your server needs a key"


def env_overrides(environ=None):
    """Environment variables that would override what the window saves, so the user isn't surprised."""
    environ = os.environ if environ is None else environ
    return [name for name in config.ENV_OVERRIDES if environ.get(name)]


def model_ids(settings, opener=None, timeout=15):
    """The model names the server lists, or raises LLMError / a network error."""
    data = Client(settings, opener=opener)._get_json(settings.models_url, timeout=timeout)
    listed = data.get("data") if isinstance(data, dict) else None
    ids = [m.get("id") for m in (listed if isinstance(listed, list) else [])
           if isinstance(m, dict) and isinstance(m.get("id"), str)]
    return sorted(set(ids))


def next_steps(platform=None):
    """What to do next: the Ask tab, and the same from a terminal for later."""
    windows = (platform or sys.platform).startswith("win")
    launcher = r".\garlic.bat" if windows else "./garlic.sh"
    return ("Next: open the Ask tab, type a question and press Ask.\n"
            f"From a terminal it is:  {launcher} ask \"In two sentences, what is a hash table?\"  "
            f"(or garlic-queue ask ... if you installed it). If anything goes wrong, {launcher} doctor checks every "
            "part and says what to fix.")


def test_connection(settings, opener=None):
    """One tiny question. Returns a line for the user; never raises."""
    client = Client(settings, opener=opener)
    thinks = ""
    try:
        try:
            answer, seconds = client.chat("Reply with the single word: ready", max_tokens=200)
        except ReplyCutOff:      # a model that thinks before answering: try once with the normal reply size
            answer, seconds = client.chat("Reply with the single word: ready")
            thinks = (" This model thinks before it answers; whether to leave that on is in docs/LOCAL-LLMS.md, "
                      "section 10.")
    except LLMError as e:
        return f"Not working yet: {e}"
    return f"It works. The model answered in {seconds:.1f} s: {answer.strip()[:60]!r}.{thinks}"


# Programs that run a model on this computer, and where each one listens by default.
LOCAL_SERVERS = (("LM Studio", "http://localhost:1234/v1"), ("Ollama", "http://localhost:11434/v1"),
                 ("llama.cpp", "http://localhost:8080"))


def normalize_address(text):
    """What a person types ("192.168.1.20:8080", "localhost:1234/v1 ") as an address the client can use."""
    text = "".join(str(text).split())
    if text and "://" not in text:
        text = "http://" + text
    return text.rstrip("/")


def find_local_server(base, opener=None):
    """(program name, address, models) of the first model program answering on this computer, or None."""
    for name, address in LOCAL_SERVERS:
        try:
            return name, address, model_ids(replace(base, base_url=address), opener=opener, timeout=3)
        except Exception:  # noqa: BLE001 - not running there: try the next one
            continue
    return None


def connect(base, address="", opener=None):
    """The Connect button: find the server (on this computer when no address is given), pick a model, ask one
    tiny question. Returns (settings to save or None, a message in plain words). Never raises."""
    address = normalize_address(address)
    if not address:
        found = find_local_server(base, opener)
        if not found:
            return None, ("I couldn't find a model program on this computer.\n"
                          "- LM Studio: open it, go to the Developer tab and switch the server on.\n"
                          "- Ollama: start it.\n"
                          "Then press the button again. Is your model on a PS4 or another computer? Type its "
                          "address in the box and press Connect.")
        name, address, models = found
    else:
        name, models = "the server", None
        try:
            models = model_ids(replace(base, base_url=address), opener=opener, timeout=10)
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            if code in (401, 403):
                return None, ("The server wants a key (a password for programs). Open Advanced settings and see "
                              "\"Key variable name\", or ask whoever runs the server.")
            if code is None:
                return None, (f"Nothing answered at {address}.\nCheck that the model program is running and the "
                              "address is right (on a PS4: press L3 in the chat screen; the address is shown at the "
                              "top, and the port is usually 8080).")
            models = None                 # some servers have no model list; the test question decides
    model = base.model if base.model and (not models or base.model in models) else (models[0] if models else "")
    try:
        settings = config.validate(replace(base, base_url=address, model=model))
    except ValueError as e:
        return None, f"That address doesn't look right: {e}"
    answer = test_connection(settings, opener=opener)
    if not answer.startswith("It works"):
        return None, f"I found {name}, but it didn't answer a test question.\n{answer}"
    return settings, f"Connected to {name}{f' (model {model})' if model else ''}. You can ask questions now!"


def address_of(settings):
    """The server's address as a person would write it: 192.168.1.20:8080, localhost:1234."""
    return settings.server_root.split("://", 1)[-1].rstrip("/")


def connection_check(settings, saved=True, opener=None):
    """(state, line) for the connection bar: state is "ok", "warn" or "bad". Only lists the models (cheap, no
    question is sent), so it can run every few seconds without bothering a slow server."""
    if not saved:
        return "bad", "Not connected yet. Go to the Connect tab and pick where your model runs."
    where = address_of(settings)
    try:
        ids = model_ids(settings, opener=opener, timeout=5)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None)
        if code in (401, 403):
            return "bad", f"Not connected: the model at {where} wants a key (see the Connect tab, advanced settings)."
        if code is not None:
            return "warn", f"{where} answers, but not like a model server (HTTP {code}). Press Connect to test it."
        return "bad", (f"Not connected: nothing answers at {where}. Is the model program (or the PS4's Garlic LLM "
                       "app) running?")
    if settings.model and ids and settings.model not in ids:
        return "warn", f"Connected to {where}, but the model {settings.model} isn't there. Press Connect again."
    model = settings.model or (ids[0] if ids else "its default model")
    return "ok", f"Connected to {model} at {where}"


def save_form(path, settings):
    """Writes the form's settings into the settings file (made from the example if missing). The changes go into a
    copy first, which is read back through the normal loader; only a copy that loads cleanly replaces the file, so a
    failed save never leaves a half-changed file behind. Returns the path."""
    path = Path(path)
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
    else:
        example = Path(__file__).resolve().parent / "config.example.toml"
        text = example.read_text(encoding="utf-8") if example.is_file() else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(path.name + ".saving")
    try:
        draft.write_text(text, encoding="utf-8")
        for name in FORM_FIELDS:
            config.set_value_in_file(draft, name, getattr(settings, name))
        config.load(str(draft), environ={})     # raises ValueError if the file would still have a problem
        os.replace(draft, path)
    finally:
        if draft.exists():
            draft.unlink()
    return path


def models_problem(error):
    """A plain sentence for a failed model listing (never the address or the key)."""
    code = getattr(error, "code", None)
    if code in (401, 403):
        return ("the server refused: it needs a key, or the key is wrong. Put the key in the environment variable "
                "named above, then start this window again from that terminal")
    if code == 404:
        return "the server has no model list at that address. Check the address, or type the model name yourself"
    if code is not None:
        return f"the server answered HTTP {code}. You can type the model name yourself"
    return "no answer. Is the server running, and is the address right? You can also type the model name yourself"


# --------------------------------------------------------------------------- the Jobs tab and your own tabs
SETUP_TAB = "Connect"
JOBS_TAB = "Jobs"
ASK_TAB = "Ask"
REFRESH_MS = 10_000


def panels_path():
    """Where your own tabs live: <portable folder>/panels, else a panels folder next to the settings file."""
    home = config.app_home()
    return home / "panels" if home else config.user_config_path().parent / "panels"


def load_panels(folder=None):
    """[(title, build or None, problem or None)] for each *.py file in the panels folder, in name order.
    A file that fails to load still gets a tab, which says what went wrong, so a broken panel is never silent."""
    folder = Path(folder) if folder else panels_path()
    out = []
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"garlic_queue_panel_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            build = getattr(module, "build")
            out.append((str(getattr(module, "TITLE", path.stem)), build, None))
        except Exception as e:  # noqa: BLE001 - one bad panel must not stop the window
            out.append((path.stem, None, f"{path.name} didn't load: {type(e).__name__}: {e}"))
    return out


def server_status(settings, opener=None):
    """One line on what the server is doing. Garlic LLM and llama.cpp answer /health; LM Studio and Ollama don't
    have it, which is normal."""
    try:
        data = Client(settings, opener=opener)._get_json(settings.server_root.rstrip("/") + "/health", timeout=4)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None)
        if code in (404, 405):
            return "Model: connected"
        return "Model: can't be reached (is it running? Check the Connect tab)"
    if not isinstance(data, dict):
        return "Model: connected"
    line = "Model: connected"
    if "busy" in data:
        line += ", busy answering" if data.get("busy") else ", ready"
    if data.get("waiting"):
        line += f", {data['waiting']} waiting"
    if data.get("status") not in (None, "ok", "ready"):
        line += f" ({data['status']})"
    return line


def runner_status(store):
    age = job_queue.lock_age(store)
    if age is None:
        return "Nobody is answering the list right now (press Start answering)"
    if age > 600:
        return f"The list was being answered, but nothing has happened for {int(age // 60)} minutes (it may have stopped)"
    return "The list is being answered (by another window, a terminal or an agent)"


def jobs_snapshot(settings, opener=None):
    """Everything the Jobs tab shows, gathered away from the window's thread."""
    store = job_queue.JobStore(settings.data_path)
    jobs = store.all()
    counts = {}
    for j in jobs:
        counts[j["status"]] = counts.get(j["status"], 0) + 1
    shown = [j for j in jobs if j["status"] not in ("done", "cancelled")] + \
        [j for j in jobs if j["status"] in ("done", "cancelled")][-20:]
    return {"server": server_status(settings, opener), "runner": runner_status(store),
            "counts": ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "no jobs yet",
            "jobs": [(j["id"], j["kind"], j["status"], len(j.get("calls", [])), j.get("name") or "")
                     for j in sorted(shown, key=lambda j: j["id"], reverse=True)],
            "reports": str(store.reports), "time": time.strftime("%H:%M:%S")}


def open_file(path):
    """Opens a file or folder with the system's own program for it."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - the user's own file
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def scrolled(parent, make, horizontal=False):
    """A widget with scroll bars that grows and shrinks with the window. `make(container)` creates the widget
    (a Text or a Treeview). Returns (container, widget); pack or grid the container."""
    from tkinter import ttk
    box = ttk.Frame(parent)
    widget = make(box)
    widget.grid(row=0, column=0, sticky="nsew")
    down = ttk.Scrollbar(box, orient="vertical", command=widget.yview)
    down.grid(row=0, column=1, sticky="ns")
    widget.configure(yscrollcommand=down.set)
    if horizontal:
        across = ttk.Scrollbar(box, orient="horizontal", command=widget.xview)
        across.grid(row=1, column=0, sticky="ew")
        widget.configure(xscrollcommand=across.set)
    box.rowconfigure(0, weight=1)
    box.columnconfigure(0, weight=1)
    return box, widget


def text_box(parent, colors, height=8, read_only=False):
    """A themed, scrolling text box. Returns (container, text)."""
    import tkinter as tk
    box, text = scrolled(parent, lambda p: tk.Text(
        p, height=height, width=80, wrap="word", relief="flat", background=colors["panel"], foreground=colors["fg"],
        insertbackground=colors["fg"], highlightthickness=1, highlightbackground=colors["border"],
        highlightcolor=colors["accent"], padx=8, pady=6, undo=not read_only))
    if read_only:
        text.configure(state="disabled")
    return box, text


def set_text(widget, value):
    """Replaces a (possibly read-only) text box's contents."""
    old = str(widget.cget("state"))
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", value)
    widget.configure(state=old)


def job_result_text(store, job_id):
    """What the Jobs tab shows for one job: its report when finished, else where it stands."""
    try:
        job = store.load(job_id)
    except (KeyError, OSError, ValueError) as e:
        return f"Can't read job {job_id}: {e}"
    state = job.get("state") or {}
    if job["kind"] == "qa" and job["status"] == "done" and isinstance(state.get("answer"), str):
        return logs.mask(f"Question:\n{state.get('prompt', '')}\n\nAnswer:\n{state['answer']}")
    report = store.reports / f"{job_id}.md"
    if job["status"] in job_queue.FINISHED and report.is_file():
        return logs.mask(report.read_text(encoding="utf-8"))
    state = job.get("state") or {}
    lines = [f"Job {job_id} ({job['kind']}): {job['status']}."]
    if job["status"] in ("queued", "working"):
        lines.append("Not answered yet. Press Start answering if nothing is working on it.")
    if job["status"] == "answering":
        lines.append("The model is answering it right now; the answer appears here when it's done.")
    if job.get("error"):
        lines.append(f"Last problem: {logs.mask(job['error'])}")
    if state.get("prompt"):
        lines.append("\nQuestion:\n" + state["prompt"])
    elif state.get("goal"):
        lines.append("\nGoal:\n" + state["goal"])
    return "\n".join(lines)


def think_setting(think_harder):
    """The Ask tab's one thinking choice: None lets the settings file decide; ticked asks for careful reasoning."""
    return "high" if think_harder else None


def build_ask_tab(parent, settings_now, colors, on_queued=None):
    """The Ask tab: a question in, the answer back in the same window. `on_queued()` is called after a question
    is put in the queue (the window then shows the Jobs tab)."""
    import tkinter as tk
    from tkinter import ttk
    frame = ttk.Frame(parent, padding=14)
    frame.columnconfigure(0, weight=1)
    ttk.Label(frame, text="Ask your model anything", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Label(frame, text="1. Type your question in the box.   2. Press Ask.   3. The answer appears below.",
              wraplength=640, justify="left").grid(row=1, column=0, sticky="w", pady=(4, 6))
    question_box, question = text_box(frame, colors, height=7)
    question_box.grid(row=2, column=0, sticky="nsew")
    controls = ttk.Frame(frame)
    controls.grid(row=3, column=0, sticky="ew", pady=8)
    ask_button = ttk.Button(controls, text="Ask", style="Big.TButton")
    ask_button.pack(side="left")
    think = tk.BooleanVar(master=frame, value=False)
    ttk.Checkbutton(controls, text="Think harder (slower, for tricky questions)", variable=think).pack(
        side="left", padx=(14, 0))
    queue_button = ttk.Button(controls, text="Answer it later (queue)")
    queue_button.pack(side="right")
    status = tk.StringVar(master=frame, value="")
    ttk.Label(frame, textvariable=status, style="Muted.TLabel").grid(row=4, column=0, sticky="w")
    answer_box, answer = text_box(frame, colors, height=12, read_only=True)
    answer_box.grid(row=5, column=0, sticky="nsew", pady=(4, 0))
    bottom = ttk.Frame(frame)
    bottom.grid(row=6, column=0, sticky="ew", pady=(8, 0))
    frame.rowconfigure(2, weight=1)
    frame.rowconfigure(5, weight=3)
    results = queue.Queue()
    state = {"started": None}

    def copy_answer():
        text = answer.get("1.0", "end").strip()
        if text:
            frame.clipboard_clear()
            frame.clipboard_append(text)
            status.set("Answer copied.")
    ttk.Button(bottom, text="Copy the answer", command=copy_answer).pack(side="right")
    ttk.Button(bottom, text="Clear", command=lambda: (question.delete("1.0", "end"), set_text(answer, ""),
                                                      status.set(""))).pack(side="right", padx=(0, 6))

    def text_of_question():
        text = question.get("1.0", "end").strip()
        if not text:
            status.set("Type a question first.")
        return text

    def tick():
        if state["started"] is not None:
            waited = int(time.monotonic() - state["started"])
            slow = "  (slow models, like a PS4, can take a few minutes: that's normal)" if waited >= 20 else ""
            status.set(f"Thinking... {waited} seconds{slow}")
            frame.after(1000, tick)

    def ask(_event=None):
        text = text_of_question()
        if not text or state["started"] is not None:
            return "break"
        s = settings_now()
        effort = think_setting(think.get())
        ask_button.state(["disabled"])
        state["started"] = time.monotonic()
        set_text(answer, "")
        tick()
        logs.get("window").info("Ask tab: question sent")

        def work():
            try:
                results.put(Client(s).chat([{"role": "user", "content": text}], reasoning_effort=effort))
            except Exception as e:  # noqa: BLE001 - the tab must always get an answer back
                results.put(e)
        threading.Thread(target=work, daemon=True).start()
        poll()
        return "break"

    def poll():
        try:
            result = results.get_nowait()
        except queue.Empty:
            frame.after(200, poll)
            return
        state["started"] = None
        ask_button.state(["!disabled"])
        if isinstance(result, Exception):
            reason = str(result) if isinstance(result, LLMError) else f"{type(result).__name__}: {result}"
            status.set("No answer this time. What went wrong is below.")
            set_text(answer, f"No answer: {logs.mask(reason)}\n\nWhat to try: go to the Connect tab and press Connect "
                             "again. Or press Answer it later (queue): it keeps trying by itself.")
        else:
            text, seconds = result
            set_text(answer, text)
            status.set(f"Answered in {seconds:.0f} seconds. AI can be wrong: double-check anything important.")

    def put_in_queue():
        text = text_of_question()
        if not text:
            return
        spec = {"prompt": text, "name": text.splitlines()[0][:60]}
        effort = think_setting(think.get())
        if effort:
            spec["reasoning_effort"] = effort
        try:
            job = job_queue.JobStore(settings_now().data_path).add("qa", spec)
        except (ValueError, OSError) as e:
            status.set(f"Not added: {e}")
            return
        status.set("Saved for later. Its answer appears in the Jobs tab when it's done.")
        if on_queued:
            on_queued(job["id"])

    ask_button.configure(command=ask)
    queue_button.configure(command=put_in_queue)
    question.bind("<Control-Return>", ask)
    return frame


class WindowRunner:
    """Works through the queue on a background thread of the window, so nobody needs a terminal for it.
    Stopping uses the queue's own STOP file: the call in flight finishes (and is saved) first."""

    def __init__(self, settings_now, log):
        self.settings_now, self.log = settings_now, log
        self.thread, self.runner = None, None

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running():
            return "Already answering."
        s = self.settings_now()
        store = job_queue.JobStore(s.data_path)
        age = job_queue.lock_age(store)
        if age is not None and age < job_queue.stale_after(s):
            return "The list is already being answered somewhere else (a terminal or an agent): nothing to do."
        self.runner = job_queue.Runner(s, Client(s), store=store, log=self.log)

        def work():
            try:
                self.runner.run(once=False, idle_seconds=10)
            except Exception as e:  # noqa: BLE001 - reported in the tab, never a crash
                self.log(f"The queue stopped: {type(e).__name__}: {logs.mask(e)}")
        self.thread = threading.Thread(target=work, daemon=True, name="garlic-queue-window-runner")
        self.thread.start()
        return "Answering the list, one at a time. Keep this window open while it works."

    def stop(self):
        if not self.running():
            return "It wasn't answering."
        self.runner.store.stop_file.parent.mkdir(parents=True, exist_ok=True)
        self.runner.store.stop_file.write_text("stop")
        return "Pausing after the current answer is saved..."

    def close(self):
        """The window is closing: ask the runner to stop and free the queue for others."""
        if self.running():
            self.stop()
            self.thread.join(2)
            if self.runner.lock:
                self.runner.lock.release()


# Job states and kinds in everyday words, for the Jobs tab.
STATUS_WORDS = {"queued": "Waiting", "working": "Working on it", "answering": "Being answered", "done": "Done",
                "unsure": "Done (not sure)", "too large": "Too long to send", "failed": "Failed",
                "cancelled": "Cancelled", "cancelling": "Cancelling"}
KIND_WORDS = {"qa": "Question", "review": "Rewrite", "triage": "Log check"}


def build_jobs_tab(parent, settings_now, colors, runner_holder=None):
    """The Jobs tab. `settings_now()` gives the settings to use, so a change saved in Setup shows up here.
    `runner_holder` (a list) receives the tab's WindowRunner so the window can stop it on close."""
    import tkinter as tk
    from tkinter import ttk
    frame = ttk.Frame(parent, padding=14)
    server_var, runner_var, counts_var, stamp_var = (tk.StringVar(master=frame) for _ in range(4))
    ttk.Label(frame, text="Questions and jobs for later", style="Title.TLabel").pack(anchor="w")
    ttk.Label(frame, text="Press Start answering and they are answered one by one. Click one to read its answer.",
              wraplength=640, justify="left").pack(anchor="w", pady=(4, 4))
    ttk.Label(frame, textvariable=server_var).pack(anchor="w", pady=(4, 0))
    ttk.Label(frame, textvariable=runner_var).pack(anchor="w")
    ttk.Label(frame, textvariable=counts_var, style="Muted.TLabel").pack(anchor="w", pady=(2, 6))
    top = ttk.Frame(frame)
    top.pack(fill="x", pady=(0, 6))
    run_button = ttk.Button(top, text="Start answering", style="Big.TButton")
    run_button.pack(side="left")
    cancel_button = ttk.Button(top, text="Cancel the selected one")
    cancel_button.pack(side="left", padx=(12, 0))
    retry_button = ttk.Button(top, text="Try the selected one again")
    retry_button.pack(side="left", padx=(6, 0))
    bottom = ttk.Frame(frame)
    bottom.pack(side="bottom", fill="x", pady=(8, 0))
    panes = ttk.PanedWindow(frame, orient="vertical")
    panes.pack(fill="both", expand=True)
    cols = ("status", "kind", "added")
    box, tree = scrolled(panes, lambda p: ttk.Treeview(p, columns=cols, height=8, selectmode="browse"))
    tree.heading("#0", text="What")
    tree.column("#0", width=380)
    for c, n, w in zip(cols, ("Status", "Type", "Added"), (130, 90, 140)):
        tree.heading(c, text=n)
        tree.column(c, width=w, anchor="w")
    panes.add(box, weight=2)
    detail = ttk.Frame(panes)
    ttk.Label(detail, text="Answer (click one above)", style="Muted.TLabel").pack(anchor="w", pady=(6, 2))
    result_box, result = text_box(detail, colors, height=8, read_only=True)
    result_box.pack(fill="both", expand=True)
    panes.add(detail, weight=3)
    ttk.Label(bottom, textvariable=stamp_var, style="Muted.TLabel").pack(side="left")
    state = {"reports": None, "busy": False, "shown": None}
    results = queue.Queue()
    log_lines = queue.Queue()
    runner = WindowRunner(settings_now, log_lines.put)
    if runner_holder is not None:
        runner_holder.append(runner)

    def store():
        return job_queue.JobStore(settings_now().data_path)

    def chosen():
        picked = tree.selection()
        return picked[0] if picked else None

    def show_selected(_event=None):
        job_id = chosen()
        if job_id:
            state["shown"] = job_id
            set_text(result, job_result_text(store(), job_id))

    def open_report():
        job_id = chosen()
        if state["reports"] and job_id:
            path = Path(state["reports"]) / f"{job_id}.md"
            if path.is_file():
                open_file(path)
            else:
                stamp_var.set("That job has no report yet.")

    def on_run():
        stamp_var.set(runner.stop() if runner.running() else runner.start())
        frame.after(300, refresh_now)

    def on_cancel():
        job_id = chosen()
        if not job_id:
            stamp_var.set("Click one in the list first.")
            return
        try:
            job = store().cancel(job_id)
        except (KeyError, OSError) as e:
            stamp_var.set(f"Couldn't cancel: {e}")
            return
        stamp_var.set(f"{STATUS_WORDS.get(job['status'], job['status'])}.")
        refresh_now()

    def on_retry():
        job_id = chosen()
        if not job_id:
            stamp_var.set("Click one in the list first.")
            return
        try:
            store().retry(job_id)
        except (KeyError, ValueError, OSError) as e:
            stamp_var.set(f"Not retried: {e}")
            return
        stamp_var.set("It's waiting to be answered again." + ("" if runner.running() else " Press Start answering."))
        refresh_now()

    run_button.configure(command=on_run)
    cancel_button.configure(command=on_cancel)
    retry_button.configure(command=on_retry)

    def open_logs():
        if logs.folder():
            open_file(logs.folder())
        else:
            stamp_var.set("The logs folder can't be written (check the data folder in your settings).")

    def debug_report():
        try:
            path = logs.write_report([("settings", repr(settings_now()))])
        except OSError as e:
            stamp_var.set(f"Couldn't write the report: {e}")
            return
        stamp_var.set(f"Debug report written (no keys in it): {path}")
        open_file(path)

    ttk.Button(bottom, text="Open report", command=open_report).pack(side="right")
    ttk.Button(bottom, text="Make a debug report", command=debug_report).pack(side="right", padx=(0, 6))
    ttk.Button(bottom, text="Open the logs folder", command=open_logs).pack(side="right", padx=(0, 6))
    tree.bind("<<TreeviewSelect>>", show_selected)
    tree.bind("<Double-1>", lambda _e: open_report())

    def refresh_now():
        if not state["busy"]:
            state["busy"] = True
            s = settings_now()

            def work():
                try:
                    results.put(jobs_snapshot(s))
                except Exception as e:  # noqa: BLE001 - the tab must always get an answer back
                    results.put(e)
            threading.Thread(target=work, daemon=True).start()

    def refresh():
        refresh_now()
        frame.after(REFRESH_MS, refresh)

    def poll():
        while True:                           # the queue's own messages, newest last
            try:
                line = log_lines.get_nowait()
            except queue.Empty:
                break
            stamp_var.set(logs.mask(str(line))[-160:])
            frame.after(300, refresh_now)     # a job changed: show it
        run_button.configure(text="Pause" if runner.running() else "Start answering")
        try:
            data = results.get_nowait()
        except queue.Empty:
            frame.after(200, poll)
            return
        state["busy"] = False
        if isinstance(data, Exception):
            stamp_var.set(f"Couldn't read the queue: {data}")
        else:
            server_var.set(data["server"])
            runner_var.set("Answering the list now (press Pause to stop)" if runner.running() else data["runner"])
            counts_var.set(data["counts"])
            state["reports"] = data["reports"]
            picked = chosen()
            tree.delete(*tree.get_children())
            for job_id, kind, status, calls, name in data["jobs"]:
                added = f"{job_id[:4]}-{job_id[4:6]}-{job_id[6:8]} {job_id[9:11]}:{job_id[11:13]} UTC"
                tree.insert("", "end", iid=job_id, text=name or job_id,
                            values=(STATUS_WORDS.get(status, status), KIND_WORDS.get(kind, kind), added))
            if picked and tree.exists(picked):
                tree.selection_set(picked)
            if state["shown"] and tree.exists(state["shown"]):
                set_text(result, job_result_text(store(), state["shown"]))
            if not stamp_var.get() or stamp_var.get().startswith("Updated"):
                stamp_var.set(f"Updated {data['time']}; refreshes every {REFRESH_MS // 1000} s.")
        frame.after(200, poll)

    def select_job(job_id):
        """Shows one job (used after the Ask tab queues a question)."""
        state["shown"] = job_id
        refresh_now()

    frame.select_job = select_job
    refresh()
    poll()
    return frame


CONSOLES_TAB = "Consoles"


def build_panel_tab(parent, build, problem, colors):
    """One of your own tabs. A panel that fails while building shows the error instead of closing the window."""
    from tkinter import ttk
    frame = ttk.Frame(parent, padding=14)
    if build is not None:
        try:
            build(frame, colors)
            return frame
        except Exception as e:  # noqa: BLE001
            problem = f"This tab failed to open: {type(e).__name__}: {e}"
    ttk.Label(frame, text=problem, wraplength=600, justify="left").pack(anchor="w")
    return frame


def run(config_path=None, config_problem=None, theme="dark", tab=None):
    """Opens the window. `tab` picks the first tab shown by its title; by default Setup until a settings file
    exists, Jobs after. Returns a process exit code."""
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        print("The window needs Tkinter, which this Python doesn't have.\n"
              "  Debian/Ubuntu: sudo apt install python3-tk    Fedora: sudo dnf install python3-tkinter\n"
              "Or set up without the window: garlic-queue init, edit the file it names, then garlic-queue doctor.")
        return 1
    try:
        target = Path(config_path).expanduser() if config_path else (config.find_config() or config.user_config_path())
    except FileNotFoundError:
        target = Path(config_path).expanduser()
    try:
        current = config.load(str(target), environ={}) if target.is_file() else config.Settings()
    except (OSError, ValueError, RuntimeError) as e:
        current, config_problem = config.Settings(), str(e)

    try:
        root = tk.Tk()
    except tk.TclError:
        print("The window can't open here (no screen). Use garlic-queue init, a text editor and "
              "garlic-queue doctor instead.")
        return 1
    root.title("garlic-queue")
    if logs.folder() is None:
        logs.setup(current)                    # opened without the command line (tests, other programs)
    window_log = logs.get("window")
    window_log.info("window opened")

    def window_error(kind, value, tb):
        """A bug in the window: logged with its traceback, and the window keeps going."""
        window_log.error("window error", exc_info=(kind, value, tb))
        try:
            say(f"Something went wrong inside the window ({kind.__name__}: {logs.mask(value)}). The details are in "
                f"the log: {logs.folder()}.")
        except Exception:  # noqa: BLE001 - say() may not exist yet
            pass
    root.report_callback_exception = window_error
    colors = THEMES.get(theme, THEMES["dark"])
    apply_theme(root, ttk, colors)
    root.minsize(640, 0)
    results = queue.Queue()        # background work hands its result to the window through this

    # The connection bar: on every tab, always says whether the model is reachable, in color.
    bar_colors = {"ok": "#2ea043", "warn": "#d29922", "bad": "#e5534b", "wait": colors["muted"]}
    bar = tk.Frame(root, background=colors["panel"], highlightthickness=0)
    bar.pack(fill="x")
    bar_dot = tk.Label(bar, text="\u25cf", font=("TkDefaultFont", 16), background=colors["panel"],
                       foreground=bar_colors["wait"])
    bar_dot.pack(side="left", padx=(12, 6), pady=4)
    bar_text = tk.Label(bar, text="Checking the connection...", font=("TkDefaultFont", 11, "bold"),
                        background=colors["panel"], foreground=colors["fg"], anchor="w")
    bar_text.pack(side="left", fill="x", expand=True)
    bar_button = ttk.Button(bar, text="Check now")
    bar_button.pack(side="right", padx=8, pady=4)
    checks = queue.Queue()
    check_state = {"busy": False, "last": None}

    def show_connection(state, line):
        check_state["last"] = state
        bar_dot.configure(foreground=bar_colors.get(state, bar_colors["wait"]))
        bar_text.configure(text=line)
        if state == "ok":
            status_card.configure(text="\u2714  " + line, foreground=bar_colors["ok"])
        else:
            status_card.configure(text="\u2716  " + line, foreground=bar_colors[state])

    def check_now():
        if check_state["busy"]:
            return
        check_state["busy"] = True
        s, saved = settings_for_jobs(), target.is_file()

        def work():
            try:
                checks.put(connection_check(s, saved=saved))
            except Exception as e:  # noqa: BLE001
                checks.put(("bad", f"Couldn't check the connection: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def poll_checks():
        try:
            state, line = checks.get_nowait()
        except queue.Empty:
            pass
        else:
            check_state["busy"] = False
            show_connection(state, line)
        root.after(200, poll_checks)

    def check_every():
        check_now()
        root.after(15_000, check_every)
    bar_button.configure(command=check_now)

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True)
    frame = ttk.Frame(notebook, padding=14)
    notebook.add(frame, text=SETUP_TAB)
    frame.columnconfigure(0, weight=1)

    # --- the simple part: where the model runs, as two plain choices
    ttk.Label(frame, text="Your AI model", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    status_card = tk.Label(frame, text="Checking the connection...", font=("TkDefaultFont", 12, "bold"),
                           background=colors["panel"], foreground=colors["muted"], anchor="w", justify="left",
                           padx=12, pady=10, wraplength=640)
    status_card.grid(row=1, column=0, sticky="ew", pady=(6, 12))
    ttk.Label(frame, text="Where does your model run? Use the box that fits (you only need one).",
              style="Heading.TLabel").grid(row=2, column=0, sticky="w")
    choices = ttk.Frame(frame)
    choices.grid(row=3, column=0, sticky="ew", pady=(6, 0))
    choices.columnconfigure(0, weight=1, uniform="c")
    choices.columnconfigure(1, weight=1, uniform="c")

    def card(column, title):
        c = tk.Frame(choices, background=colors["bg"], highlightthickness=1, highlightbackground=colors["border"])
        c.grid(row=0, column=column, sticky="nsew", padx=(0, 8) if column == 0 else (8, 0))
        inner = ttk.Frame(c, padding=10)
        inner.pack(fill="both", expand=True)
        ttk.Label(inner, text=title, style="Heading.TLabel").pack(anchor="w")
        return inner

    ps4 = card(0, "On a PS4 or another computer")
    ttk.Label(ps4, text="PS4: open Garlic LLM and press L3 on the chat screen. Type the address it shows at the top "
                        "(like 192.168.1.20:8080), then press Connect.", wraplength=290, justify="left").pack(
        anchor="w", pady=(4, 6))
    typed = tk.StringVar(value="" if current.base_url.startswith("http://localhost") else
                         address_of(current) if target.is_file() else "")
    address_entry = ttk.Entry(ps4, textvariable=typed)
    address_entry.pack(fill="x")
    connect_button = ttk.Button(ps4, text="Connect", style="Big.TButton")
    connect_button.pack(anchor="w", pady=(8, 0))
    here = card(1, "On this computer")
    ttk.Label(here, text="LM Studio, Ollama or llama.cpp. Start it first (in LM Studio: switch the server on in the "
                         "Developer tab), then press the button.", wraplength=290, justify="left").pack(
        anchor="w", pady=(4, 6))
    find_auto = ttk.Button(here, text="Find it on this computer", style="Big.TButton")
    find_auto.pack(anchor="w", pady=(8, 0))
    result_line = tk.StringVar(value="")
    ttk.Label(frame, textvariable=result_line, style="Big.TLabel", wraplength=640, justify="left").grid(
        row=6, column=0, sticky="w", pady=(12, 0))

    # --- the advanced part: hidden until asked for
    show_advanced = tk.BooleanVar(value=False)
    advanced_toggle = ttk.Checkbutton(frame, text="Show advanced settings", variable=show_advanced)
    advanced_toggle.grid(row=7, column=0, sticky="w", pady=(14, 0))
    advanced = ttk.Frame(frame)
    advanced.columnconfigure(1, weight=1)
    row = 0

    def label(text, **kw):
        nonlocal row
        ttk.Label(advanced, text=text, wraplength=600, justify="left", **kw).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(8, 2))
        row += 1

    label("Pick the program you use, or type the address yourself.")
    preset = tk.StringVar(value=CHOOSE)
    preset_box = ttk.Combobox(advanced, textvariable=preset, values=list(PRESETS), state="readonly", width=45)
    preset_box.grid(row=row, column=0, columnspan=3, sticky="w")
    row += 1
    hint = tk.StringVar(value="")
    ttk.Label(advanced, textvariable=hint, wraplength=600, style="Muted.TLabel").grid(
        row=row, column=0, columnspan=3, sticky="w")
    row += 1
    fields = {}

    def entry(name, caption, value, note=""):
        nonlocal row
        ttk.Label(advanced, text=caption).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
        var = tk.StringVar(value=str(value))
        widget = ttk.Combobox(advanced, textvariable=var) if name == "model" else ttk.Entry(advanced, textvariable=var)
        widget.grid(row=row, column=1, sticky="ew", pady=3)
        fields[name] = (var, widget)
        if note:
            ttk.Label(advanced, text=note, style="Muted.TLabel").grid(row=row, column=2, sticky="w", padx=(8, 0))
        row += 1

    entry("base_url", "Server address", current.base_url)
    entry("model", "Model name", current.model, "blank = the server's default")
    find_button = ttk.Button(advanced, text="Find models")
    find_button.grid(row=row - 1, column=2, sticky="w", padx=(8, 0))
    entry("context_tokens", "Context (tokens)", current.context_tokens, "0 = ask the server")
    entry("api_key_env", "Key variable name", current.api_key_env, "only the NAME, never the key")
    key_line = tk.StringVar(value=key_status(current))
    ttk.Label(advanced, textvariable=key_line, style="Muted.TLabel").grid(row=row, column=1, columnspan=2, sticky="w")
    row += 1
    buttons = ttk.Frame(advanced)
    buttons.grid(row=row, column=0, columnspan=3, sticky="w", pady=(6, 0))
    test_button = ttk.Button(buttons, text="Test connection")
    save_button = ttk.Button(buttons, text="Save settings")
    test_button.pack(side="left")
    save_button.pack(side="left", padx=8)
    ttk.Button(buttons, text="Close the window", command=lambda: on_close()).pack(side="left")

    status_box, status = text_box(frame, colors, height=6, read_only=True)

    def place_advanced():
        if show_advanced.get():
            advanced.grid(row=8, column=0, sticky="ew", pady=(4, 0))
            status_box.grid(row=9, column=0, sticky="nsew", pady=(10, 0))
            frame.rowconfigure(9, weight=1)
        else:
            advanced.grid_remove()
            status_box.grid_remove()
            frame.rowconfigure(9, weight=0)
    advanced_toggle.configure(command=place_advanced)

    def say(text):
        status.configure(state="normal")
        status.insert("end", text + "\n")
        status.see("end")
        status.configure(state="disabled")

    say(f"Settings file: {target}")
    if config_problem:
        say(f"The current settings file has a problem: {config_problem}\nSaving from this window fixes the four "
            "settings shown; anything else must be fixed in the file.")
        result_line.set("Your settings file has a problem; pressing Connect or Find it on this computer writes a fresh one.")
    overridden = env_overrides()
    if overridden:
        say("Note: these environment variables override the settings file while they are set: "
            + ", ".join(overridden))

    def form():
        return {name: var.get() for name, (var, _) in fields.items()}

    def settings_or_say():
        try:
            return form_to_settings(form(), base=current)
        except ValueError as e:
            say(f"Check the form: {e}")
            return None

    def on_preset(_event=None):
        name = preset.get()
        if name in PRESETS:
            address, advice = PRESETS[name]
            fields["base_url"][0].set(address)
            hint.set(advice)

    all_buttons = (test_button, save_button, find_button, find_auto, connect_button)

    def in_background(work, done_text):
        def runner():
            try:
                results.put((done_text, work()))
            except Exception as e:  # noqa: BLE001 - the window must always get an answer back
                results.put((done_text, e))
        for b in all_buttons:
            b.state(["disabled"])
        threading.Thread(target=runner, daemon=True).start()

    def poll():
        try:
            kind, result = results.get_nowait()
        except queue.Empty:
            root.after(150, poll)
            return
        for b in all_buttons:
            b.state(["!disabled"])
        if kind == "models":
            if isinstance(result, Exception):
                say(f"Couldn't list the models: {models_problem(result)}.")
            elif not result:
                say("The server lists no models. Type the name yourself, or load a model in the server first.")
            else:
                fields["model"][1].configure(values=result)
                if not fields["model"][0].get():
                    fields["model"][0].set(result[0])
                say("Models found: " + ", ".join(result[:12]) + (" ..." if len(result) > 12 else ""))
        elif kind == "test":
            say(str(result))
        elif kind == "connect":
            settings, message = result if not isinstance(result, Exception) else (None, f"Something broke: {result}")
            say(message)
            if settings is None:
                result_line.set(message)
            else:
                for name in FORM_FIELDS:
                    fields[name][0].set(str(getattr(settings, name)))
                try:
                    save_form(target, settings)
                except (OSError, ValueError) as e:
                    result_line.set(f"It works, but the settings couldn't be saved: {e}")
                else:
                    result_line.set(message + " Taking you to the Ask tab...")
                    show_connection("ok", message.split(" You can")[0].rstrip("."))
                    root.after(300, check_now)
                    root.after(1500, lambda: show_tab(ASK_TAB))
        root.after(150, poll)

    def on_connect(address):
        base = settings_or_say() or current
        result_line.set("Looking for your model..." if not address else f"Trying {normalize_address(address)}...")
        in_background(lambda: connect(base, address), "connect")

    find_auto.configure(command=lambda: on_connect(""))
    connect_button.configure(command=lambda: on_connect(typed.get()) if typed.get().strip()
                             else result_line.set("Type the address first, like 192.168.1.20:8080."))
    address_entry.bind("<Return>", lambda _e: connect_button.invoke())

    def on_find():
        s = settings_or_say()
        if s:
            say(f"Asking {s.models_url} for its models...")
            in_background(lambda: model_ids(s), "models")

    def on_test():
        s = settings_or_say()
        if s:
            key_line.set(key_status(s))
            say("Sending one tiny test question...")
            in_background(lambda: test_connection(s), "test")

    def on_save():
        s = settings_or_say()
        if not s:
            return
        try:
            save_form(target, s)
        except (OSError, ValueError) as e:
            say(f"Not saved: {e}")
            return
        say(f"Saved to {target}.\n{next_steps()}")
        show_tab(ASK_TAB)
        root.after(300, check_now)

    def settings_for_jobs():
        """What Setup shows if it is valid, else what was loaded, so the Jobs tab follows a changed address."""
        try:
            return form_to_settings(form(), base=current)
        except ValueError:
            return current

    def show_tab(title):
        title = SETUP_TAB if title.lower() == "setup" else title     # the old name still works
        for tab_id in notebook.tabs():
            if notebook.tab(tab_id, "text").lower() == title.lower():
                notebook.select(tab_id)
                return True
        return False

    runners = []
    jobs_tab = build_jobs_tab(notebook, settings_for_jobs, colors, runner_holder=runners)

    def queued(job_id):
        jobs_tab.select_job(job_id)
        show_tab(JOBS_TAB)
    notebook.add(build_ask_tab(notebook, settings_for_jobs, colors, on_queued=queued), text=ASK_TAB)
    notebook.add(jobs_tab, text=JOBS_TAB)
    from . import consoles_tab
    notebook.add(consoles_tab.build(notebook, settings_for_jobs, target, colors), text=CONSOLES_TAB)
    for title, build, problem in load_panels():
        notebook.add(build_panel_tab(notebook, build, problem, colors), text=title)
    wanted = tab or (ASK_TAB if target.is_file() else SETUP_TAB)
    if not show_tab(wanted):
        say(f"There is no tab called {wanted!r}; the tabs are: "
            + ", ".join(notebook.tab(t, "text") for t in notebook.tabs()))

    def on_close():
        for r in runners:
            r.close()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)

    preset_box.bind("<<ComboboxSelected>>", on_preset)
    find_button.configure(command=on_find)
    test_button.configure(command=on_test)
    save_button.configure(command=on_save)
    root.after(150, poll)
    poll_checks()
    root.after(400, check_every)
    root.mainloop()
    return 0
