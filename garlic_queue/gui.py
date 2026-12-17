"""The garlic-queue window. Tabs:

- Connect: baby-proof setup: one click finds AI models on this computer or your home network, lets you reorder
  which AI answers first (Make #1 / Move Up / Move Down), pick an offline Wikipedia .zim file, and save keys safely.
- Ask: type a question, get the answer in the window (or put it in the queue to be answered later).
- Jobs: what the server is doing and this app's queue: start/pause, bump a job to the front, read results, cancel, retry.
- Models: each model server's current question and its last answers, in priority order.
- Schedules: hands-off jobs that write a status file (docs/JOB-STATUS.md): state, progress, failures, Stop/Start.
- Consoles: the PS3 and Xbox 360 instruction oracles. Guide: the plain-language guide.
- Your own tabs: every Python file in the panels folder (see `panels_path`) becomes one more tab.
"""
import ctypes
import gc
import json
import importlib.util
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

from . import (
    backends,
    config,
    console_ask,
    console_use,
    consoles,
    dashboard_tab,
    find_servers,
    fleet,
    gui_dialogs,
    killswitch,
    logs,
    modules,
    secret_ui,
    zim_manager,
)
from . import pool as pool_mod
from . import queue as job_queue
from .askloop import ask_with_helpers
from .client import Client, LLMError, ReplyCutOff, strip_thinking


def _trim_process_memory():
    """Collect cyclic Python garbage and release freed heap arenas on Linux glibc."""
    try:
        gc.collect()
        if sys.platform.startswith("linux"):
            libc = ctypes.CDLL("libc.so.6")
            trim = getattr(libc, "malloc_trim", None)
            if trim is not None:
                trim(0)
    except Exception:  # noqa: BLE001
        pass
from .pool import make_client
from .wiki import WikiHelper, ZimWiki, open_multi_wiki, wiki_ready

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

THEMES = {
    "dark": {"bg": "#1e1f22", "panel": "#2b2d31", "fg": "#e6e6e6", "muted": "#a0a4ab", "accent": "#4c8dff",
             "select": "#3a5f9e", "border": "#45474d", "disabled": "#6b6e75"},
    "light": {"bg": "#f4f4f5", "panel": "#ffffff", "fg": "#1e1f22", "muted": "#5b5f66", "accent": "#2563eb",
              "select": "#bfd4ff", "border": "#c9cbd0", "disabled": "#9a9da3"},
}


def enable_hidpi():
    """Prevents blurry or clipped Tkinter windows on Windows high-DPI displays."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass


def apply_theme(root, ttk, colors):
    """Colors every widget the window uses. 'clam' accepts custom colors consistently on Windows, macOS, and Linux."""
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
    root.option_add("*TCombobox*Listbox.background", c["panel"])
    root.option_add("*TCombobox*Listbox.foreground", c["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["select"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["fg"])
    style.configure("Treeview", background=c["panel"], fieldbackground=c["panel"], foreground=c["fg"],
                    rowheight=24, bordercolor=c["border"])
    style.configure("Treeview.Heading", background=c["bg"], foreground=c["fg"], relief="flat")
    style.map("Treeview", background=[("selected", c["select"])])
    style.map("Treeview.Heading", background=[("active", c["panel"])])
    style.configure("Sash", background=c["border"], sashthickness=6, gripcount=0)
    style.configure("TPanedwindow", background=c["bg"])
    for bar in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(bar, background=c["panel"], troughcolor=c["bg"], arrowcolor=c["fg"], bordercolor=c["border"])
        style.map(bar, background=[("active", c["select"])])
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


FORM_FIELDS = ("base_url", "model", "context_tokens", "api_key_env")


def form_to_settings(form, base=None):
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
    environ = os.environ if environ is None else environ
    if environ.get(settings.api_key_env):
        return f"{settings.api_key_env} is set (its value is never shown)"
    if settings.api_key_file and Path(settings._resolve(settings.api_key_file)).is_file():
        return "a key is saved for it (Save key; its value is never shown)"
    return f"{settings.api_key_env} is not set and no key is saved; that's fine unless your server needs a key"


def env_overrides(environ=None):
    environ = os.environ if environ is None else environ
    return [name for name in config.ENV_OVERRIDES if environ.get(name)]


class ModelList(list):
    marks_loaded = False
    running = None


def model_ids(settings, opener=None, timeout=15):
    data = Client(settings, opener=opener)._get_json(settings.models_url, timeout=timeout)
    listed = data.get("data") if isinstance(data, dict) else None
    loaded = {}
    for m in (listed if isinstance(listed, list) else []):
        if isinstance(m, dict) and isinstance(m.get("id"), str):
            mark = m.get("loaded")
            loaded[m["id"]] = mark if isinstance(mark, bool) else loaded.get(m["id"])
    order = {True: 0, None: 1, False: 2}
    ids = ModelList(sorted(loaded, key=lambda name: (order[loaded[name]], name)))
    ids.marks_loaded = any(mark is not None for mark in loaded.values())
    ids.running = next((name for name in ids if loaded[name] is True), None)
    return ids


def pick_model(wanted, models):
    if wanted and (not models or wanted in models):
        return wanted
    if not models or getattr(models, "marks_loaded", False):
        return ""
    return models[0]


def next_steps(platform=None):
    windows = (platform or sys.platform).startswith("win")
    launcher = r".\garlic.bat" if windows else "./garlic.sh"
    return ("Next: open the Ask tab, type a question and press Ask.\n"
            f"From a terminal it is: {launcher} ask \"In two sentences, what is a hash table?\" "
            f"(or garlic-queue ask ... if you installed it). If anything goes wrong, {launcher} doctor checks every "
            "part and says what to fix.")


def test_connection(settings, opener=None):
    client = Client(settings, opener=opener)
    thinks = ""
    try:
        try:
            answer, seconds = client.chat("Reply with the single word: ready", max_tokens=200)
        except ReplyCutOff:
            answer, seconds = client.chat("Reply with the single word: ready")
            thinks = (" This model thinks before it answers; whether to leave that on is in docs/LOCAL-LLMS.md, "
                      "section 10.")
    except LLMError as e:
        return f"Not working yet: {e}"
    return f"It works. The model answered in {seconds:.1f} s: {answer.strip()[:60]!r}.{thinks}"


LOCAL_SERVERS = (("LM Studio", "http://localhost:1234/v1"), ("Ollama", "http://localhost:11434/v1"),
                 ("llama.cpp", "http://localhost:8080"), ("vLLM", "http://localhost:8000/v1"))


def normalize_address(text):
    text = "".join(str(text).split())
    if text and "://" not in text:
        text = "http://" + text
    return text.rstrip("/")


def find_local_server(base, opener=None):
    for name, address in LOCAL_SERVERS:
        try:
            return name, address, model_ids(replace(base, base_url=address), opener=opener, timeout=3)
        except Exception:  # noqa: BLE001
            continue
    return None


def connect(base, address="", opener=None):
    """Finds a model server (on this PC, or automatically on your home network if none is local),
    picks its model, and sends one tiny test question."""
    address = normalize_address(address)
    if not address:
        found = find_local_server(base, opener)
        if not found:
            # Also scan home network automatically so a beginner never has to hunt for a PS4 or second PC IP!
            try:
                hits = find_servers.scan(opener=opener)
            except Exception:  # noqa: BLE001
                hits = []
            ready_hits = [h for h in hits if h.get("state") in ("ready", "loading")]
            if ready_hits:
                address = ready_hits[0]["address"]
                name = f"network model at {address}"
                try:
                    models = model_ids(replace(base, base_url=address), opener=opener, timeout=8)
                except Exception:  # noqa: BLE001
                    models = None
            elif hits:
                return None, (f"I found a model server at {hits[0]['address']}, and it wants a key. "
                              "Type that address in the left box, click 'Show advanced settings' to save its key, "
                              "then press Connect.")
            else:
                return None, ("I couldn't find a model program on this computer or your home network.\n"
                              "- LM Studio: open it, go to the Developer tab and switch the server on.\n"
                              "- Ollama: start it.\n"
                              "- PS4 (Garlic LLM): press L3 on the chat screen and type the address shown.\n"
                              "Then press the button again.")
        else:
            name, address, models = found
    else:
        name, models = "the server", None
        try:
            models = model_ids(replace(base, base_url=address), opener=opener, timeout=10)
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            if code in (401, 403):
                return None, ("The server wants a key (a password for programs). Open Advanced settings, type it "
                              "in the Key box and press Save key (it's never shown), then press Connect again.")
            if code is None:
                return None, (f"Nothing answered at {address}.\nCheck that the model program is running and the "
                              "address is right (on a PS4: press L3 in the chat screen; the address is shown at the "
                              "top, and the port is usually 8080).")
            models = None
    model = pick_model(base.model, models)
    try:
        settings = config.validate(replace(base, base_url=address, model=model))
    except ValueError as e:
        return None, f"That address doesn't look right: {e}"
    answer = test_connection(settings, opener=opener)
    if not answer.startswith("It works"):
        return None, f"I found {name}, but it didn't answer a test question.\n{answer}"
    shown = model or getattr(models, "running", None)
    return settings, f"Connected to {name}{f' (model {shown})' if shown else ''}. You can ask questions now!"


def address_of(settings):
    return settings.server_root.split("://", 1)[-1].rstrip("/")


def connection_check(settings, saved=True, opener=None):
    if not saved:
        return "bad", "Not connected yet. Go to the Connect tab and press Find my AI."
    if settings.backend_kind:
        return "ok", f"Questions go to {backends.label(settings.backend)} (started for each question)"
    where = address_of(settings)
    try:
        ids = model_ids(settings, opener=opener, timeout=5)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None)
        if code in (401, 403):
            if not settings.api_key:
                return "bad", (f"Not connected: {where} wants a key, and {settings.api_key_env} isn't set where this "
                               "window was opened. Save the key on the Connect tab.")
            return "bad", (f"Not connected: {where} refused the key in {settings.api_key_env}. Check it's the right key.")
        if code is not None:
            return "warn", f"{where} answers, but not like a model server (HTTP {code}). Press Connect to test it."
        return "bad", (f"Not connected: nothing answers at {where}. Is the model program (or the PS4's Garlic LLM "
                       "app) running?")
    if settings.model and ids and settings.model not in ids:
        return "warn", f"Connected to {where}, but the model {settings.model} isn't there. Press Connect again."
    model = settings.model or (ids[0] if ids and (ids.running or not ids.marks_loaded) else "its running model")
    return "ok", f"Connected to {model} at {where}"


def save_form(path, settings):
    path = Path(path)
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
    else:
        example = Path(__file__).resolve().parent / "config.example.toml"
        text = example.read_text(encoding="utf-8") if example.is_file() else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.{os.getpid()}.saving")
    try:
        draft.write_text(text, encoding="utf-8")
        for name in FORM_FIELDS:
            config.set_value_in_file(draft, name, getattr(settings, name))
        config.load(str(draft), environ={})
        os.replace(draft, path)
    finally:
        if draft.exists():
            draft.unlink()
    return path


def models_problem(error):
    code = getattr(error, "code", None)
    if code in (401, 403):
        return ("the server refused: it needs a key, or the key is wrong. Type the key in the Key box below and "
                "press Save key (it's never shown), then try again")
    if code == 404:
        return "the server has no model list at that address. Check the address, or type the model name yourself"
    if code is not None:
        return f"the server answered HTTP {code}. You can type the model name yourself"
    return "no answer. Is the server running, and is the address right? You can also type the model name yourself"


SETUP_TAB = "Connect"
JOBS_TAB = "Jobs"
ASK_TAB = "Ask"
REFRESH_MS = 10_000


def panels_path():
    home = config.app_home()
    return home / "panels" if home else config.user_config_path().parent / "panels"


def load_panels(folder=None):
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
        except Exception as e:  # noqa: BLE001
            out.append((path.stem, None, f"{path.name} didn't load: {type(e).__name__}: {e}"))
    return out


def server_status(settings, opener=None):
    if settings.backend_kind:
        return "Model: " + backends.label(settings.backend) + " (started for each question)"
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


_JOBS_META_CACHE: dict[str, tuple[int, int, dict]] = {}


def _cached_all_jobs(store):
    folder = Path(store.jobs)
    if not folder.is_dir():
        return []
    live_keys: set[str] = set()
    out = []
    for path in sorted(folder.glob("*.json")):
        if path.name.startswith("."):
            continue
        k = str(path)
        live_keys.add(k)
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
        cached = _JOBS_META_CACHE.get(k)
        if cached and cached[0] == sig[0] and cached[1] == sig[1]:
            out.append(cached[2])
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "id" in raw:
                compact = {
                    "id": raw["id"],
                    "kind": raw.get("kind", "qa"),
                    "status": raw.get("status", "queued"),
                    "calls": list(raw.get("calls") or []),
                    "name": raw.get("name") or "",
                    "priority": int(raw.get("priority", 0)),
                    "created_ns": int(raw.get("created_ns") or 0),
                    "server": raw.get("server") or "",
                    "cross_check": bool(raw.get("cross_check", False)),
                    "updated": raw.get("updated") or "",
                    "oracle_suite": str((raw.get("state") or {}).get("suite") or ""),
                    "oracle_mode": str((raw.get("state") or {}).get("mode") or ""),
                    "oracle_ok": (raw.get("state") or {}).get("ok"),
                    "oracle_run_dir": str((raw.get("state") or {}).get("run_dir") or ""),
                    "progress_pct": float((raw.get("state") or {}).get("progress_pct") or 0.0),
                }
                _JOBS_META_CACHE[k] = (sig[0], sig[1], compact)
                out.append(compact)
        except Exception:  # noqa: BLE001
            continue
    for stale_k in [k for k in _JOBS_META_CACHE if k not in live_keys]:
        _JOBS_META_CACHE.pop(stale_k, None)
    return out


def _cod3_oracle_live_info(store, j) -> tuple[str, float]:
    st = j["status"]
    mode = (j.get("oracle_mode") or "").upper()
    suite = j.get("oracle_suite") or ""
    pct = float(j.get("progress_pct") or 0.0)
    run_dir = j.get("oracle_run_dir") or ""
    p_file = (Path(run_dir) / "progress.json") if run_dir else None
    if (p_file is None or not p_file.is_file()) and suite == "cod3_overnight" and store.reports.is_dir():
        dirs = sorted(store.reports.glob(f"overnight-cod3-{mode.lower()}-*"))
        if dirs:
            p_file = dirs[-1] / "progress.json"
    p_data = None
    if p_file and p_file.is_file():
        try:
            p_data = json.loads(p_file.read_text(encoding="utf-8"))
            if "progress_pct" in p_data:
                pct = float(p_data["progress_pct"])
        except Exception:  # noqa: BLE001
            p_data = None
    if st in ("answering", "working"):
        if suite == "cod3_overnight" and p_data:
            res_tag = f" r{p_data['resume_count']}" if p_data.get("resume_count") else ""
            if p_data.get("stopped_by") == "STOP_file" and st != "answering":
                return f"Paused ({mode} {pct:.0f}%{res_tag})", pct
            return f"Running ({mode} {pct:.0f}% · c{p_data.get('cycles_done', 0)} · {p_data.get('total_cases', 0)})", pct
        return f"Running ({mode or 'Oracle'})", pct
    if st == "done":
        if j.get("oracle_ok") is False:
            return "Done (mismatch)", 100.0
        if j.get("oracle_ok") is True:
            return "Done (0 mismatch)", 100.0
        return "", 100.0
    return "", pct


def _job_progress_pct(store, j) -> tuple[str, float]:
    if j["kind"] == "cod3_oracle":
        return _cod3_oracle_live_info(store, j)
    st = j["status"]
    if st in ("done", "unsure"):
        return "", 100.0
    if st in ("answering", "working"):
        calls = len(j.get("calls") or [])
        return "", float(min(95, max(10, calls * 25)))
    return "", 0.0


def jobs_snapshot(settings, opener=None):
    store = job_queue.JobStore(settings.data_path)
    jobs = _cached_all_jobs(store)
    counts = {}
    for j in jobs:
        counts[j["status"]] = counts.get(j["status"], 0) + 1
    open_rows = sorted(
        [j for j in jobs if j["status"] not in ("done", "cancelled")],
        key=lambda j: (-int(j.get("priority", 0)), int(j.get("created_ns") or 0), str(j["id"])),
    )
    done_rows = [j for j in jobs if j["status"] in ("done", "cancelled")][-20:]
    shown = open_rows + done_rows
    job_rows = []
    for j in shown:
        ost, pct = _job_progress_pct(store, j)
        job_rows.append((
            j["id"], j["kind"], j["status"], len(j.get("calls", [])), j.get("name") or "",
            int(j.get("priority", 0)), j.get("server") or "", bool(j.get("cross_check", False)),
            j.get("updated") or "", ost, pct,
        ))
    return {"server": server_status(settings, opener), "runner": runner_status(store),
            "counts": ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "no jobs yet",
            "servers_list": ["Auto (priority order)"] + list(config.ordered_server_names(settings)),
            "jobs": job_rows,
            "reports": str(store.reports), "time": time.strftime("%H:%M:%S")}


def open_file(path):
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def scrolled(parent, make, horizontal=False):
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
    import tkinter as tk
    # GUI_MEMORY_SAFEGUARD_V1: cap undo stack on editable boxes
    box, text = scrolled(parent, lambda p: tk.Text(
        p, height=height, width=80, wrap="word", relief="flat", background=colors["panel"], foreground=colors["fg"],
        insertbackground=colors["fg"], highlightthickness=1, highlightbackground=colors["border"],
        highlightcolor=colors["accent"], padx=8, pady=6, undo=not read_only,
        maxundo=(0 if read_only else 128)))
    if read_only:
        text.configure(state="disabled")
    return box, text


_SCROLL_AREAS = set()


def _wheel(event):
    """Cross-platform mouse wheel handler (Windows delta=120, macOS delta=1, Linux Button-4/5)."""
    try:
        widget = event.widget.winfo_containing(event.x_root, event.y_root)
    except Exception:  # noqa: BLE001
        return
    if widget is None or widget.winfo_class() in ("Text", "Treeview", "Listbox", "TCombobox"):
        return
    if getattr(event, "num", 0) == 4:
        step = -1
    elif getattr(event, "num", 0) == 5:
        step = 1
    else:
        delta = getattr(event, "delta", 0)
        if delta == 0:
            return
        step = -1 if delta > 0 else 1
    while widget is not None:
        if widget in _SCROLL_AREAS:
            top, bottom = widget.yview()
            if (step < 0 and top > 0.0) or (step > 0 and bottom < 1.0):
                widget.yview_scroll(step, "units")
                return
        widget = widget.master


def scroll_area(parent, colors, padding=0, height=None):
    import tkinter as tk
    from tkinter import ttk
    outer = ttk.Frame(parent)
    outer.rowconfigure(0, weight=1)
    outer.columnconfigure(0, weight=1)
    canvas = tk.Canvas(outer, background=colors["bg"], highlightthickness=0, borderwidth=0, yscrollincrement=24)
    if height:
        canvas.configure(height=height)
    canvas.grid(row=0, column=0, sticky="nsew")
    bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=bar.set)
    inner = ttk.Frame(canvas, padding=padding)
    item = canvas.create_window(0, 0, window=inner, anchor="nw")
    pending = {"fit": False}

    def fit():
        pending["fit"] = False
        try:
            width, h = canvas.winfo_width(), canvas.winfo_height()
            need = inner.winfo_reqheight()
        except tk.TclError:
            return
        if width <= 1:
            return
        canvas.itemconfigure(item, width=width, height=max(h, need))
        canvas.configure(scrollregion=(0, 0, width, max(h, need)))
        if need > h + 2:
            bar.grid(row=0, column=1, sticky="ns")
        else:
            bar.grid_remove()
            canvas.yview_moveto(0)

    def later(_event=None):
        if not pending["fit"]:
            pending["fit"] = True
            canvas.after_idle(fit)
    canvas.bind("<Configure>", later, add="+")
    inner.bind("<Configure>", later, add="+")
    _SCROLL_AREAS.add(canvas)
    canvas.bind("<Destroy>", lambda _e: _SCROLL_AREAS.discard(canvas), add="+")
    root = parent.winfo_toplevel()
    if not getattr(root, "_garlic_wheel", False):
        root._garlic_wheel = True
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.bind_all(sequence, _wheel, add="+")
    return outer, inner


def follow_width(label, margin=6, minimum=140):
    try:
        padding = 2 * int(float(str(label.cget("padx"))))
    except Exception:  # noqa: BLE001
        padding = 0

    def fit(event):
        width = max(minimum, event.width - margin - padding)
        try:
            current = int(float(str(label.cget("wraplength")) or 0))
        except (TypeError, ValueError):
            current = 0
        if abs(current - width) > 3:
            label.configure(wraplength=width)
    label.bind("<Configure>", fit, add="+")
    label._follows_width = True


def wrap_labels(widget):
    for child in widget.winfo_children():
        wrap_labels(child)
        if child.winfo_class() not in ("TLabel", "Label") or getattr(child, "_follows_width", False):
            continue
        try:
            wraps = int(float(str(child.cget("wraplength")) or 0)) > 0
        except (TypeError, ValueError):
            wraps = False
        if not wraps:
            continue
        manager = child.winfo_manager()
        if manager == "pack":
            info = child.pack_info()
            if info.get("side") in ("top", "bottom"):
                child.pack_configure(fill="x")
        elif manager == "grid":
            sticky = str(child.grid_info().get("sticky", ""))
            child.grid_configure(sticky="".join(sorted(set(sticky + "ew"))))
        child.configure(anchor="w")
        follow_width(child)


def fit_to_screen(root, width=1020, height=800):
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    w, h = max(520, min(width, screen_w - 60)), max(400, min(height, screen_h - 100))
    root.geometry(f"{w}x{h}")
    root.minsize(min(580, w), min(440, h))


LIGHT_COLORS = {"ok": "#2ea043", "warn": "#d29922", "bad": "#e5534b"}


def status_light(parent, colors, name, background=None, on_click=None):
    import tkinter as tk
    bg = background or colors["bg"]
    box = tk.Frame(parent, background=bg)
    dot = tk.Label(box, text="· [IDLE]", background=bg, foreground=colors["muted"],
                   font=("TkFixedFont", 9, "bold"), width=10, anchor="w")
    dot.pack(side="left")
    words = tk.Label(box, text=f"{name}: checking", background=bg, foreground=colors["fg"])
    words.pack(side="left", padx=(2, 0))

    def show(state, text=None):
        level, short = consoles.light(state)
        st_key = str(state or "").strip().lower()
        if st_key in fleet.STATUS_SYMBOLS:
            badge, blvl, _ = fleet.symbol_for(st_key)
        else:
            badge, blvl, _ = fleet.symbol_for(
                "online" if level == "ok" else ("warn" if level == "warn" else ("offline" if level == "bad" else "idle"))
            )
        dot.configure(text=badge, foreground=LIGHT_COLORS.get(blvl, LIGHT_COLORS.get(level, colors["muted"])))
        words.configure(text=f"{name}: {text or short}")
    box.show = show
    if on_click:
        for w in (box, dot, words):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _e: on_click())
    return box


def set_text(widget, value):
    old = str(widget.cget("state"))
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", value)
    widget.configure(state=old)


def job_result_text(store, job_id):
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
    lines = [f"Job {job_id} ({job['kind']}): {job['status']}."]
    if job["status"] in ("queued", "working"):
        lines.append("Not answered yet. Press Start answering if nothing is working on it.")
    if job["status"] == "answering":
        if job["kind"] == "cod3_oracle":
            suite = state.get("suite") or "cod3"
            mode = state.get("mode") or "x360"
            if suite == "cod3_overnight":
                dirs = sorted(store.reports.glob(f"overnight-cod3-{mode}-*")) if store.reports.is_dir() else []
                if dirs and (dirs[-1] / "SUMMARY.md").is_file():
                    return logs.mask((dirs[-1] / "SUMMARY.md").read_text(encoding="utf-8"))
            lines.append(f"Running {suite} on {mode.upper()} hardware oracle right now (no LLM)...")
        else:
            lines.append("The model is answering it right now; the answer appears here when it's done.")
    if job.get("error"):
        lines.append(f"Last problem: {logs.mask(job['error'])}")
    if state.get("prompt"):
        lines.append("\nQuestion:\n" + state["prompt"])
    elif state.get("goal"):
        lines.append("\nGoal:\n" + state["goal"])
    return "\n".join(lines)


def think_setting(think_harder):
    return "high" if think_harder else None


def build_ask_tab(parent, settings_now, colors, on_queued=None):
    import tkinter as tk
    from tkinter import ttk
    outer, frame = scroll_area(parent, colors, padding=14)
    frame.columnconfigure(0, weight=1)
    ttk.Label(frame, text="Ask your AI anything", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Label(frame, text="1. Type your question. 2. Press Ask (or Ctrl+Enter). 3. The answer appears below.",
              wraplength=640, justify="left").grid(row=1, column=0, sticky="w", pady=(4, 6))
    question_box, question = text_box(frame, colors, height=5)
    question_box.grid(row=2, column=0, sticky="nsew")
    controls = ttk.Frame(frame)
    controls.grid(row=3, column=0, sticky="ew", pady=8)
    buttons = ttk.Frame(controls)
    buttons.pack(fill="x")
    ask_button = ttk.Button(buttons, text="Ask", style="Big.TButton")
    ask_button.pack(side="left")
    think = tk.BooleanVar(master=frame, value=False)
    ttk.Checkbutton(buttons, text="Think harder (slower)", variable=think).pack(side="left", padx=(14, 0))
    cross_check_var = tk.BooleanVar(master=frame, value=False)
    ttk.Checkbutton(buttons, text="Cross-check (2 AIs)", variable=cross_check_var).pack(side="left", padx=(10, 0))
    target_var = tk.StringVar(master=frame, value="Auto (priority order)")
    target_box = ttk.Combobox(buttons, textvariable=target_var, state="readonly", width=22,
                              values=["Auto (priority order)"])
    target_box.pack(side="left", padx=(10, 0))
    queue_button = ttk.Button(buttons, text="Put in queue for later")
    queue_button.pack(side="right")

    helper_line = ttk.Frame(controls)
    helper_caption = ttk.Label(helper_line, text="It may use:", style="Muted.TLabel")
    use_wiki = tk.BooleanVar(master=frame, value=True)
    wiki_check = ttk.Checkbutton(helper_line, text="Wikipedia & StackOverflow (.zim)", variable=use_wiki)
    use_consoles = tk.BooleanVar(master=frame, value=True)
    consoles_check = ttk.Checkbutton(helper_line, text="my consoles (runs instructions)", variable=use_consoles)
    use_modules = tk.BooleanVar(master=frame, value=True)
    modules_check = ttk.Checkbutton(helper_line, text="my modules (calculator, logic...)", variable=use_modules)
    helper_checks = (wiki_check, consoles_check, modules_check)

    def refresh_helpers():
        try:
            s = settings_now()
            if killswitch.is_engaged(s):
                frame.after(10_000, refresh_helpers)
                return
            choices = ["Auto (priority order)"] + list(config.ordered_server_names(s))
            target_box.configure(values=choices)
            if target_var.get() not in choices:
                target_var.set("Auto (priority order)")
            has_wiki = bool(wiki_ready(s) or zim_manager.discover_zims(s, include_gvfs=True))
            ready = {wiki_check: has_wiki, consoles_check: bool(console_ask.usable(s)),
                     modules_check: bool(modules.helpers(s))}
        except Exception:  # noqa: BLE001
            ready = dict.fromkeys(helper_checks, False)
        for check in helper_checks:
            check.pack_forget()
        helper_caption.pack_forget()
        helper_line.pack_forget()
        if any(ready.values()):
            helper_line.pack(anchor="w", pady=(8, 0))
            helper_caption.pack(side="left", padx=(0, 6))
            for check in helper_checks:
                if ready[check]:
                    check.pack(side="left", padx=(0, 12))
        frame.after(10_000, refresh_helpers)
    refresh_helpers()

    def wiki_wanted():
        return bool(wiki_check.winfo_manager()) and use_wiki.get()

    def consoles_wanted():
        return bool(consoles_check.winfo_manager()) and use_consoles.get()

    def modules_wanted():
        return bool(modules_check.winfo_manager()) and use_modules.get()

    status = tk.StringVar(master=frame, value="")
    ttk.Label(frame, textvariable=status, style="Muted.TLabel").grid(row=4, column=0, sticky="w")
    answer_box, answer = text_box(frame, colors, height=9, read_only=True)
    answer_box.grid(row=5, column=0, sticky="nsew", pady=(4, 0))
    bottom = ttk.Frame(frame)
    bottom.grid(row=6, column=0, sticky="ew", pady=(8, 0))
    frame.rowconfigure(2, weight=1)
    frame.rowconfigure(5, weight=3)
    results = queue.Queue()
    state = {"started": None, "doing": ""}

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
            slow = " (slow models, like a PS4, can take a few minutes: that's normal)" if waited >= 20 else ""
            doing = state["doing"]
            status.set(f"{doing or 'Thinking'}... {waited} seconds{slow}")
            frame.after(1000, tick)

    def ask(_event=None):
        text = text_of_question()
        if not text or state["started"] is not None:
            return "break"
        s = settings_now()
        if killswitch.is_engaged(s):
            status.set(f"■ KILLSWITCH ON — {killswitch.reason(s) or 'toggle OFF in top bar or Dashboard first'}")
            return "break"
        picked_srv = target_var.get().strip()
        target_srv = None if (not picked_srv or picked_srv == "Auto (priority order)") else picked_srv
        want_cross = bool(cross_check_var.get())
        if want_cross and not getattr(s, "servers", None):
            status.set("Cross-check needs at least 2 AI servers configured (add another on Connect / Models).")
            return "break"
        effort = think_setting(think.get())
        with_wiki, with_consoles, with_modules = wiki_wanted(), consoles_wanted(), modules_wanted()
        ask_button.state(["disabled"])
        state["started"], state["doing"] = time.monotonic(), ""
        set_text(answer, "")
        tick()

        def _chat_call(client, messages, **kw):
            if isinstance(client, pool_mod.ServerPool):
                return client.chat(messages, server=target_srv, cross_check=want_cross, **kw)
            if target_srv and target_srv != "main":
                raise LLMError(f"Target AI {target_srv!r} is not configured on this single-server client.")
            return client.chat(messages, **kw)

        def work():
            try:
                client = make_client(s)
                helpers = []
                if with_wiki:
                    wiki_reader = open_multi_wiki(s)
                    if wiki_reader is not None:
                        helpers.append(WikiHelper(wiki_reader, s.wiki_rounds))
                if with_consoles:
                    helpers.append(console_ask.ConsoleHelper(s))
                if with_modules:
                    helpers += modules.helpers(s)

                def who():
                    member = getattr(client, "last_server", None)
                    return member.label if member is not None else ""
                if not helpers:
                    answer_text, seconds = _chat_call(client, [{"role": "user", "content": text}],
                                                      reasoning_effort=effort)
                    results.put((answer_text, seconds, who()))
                    return

                def chat(messages, max_tokens):
                    state["doing"] = "Thinking"
                    return _chat_call(client, messages, max_tokens=max_tokens, reasoning_effort=effort)

                def using(word, label):
                    state["doing"] = (f"Looking up {label[:40]}" if word == "WIKI_LOOKUP"
                                      else f"Running {label.split()[0]} on your console" if word == "ORACLE_EXEC"
                                      else f"Using {word.lower()}: {label[:40]}")
                reply_tok = client.reply_tokens(None, None) if hasattr(client, "reply_tokens") else None
                budget = max(0, int((client.prompt_budget(reply_tok) - 24) * s.chars_per_token))
                answer_text, seconds, uses = ask_with_helpers(
                    chat, text, helpers, budget_chars=budget, on_use=using, clean=strip_thinking)
                notes = []
                looked, runs = uses.get("WIKI_LOOKUP", 0), uses.get("ORACLE_EXEC", 0)
                if looked:
                    notes.append(f"looked up {looked} article{'s' if looked > 1 else ''}")
                if runs:
                    notes.append(f"ran {runs} instruction{'s' if runs > 1 else ''} on your console")
                used = sum(n for w, n in uses.items() if w not in ("WIKI_LOOKUP", "ORACLE_EXEC"))
                if used:
                    notes.append(f"used your modules {used} time{'s' if used > 1 else ''}")
                if notes and answer_text:
                    answer_text += f"\n\n(It {' and '.join(notes)} while answering.)"
                results.put((answer_text, seconds, who()))
            except Exception as e:  # noqa: BLE001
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
            set_text(answer, f"No answer: {logs.mask(reason)}\n\nWhat to try: go to the Connect tab and press Find my AI "
                     "again. Or press Put in queue for later: it keeps trying by itself.")
        else:
            text, seconds, by = result
            set_text(answer, text)
            by = f" by {by}" if by else ""
            status.set(f"Answered{by} in {seconds:.0f} seconds. AI can be wrong: double-check anything important.")

    def put_in_queue():
        text = text_of_question()
        if not text:
            return
        spec = {"prompt": text, "name": text.splitlines()[0][:60], "cross_check": bool(cross_check_var.get())}
        picked_srv = target_var.get().strip()
        if picked_srv and picked_srv != "Auto (priority order)":
            spec["server"] = picked_srv
        effort = think_setting(think.get())
        if effort:
            spec["reasoning_effort"] = effort
        if wiki_wanted():
            spec["wiki"] = True
        if consoles_wanted():
            spec["consoles"] = True
        if modules_wanted():
            spec["modules"] = True
        try:
            job = job_queue.JobStore(settings_now().data_path).add("qa", spec)
        except (ValueError, OSError) as e:
            status.set(f"Not added: {e}")
            return
        where = f" ({picked_srv})" if spec.get("server") else ""
        status.set(f"Saved for later{where}. Its answer appears in the Jobs tab when it's done.")
        if on_queued:
            on_queued(job["id"])

    ask_button.configure(command=ask)
    queue_button.configure(command=put_in_queue)
    question.bind("<Control-Return>", ask)
    if sys.platform == "darwin":
        question.bind("<Command-Return>", ask)
    return outer


class WindowRunner:
    def __init__(self, settings_now, log):
        self.settings_now, self.log = settings_now, log
        self.thread, self.runner = None, None

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running():
            return "Already answering."
        s = self.settings_now()
        if killswitch.is_engaged(s):
            return f"Master Killswitch is ON ({killswitch.reason(s) or 'persistent'}) — queue start blocked."
        store = job_queue.JobStore(s.data_path)
        age = job_queue.lock_age(store)
        if age is not None and age < job_queue.stale_after(s):
            return "The list is already being answered somewhere else (a terminal or an agent): nothing to do."
        store.stop_file.unlink(missing_ok=True)
        self.runner = job_queue.Runner(s, make_client(s), store=store, log=self.log)

        def work():
            try:
                self.runner.run(once=False, idle_seconds=10)
            except Exception as e:  # noqa: BLE001
                self.log(f"The queue stopped: {type(e).__name__}: {logs.mask(e)}")
        self.thread = threading.Thread(target=work, daemon=True, name="garlic-queue-window-runner")
        self.thread.start()
        return "Answering the list in your chosen AI priority order. Keep this window open while it works."

    def stop(self):
        if not self.running():
            return "It wasn't answering."
        self.runner.store.stop_file.parent.mkdir(parents=True, exist_ok=True)
        self.runner.store.stop_file.write_text("stop")
        return "Pausing after the current answer is saved..."

    def close(self):
        if self.running():
            self.stop()
            self.thread.join(2)
        if self.runner and self.runner.lock:
            self.runner.lock.release()


STATUS_WORDS = {"queued": "Waiting", "held": "Held", "working": "Working on it", "answering": "Being answered",
                "done": "Done", "unsure": "Done (not sure)", "too large": "Too long to send", "failed": "Failed",
                "cancelled": "Cancelled", "cancelling": "Cancelling"}
KIND_WORDS = {"qa": "Question", "review": "Rewrite", "triage": "Log check", "cod3_oracle": "CoD3 Oracle"}


def build_jobs_tab(parent, settings_now, colors, runner_holder=None):
    import tkinter as tk
    from tkinter import ttk
    outer, root_frame = scroll_area(parent, colors, padding=14)
    jobs_nb = ttk.Notebook(root_frame)
    jobs_nb.pack(fill="both", expand=True)
    frame = ttk.Frame(jobs_nb, padding=8)
    oracle_tab = ttk.Frame(jobs_nb, padding=12)
    jobs_nb.add(frame, text="AI & General Queue")
    jobs_nb.add(oracle_tab, text="CoD3 & Console Oracle")

    server_var, runner_var, counts_var, stamp_var = (tk.StringVar(master=frame) for _ in range(4))
    filter_var = tk.StringVar(master=frame, value="all")

    # Row 1: status + primary start/pause/push controls (grid prevents overlap on narrow windows)
    top = ttk.Frame(frame)
    top.pack(fill="x", pady=(0, 4))
    top.columnconfigure(0, weight=1)
    top_left = ttk.Frame(top)
    top_left.grid(row=0, column=0, sticky="ew", padx=(0, 8))
    ttk.Label(top_left, textvariable=runner_var, style="Heading.TLabel").pack(anchor="w")
    ttk.Label(top_left, textvariable=counts_var, style="Muted.TLabel").pack(anchor="w")
    top_right = ttk.Frame(top)
    top_right.grid(row=0, column=1, sticky="e")
    run_button = ttk.Button(top_right, text="▶ Start Queue", style="Big.TButton")
    run_button.pack(side="left")
    push_button = ttk.Button(top_right, text="Push JSON...")
    push_button.pack(side="left", padx=(6, 0))
    auto_start = tk.BooleanVar(master=frame, value=True)
    ttk.Checkbutton(top_right, text="Auto-start", variable=auto_start).pack(side="left", padx=(8, 0))

    prog_row = ttk.Frame(frame)
    prog_row.pack(fill="x", pady=(0, 6))
    progress_var = tk.StringVar(master=frame, value="Idle — no active job")
    ttk.Label(prog_row, textvariable=progress_var, style="Muted.TLabel").pack(anchor="w")
    queue_pbar = ttk.Progressbar(prog_row, orient="horizontal", mode="determinate", maximum=100.0, value=0.0)
    queue_pbar.pack(fill="x", pady=(2, 0))

    # Row 2: dedicated status filter bar (own row so it never collides with buttons)
    filter_bar = ttk.Frame(frame)
    filter_bar.pack(fill="x", pady=(0, 4))
    ttk.Label(filter_bar, text="Show:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
    for fval, flbl in (("all", "All"), ("running", "▶ Running"), ("pending", "⏳ Pending"), ("done", "✓ Done"), ("failed", "✕ Failed")):
        ttk.Radiobutton(
            filter_bar,
            text=flbl,
            value=fval,
            variable=filter_var,
            command=lambda: _apply_filter_now(),
        ).pack(side="left", padx=(0, 8))

    # Row 3: dedicated full-width queue action bar (Cancel & Remove always first and visible)
    actions_row = ttk.Frame(frame)
    actions_row.pack(fill="x", pady=(0, 6))
    cancel_button = ttk.Button(actions_row, text="Cancel")
    cancel_button.pack(side="left")
    remove_button = ttk.Button(actions_row, text="Remove")
    remove_button.pack(side="left", padx=(4, 0))
    retry_button = ttk.Button(actions_row, text="Retry")
    retry_button.pack(side="left", padx=(4, 0))
    bump_button = ttk.Button(actions_row, text="▲ Top", width=6)
    bump_button.pack(side="left", padx=(12, 0))
    up_button = ttk.Button(actions_row, text="▲ Up", width=5)
    up_button.pack(side="left", padx=(3, 0))
    down_button = ttk.Button(actions_row, text="▼ Down", width=7)
    down_button.pack(side="left", padx=(3, 0))
    clear_done_button = ttk.Button(actions_row, text="Clear Done")
    clear_done_button.pack(side="left", padx=(12, 0))

    bottom = ttk.Frame(frame)
    bottom.pack(side="bottom", fill="x", pady=(6, 0))
    job_target_var = tk.StringVar(master=frame, value="Auto (priority order)")
    job_target_box = ttk.Combobox(bottom, textvariable=job_target_var, state="readonly", width=18,
                                  values=["Auto (priority order)"])
    switch_button = ttk.Button(bottom, text="Apply AI")
    panes = ttk.PanedWindow(frame, orient="vertical")
    panes.pack(fill="both", expand=True)
    cols = ("status", "kind", "added")
    box, tree = scrolled(panes, lambda p: ttk.Treeview(p, columns=cols, height=9, selectmode="browse"))
    tree.heading("#0", text="Job")
    tree.column("#0", width=400)
    for c, n, w in zip(cols, ("State", "Type", "Added"), (160, 100, 145)):
        tree.heading(c, text=n)
        tree.column(c, width=w, anchor="w")
    tree.tag_configure("running", foreground=LIGHT_COLORS["ok"])
    tree.tag_configure("pending", foreground=LIGHT_COLORS["warn"])
    tree.tag_configure("done", foreground=colors["muted"])
    tree.tag_configure("failed", foreground=LIGHT_COLORS["bad"])
    panes.add(box, weight=3)
    detail = ttk.Frame(panes)
    ttk.Label(detail, text="Selected Job Output (click any job above)", style="Muted.TLabel").pack(anchor="w", pady=(6, 2))
    result_box, result = text_box(detail, colors, height=7, read_only=True)
    result_box.pack(fill="both", expand=True)
    panes.add(detail, weight=2)
    ttk.Label(bottom, textvariable=stamp_var, style="Muted.TLabel").pack(side="left")
    state = {"reports": None, "busy": False, "shown": None, "jobs_sig": None, "shown_sig": None,
             "servers_sig": None, "refresh_pending": False, "job_updates": {}, "last_jobs": []}
    results = queue.Queue(maxsize=4)
    log_lines = queue.Queue(maxsize=250)

    def _push_log(msg):
        while log_lines.full():
            try:
                log_lines.get_nowait()
            except queue.Empty:
                break
        try:
            log_lines.put_nowait(msg)
        except queue.Full:
            pass

    runner = WindowRunner(settings_now, _push_log)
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

    def on_move(direction):
        job_id = chosen()
        if not job_id:
            stamp_var.set("Click a waiting job in the list first.")
            return
        try:
            store().move(job_id, direction)
        except (KeyError, ValueError, OSError) as e:
            stamp_var.set(f"Couldn't move job: {e}")
            return
        label = {"top": "Moved to the front", -1: "Moved up", 1: "Moved down"}.get(direction, "Moved")
        stamp_var.set(f"{label} in the queue.")
        refresh_now()

    def on_remove():
        job_id = chosen()
        if not job_id:
            stamp_var.set("Click a job in the list first.")
            return
        try:
            store().remove(job_id)
        except (KeyError, ValueError, OSError) as e:
            stamp_var.set(f"Couldn't remove job: {e}")
            return
        if state["shown"] == job_id:
            state["shown"] = None
            set_text(result, "")
        stamp_var.set("Removed from the queue.")
        refresh_now()

    def on_bump():
        on_move("top")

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
        stamp_var.set("It's waiting to be answered again." + ("" if runner.running() else " Press ▶ Start Queue."))
        refresh_now()

    def on_switch_ai():
        job_id = chosen()
        if not job_id:
            stamp_var.set("Click a waiting or failed job in the list first.")
            return
        picked = job_target_var.get().strip()
        try:
            store().set_target(job_id, server=None if picked == "Auto (priority order)" else picked)
        except (KeyError, ValueError, OSError) as e:
            stamp_var.set(f"Couldn't switch AI: {e}")
            return
        stamp_var.set(f"Switched target AI to {picked}.")
        refresh_now()

    def on_push_queue():
        from tkinter import filedialog
        app_root = Path(__file__).resolve().parent.parent
        initial = app_root / "examples" / "jobs"
        if not initial.is_dir():
            initial = app_root / "examples"
        picked_files = filedialog.askopenfilenames(
            parent=frame,
            title="Push job or queue JSON file(s)",
            initialdir=str(initial) if initial.is_dir() else str(app_root),
            filetypes=[("JSON job / queue files", "*.json"), ("All files", "*.*")],
        )
        if not picked_files:
            return
        picked_ai = job_target_var.get().strip()
        target_srv = None if picked_ai in ("", "Auto (priority order)") else picked_ai
        try:
            added = job_queue.push_queue_files(store(), picked_files, default_server=target_srv)
        except Exception as e:  # noqa: BLE001
            stamp_var.set(f"Couldn't push queue: {e}")
            return
        msg = f"Pushed {len(added)} job(s) into the queue."
        if auto_start.get() and not runner.running():
            start_msg = runner.start()
            msg = f"{msg} {start_msg}"
        stamp_var.set(msg)
        refresh_now()

    def _queue_cod3_oracle(name, *, suite, mode, pack="all", hours=8.0, start_now=True):
        s_now = settings_now()
        cfg_path = s_now.source if getattr(s_now, "source", "defaults") != "defaults" else None
        try:
            job = store().add(
                "cod3_oracle",
                {
                    "name": name,
                    "suite": suite,
                    "mode": mode,
                    "pack": pack,
                    "hours": hours,
                    "config_path": cfg_path,
                },
            )
        except Exception as e:  # noqa: BLE001
            msg = f"Couldn't queue CoD3 oracle job: {e}"
            stamp_var.set(msg)
            oracle_status_var.set(msg)
            return
        msg = f"Queued '{name}' ({job['id']})."
        if (start_now or auto_start.get()) and not runner.running():
            msg = f"{msg} {runner.start()}"
        stamp_var.set(msg)
        oracle_status_var.set(msg)
        state["shown"] = job["id"]
        refresh_now()

    # Dedicated CoD3 & Console Oracle sub-tab inside Jobs
    ttk.Label(oracle_tab, text="CoD3 & Console Hardware Oracle Jobs (No LLM)", style="Title.TLabel").pack(anchor="w")
    ttk.Label(
        oracle_tab,
        text="Start targeted PS3 / Xbox 360 verification packs or an 8-hour hands-off overnight soak. "
             "Jobs appear in 'AI & General Queue' where you can reorder, cancel, or remove them.",
        wraplength=680,
        justify="left",
    ).pack(anchor="w", pady=(4, 10))

    o_form = ttk.Frame(oracle_tab)
    o_form.pack(fill="x", pady=(0, 8))
    o_target_var = tk.StringVar(master=oracle_tab, value="Xbox 360 (x360)")
    o_pack_var = tk.StringVar(master=oracle_tab, value="All CoD3 Packs (cod3 / all)")
    o_targets = {
        "Xbox 360 (x360)": "x360",
        "PlayStation 3 (ps3)": "ps3",
        "Compare PS3 vs Xbox 360 (compare)": "compare",
        "Offline Pre-Check (offline)": "offline",
    }
    o_packs = {
        "All CoD3 Packs (cod3 / all)": ("cod3", "all", "Runs all 43 bit-exact CoD3 tests (32-bit CR0/carry, FPU/fsel, VMX128, D3D pack, memory/cache)."),
        "32-bit CR0 & Carry (cod3_32bit_cr_carry)": ("cod3", "cod3_32bit_cr_carry", "Verifies X360 32-bit MSR[SF]=0 CR0 & XER[CA] vs PS3 64-bit mode, plus sraw./srad. full-shift carry."),
        "FPU NaN & FPSCR (cod3_fpu_nan_fpscr)": ("cod3", "cod3_fpu_nan_fpscr", "Tests fsel NaN/-0.0 pick (0368), fctid/fctidz saturation (0353), fmadd FMA (0358), and FPSCR rounding (0360/0375)."),
        "VMX & VMX128 Shader (cod3_vmx_vmx128_shader)": ("cod3", "cod3_vmx_vmx128_shader", "Tests vmaxfp/vminfp/vcmpbfp. (0364), vmaddfp128 (0359), vmsum3fp128/4fp128, and estimate tables."),
        "D3D Vertex Packing (cod3_d3d_vertex_packing)": ("cod3", "cod3_d3d_vertex_packing", "Tests Xenos vpkd3d128 (D3DCOLOR, NORMSHORT2, FLOAT16_4), vupkd3d128 (DEC3N, type 2/6), and bone packs."),
        "Memory, Endian & Cache (cod3_mem_endian_cache)": ("cod3", "cod3_mem_endian_cache", "Tests lwbrx/lhbrx/stwbrx endian swap, dcbz/dcbz128 128B cache clear, lvlx128/lvrx128, and stvewx128 (0367)."),
        "GPU & Memory Suite (gpu_mem / all)": ("gpu_mem", "all", "Runs offline Xenos 32x32 tiling / RSX Morton-2D / DEC3N checks + all 15 GPU/Memory hardware cases."),
        "GPU Vertex & Texture Packing (gpu_mem / gpu_vertex_packing)": ("gpu_mem", "gpu_vertex_packing", "Focused GPU vertex/texture packing cases (vpkd3d128, vupkd3d128, vpkshss, vpkuwus, vupkhsh)."),
        "GPU Shader Math & Estimates (gpu_mem / gpu_shader_math)": ("gpu_mem", "gpu_shader_math", "Focused GPU shader ALU & estimate cases (vmsum4fp128, vmsum3fp128, vmaxfp, vcmpbfp, vexptefp, vrsqrtefp)."),
    }
    ttk.Label(o_form, text="Target:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
    ttk.Combobox(o_form, textvariable=o_target_var, state="readonly", values=list(o_targets.keys()), width=36).grid(row=0, column=1, sticky="w", pady=4)
    ttk.Label(o_form, text="Test Pack:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
    o_pack_box = ttk.Combobox(o_form, textvariable=o_pack_var, state="readonly", values=list(o_packs.keys()), width=52)
    o_pack_box.grid(row=1, column=1, sticky="w", pady=4)
    o_pack_desc = tk.StringVar(master=oracle_tab, value=o_packs[o_pack_var.get()][2])
    ttk.Label(oracle_tab, textvariable=o_pack_desc, style="Muted.TLabel", wraplength=680, justify="left").pack(anchor="w", pady=(0, 6))

    def _on_pack_changed(_event=None):
        entry = o_packs.get(o_pack_var.get())
        if entry:
            o_pack_desc.set(entry[2])

    o_pack_box.bind("<<ComboboxSelected>>", _on_pack_changed)

    o_btns = ttk.Frame(oracle_tab)
    o_btns.pack(fill="x", pady=(6, 8))

    def _start_selected_oracle():
        mode = o_targets.get(o_target_var.get(), "x360")
        suite, pk, _desc = o_packs.get(o_pack_var.get(), ("cod3", "all", ""))
        _queue_cod3_oracle(f"CoD3 Oracle — {mode.upper()} ({pk})", suite=suite, mode=mode, pack=pk, start_now=True)

    def _start_overnight_oracle():
        mode = o_targets.get(o_target_var.get(), "x360")
        if mode == "offline":
            mode = "x360"
        _queue_cod3_oracle(f"Overnight 8h — {mode.upper()} (GPU + CPU)", suite="cod3_overnight", mode=mode, hours=8.0, start_now=True)

    def _stop_overnight_oracle():
        s_now = settings_now()
        rep_dir = Path(s_now.data_path) / "reports"
        dirs = sorted(rep_dir.glob("overnight-cod3-*")) if rep_dir.is_dir() else []
        stopped = []
        for d in dirs:
            pf = d / "progress.json"
            if pf.is_file():
                try:
                    if json.loads(pf.read_text(encoding="utf-8")).get("stopped_by") == "running":
                        (d / "STOP").write_text("stop\n", encoding="utf-8")
                        stopped.append(d.name)
                except Exception:  # noqa: BLE001
                    pass
        if not stopped and dirs:
            (dirs[-1] / "STOP").write_text("stop\n", encoding="utf-8")
            stopped.append(dirs[-1].name)
        oracle_status_var.set(
            f"Requested graceful stop in: {', '.join(stopped)}" if stopped else "No active overnight run folder found."
        )

    ttk.Button(o_btns, text="Start Oracle Job", style="Big.TButton", command=_start_selected_oracle).pack(side="left")
    ttk.Button(o_btns, text="Start Overnight 8h", command=_start_overnight_oracle).pack(side="left", padx=(8, 0))
    ttk.Button(o_btns, text="Stop Overnight", command=_stop_overnight_oracle).pack(side="left", padx=(8, 0))

    oracle_status_var = tk.StringVar(master=oracle_tab, value="Pick a Target and Pack, then click Start Oracle Job or Start Overnight 8h.")
    ttk.Label(oracle_tab, textvariable=oracle_status_var, style="Muted.TLabel", wraplength=680, justify="left").pack(anchor="w", pady=(6, 2))
    oracle_pbar = ttk.Progressbar(oracle_tab, orient="horizontal", mode="determinate", maximum=100.0, value=0.0)
    oracle_pbar.pack(fill="x", pady=(2, 0))

    def on_clear_done():
        st_obj = store()
        done_ids = [j["id"] for j in st_obj.all() if j.get("status") in ("done", "cancelled")]
        if not done_ids:
            stamp_var.set("No completed or cancelled jobs to clear.")
            return
        removed = 0
        for jid in done_ids:
            try:
                st_obj.remove(jid)
                removed += 1
            except (KeyError, ValueError, OSError):
                pass
        if state["shown"] in done_ids:
            state["shown"] = None
            set_text(result, "")
        stamp_var.set(f"Cleared {removed} finished job(s).")
        refresh_now()

    def _job_bucket(status):
        if status in ("answering", "working"):
            return 0, "running", "▶ Running"
        if status == "queued":
            return 1, "pending", "⏳ Pending"
        if status in ("done", "unsure"):
            return 2, "done", "✓ Done" if status == "done" else "? Unsure"
        if status == "cancelled":
            return 3, "failed", "■ Cancelled"
        return 3, "failed", "✕ Failed"

    def _render_job_tree(jobs_list):
        flt = filter_var.get()
        ordered = sorted(jobs_list, key=lambda r: (_job_bucket(r[2])[0], -r[5]))
        picked = chosen()
        tree.delete(*tree.get_children())
        for job_id, kind, status, calls, name, prio, srv, cc, _upd, ost, pct in ordered:
            _ord, bkt, prefix = _job_bucket(status)
            if flt != "all" and bkt != flt:
                continue
            added = f"{job_id[:4]}-{job_id[4:6]}-{job_id[6:8]} {job_id[9:11]}:{job_id[11:13]}"
            label = f"★ {name or job_id}" if prio > 0 else (name or job_id)
            st_word = f"▶ {ost}" if (ost and bkt == "running") else (ost if ost else prefix)
            if srv:
                st_word += f" [{srv}]"
            if cc:
                st_word += " [x2]"
            tree.insert("", "end", iid=job_id, text=label, tags=(bkt,),
                        values=(st_word, KIND_WORDS.get(kind, kind), added))
        if picked and tree.exists(picked):
            tree.selection_set(picked)

    def _apply_filter_now():
        state["jobs_sig"] = None
        _render_job_tree(state.get("last_jobs") or [])

    run_button.configure(command=on_run)
    push_button.configure(command=on_push_queue)
    bump_button.configure(command=on_bump)
    up_button.configure(command=lambda: on_move(-1))
    down_button.configure(command=lambda: on_move(1))
    cancel_button.configure(command=on_cancel)
    remove_button.configure(command=on_remove)
    retry_button.configure(command=on_retry)
    clear_done_button.configure(command=on_clear_done)
    switch_button.configure(command=on_switch_ai)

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
    more = ttk.Menubutton(bottom, text="More \u25be")
    more_menu = tk.Menu(more, tearoff=False)
    more_menu.add_command(label="Open the logs folder", command=open_logs)
    more_menu.add_command(label="Make a debug report (to share when something's wrong)", command=debug_report)
    more["menu"] = more_menu
    more.pack(side="right", padx=(0, 6))
    switch_button.pack(side="right", padx=(4, 10))
    job_target_box.pack(side="right")
    ttk.Label(bottom, text="AI:").pack(side="right", padx=(8, 4))
    tree.bind("<<TreeviewSelect>>", show_selected)
    tree.bind("<Double-1>", lambda _e: open_report())

    def _schedule_refresh():
        if not state["refresh_pending"] and not state["busy"]:
            state["refresh_pending"] = True
            frame.after(300, refresh_now)

    def refresh_now():
        state["refresh_pending"] = False
        if not state["busy"]:
            state["busy"] = True
            s = settings_now()

            def work():
                try:
                    data = jobs_snapshot(s)
                except Exception as e:  # noqa: BLE001
                    data = e
                while results.full():
                    try:
                        results.get_nowait()
                    except queue.Empty:
                        break
                try:
                    results.put_nowait(data)
                except queue.Full:
                    pass
            threading.Thread(target=work, daemon=True).start()

    def refresh():
        refresh_now()
        frame.after(REFRESH_MS, refresh)

    def poll():
        got_log = False
        while True:
            try:
                line = log_lines.get_nowait()
            except queue.Empty:
                break
            stamp_var.set(logs.mask(str(line))[-160:])
            got_log = True
        if got_log:
            _schedule_refresh()
        s_poll = settings_now()
        ks_global_on = killswitch.is_engaged(s_poll)
        ks_consoles_on = killswitch.engaged_consoles(s_poll)
        run_label = "■ Pause Queue" if runner.running() else "▶ Start Queue"
        if str(run_button.cget("text")) != run_label:
            run_button.configure(text=run_label)
        run_button.state(["disabled"] if (ks_global_on and not runner.running()) else ["!disabled"])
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
            if ks_global_on:
                runner_txt = f"■ KILLSWITCH ON ({killswitch.reason(s_poll) or 'persistent'}) — queue halted"
            else:
                runner_txt = "Running queue now (press ■ Pause Queue to stop)" if runner.running() else data["runner"]
                if ks_consoles_on:
                    runner_txt += f" · Halted consoles: {', '.join(c.upper() for c in ks_consoles_on)}"
            if runner_var.get() != runner_txt:
                runner_var.set(runner_txt)
            if counts_var.get() != data["counts"]:
                counts_var.set(data["counts"])
            srv_choices = data.get("servers_list") or ["Auto (priority order)"]
            if srv_choices != state["servers_sig"]:
                state["servers_sig"] = list(srv_choices)
                job_target_box.configure(values=srv_choices)
                if job_target_var.get() not in srv_choices:
                    job_target_var.set("Auto (priority order)")
            state["reports"] = data["reports"]
            state["last_jobs"] = list(data["jobs"])
            rows_sig = (filter_var.get(), [(jid, kind, st, calls, name, prio, srv, cc, ost, round(pct, 1))
                        for jid, kind, st, calls, name, prio, srv, cc, _upd, ost, pct in data["jobs"]])
            if rows_sig != state["jobs_sig"]:
                state["jobs_sig"] = rows_sig
                _render_job_tree(data["jobs"])
            updates = {jid: (st, calls, srv, upd, ost, round(pct, 1))
                       for jid, _k, st, calls, _n, _p, srv, _cc, upd, ost, pct in data["jobs"]}
            active_rows = [
                (name or jid, ost or STATUS_WORDS.get(st, st), pct)
                for jid, _k, st, _c, name, _p, _s, _cc, _u, ost, pct in data["jobs"]
                if st in ("answering", "working")
            ]
            if active_rows:
                avg_pct = sum(p for _, _, p in active_rows) / len(active_rows)
                queue_pbar.configure(value=min(100.0, max(0.0, avg_pct)))
                summary_active = "  |  ".join(f"{nm} ({st})" for nm, st, _ in active_rows[:2])
                if len(active_rows) > 2:
                    summary_active += f" (+{len(active_rows) - 2} more)"
                progress_var.set(f"Working on ({avg_pct:.0f}%): {summary_active}")
            elif data["jobs"] and all(r[2] in ("done", "unsure", "cancelled", "failed") for r in data["jobs"]):
                queue_pbar.configure(value=100.0)
                progress_var.set("All listed jobs finished (100%).")
            elif ks_global_on:
                queue_pbar.configure(value=0.0)
                progress_var.set("■ Killswitch ON — toggle OFF in the Top Bar or Dashboard to run queued jobs.")
            else:
                queue_pbar.configure(value=0.0)
                progress_var.set("Idle — press ▶ Start Queue to run queued jobs.")
            if state["shown"] and tree.exists(state["shown"]):
                info = updates.get(state["shown"])
                live_tick = data["time"] if (info and info[0] in ("answering", "working")) else None
                cur_sig = (state["shown"], info, live_tick)
                if cur_sig != state["shown_sig"]:
                    state["shown_sig"] = cur_sig
                    new_txt = job_result_text(store(), state["shown"])
                    if result.get("1.0", "end-1c") != new_txt:
                        set_text(result, new_txt)
            oracle_rows = [
                (name or jid, ost or STATUS_WORDS.get(st, st), pct)
                for jid, kind, st, _c, name, _p, _s, _cc, _u, ost, pct in data["jobs"]
                if kind == "cod3_oracle"
            ]
            if oracle_rows:
                active_o = [(nm, st, pct) for nm, st, pct in oracle_rows if st.startswith(("Running", "Paused"))]
                if active_o:
                    o_pct = sum(p for _, _, p in active_o) / len(active_o)
                    oracle_pbar.configure(value=min(100.0, max(0.0, o_pct)))
                    oracle_status_var.set("Active: " + "  |  ".join(f"{nm}: {st}" for nm, st, _ in active_o))
                else:
                    nm, st, pct = oracle_rows[-1]
                    oracle_pbar.configure(value=min(100.0, max(0.0, pct)))
                    oracle_status_var.set(f"Latest: {nm} — {st} ({pct:.0f}%)")
            if not stamp_var.get() or stamp_var.get().startswith("Updated"):
                stamp_var.set(f"Updated {data['time']}; refreshes every {REFRESH_MS // 1000} s.")
        frame.after(200, poll)

    def select_job(job_id, auto=False):
        state["shown"] = job_id
        if auto and auto_start.get() and not runner.running():
            stamp_var.set(runner.start())
        refresh_now()

    outer.select_job = select_job
    refresh()
    poll()
    return outer


CONSOLES_TAB = "Consoles"
GUIDE_TAB = "Guide"
MODELS_TAB = "Models"
SCHEDULES_TAB = "Schedules"
GUIDE_FILE = Path(__file__).resolve().parent.parent / "GUIDE.txt"


def guide_text(path=None):
    path = path or GUIDE_FILE
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return f"The guide file isn't there ({path}). Get a complete copy of garlic-queue: it comes with GUIDE.txt."


def build_guide_tab(parent, colors, settings_now=None, settings_file=None):
    import tkinter as tk
    from tkinter import ttk
    frame = ttk.Frame(parent, padding=14)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(2, weight=1)
    ttk.Label(frame, text="How to use garlic-queue, step by step", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    row = ttk.Frame(frame)
    row.grid(row=1, column=0, sticky="ew", pady=(6, 8))
    ttk.Label(row, text="This is GUIDE.txt in the garlic-queue folder (garlic-queue guide prints it). Copy it into "
              "your model's chat and it can walk you through anything here.", wraplength=620,
              justify="left").pack(side="left", fill="x", expand=True)
    box, text = text_box(frame, colors, height=24, read_only=True)
    text.configure(font="TkFixedFont", wrap="word")
    box.grid(row=2, column=0, sticky="nsew")
    set_text(text, guide_text())
    copied = tk.StringVar(value="")

    def copy_all():
        frame.clipboard_clear()
        frame.clipboard_append(guide_text())
        copied.set("Copied.")

    def show_locations():
        from . import keys as key_mod
        s = settings_now() if settings_now else config.Settings()
        home = config.app_home() or Path(__file__).resolve().parent.parent
        lines = [
            "=== WHERE EVERYTHING LIVES ON THIS COMPUTER ===",
            "",
            f"App folder        : {home}",
            f"Settings file     : {settings_file or config.user_config_path()}",
            f"Data & jobs       : {s.data_path}",
            f"Logs folder       : {logs.folder() or (s.data_path / 'logs')}",
            f"Private keys      : {key_mod.keys_folder()} (outside app folder, never shared)",
            f"Offline Wikipedia : {s.wiki_path or '(not set — pick one on the Connect tab)'}",
            f"Console oracle    : {s.oracle_path or '(not bundled)'}",
            f"Custom panels     : {panels_path()}",
            f"Custom modules    : {modules.modules_path()}",
            "",
            "Press 'Show full guide' to return to GUIDE.txt.",
        ]
        set_text(text, "\n".join(lines))
        copied.set("Showing where everything lives.")

    def show_guide_again():
        set_text(text, guide_text())
        copied.set("")

    buttons = ttk.Frame(frame)
    buttons.grid(row=3, column=0, sticky="w", pady=(8, 0))
    ttk.Button(buttons, text="Copy the whole guide", command=copy_all).pack(side="left")
    ttk.Button(buttons, text="Open GUIDE.txt", command=lambda: open_file(GUIDE_FILE)).pack(side="left", padx=(8, 0))
    ttk.Button(buttons, text="Where everything lives", command=show_locations).pack(side="left", padx=(8, 0))
    ttk.Button(buttons, text="Show full guide", command=show_guide_again).pack(side="left", padx=(8, 0))
    ttk.Label(buttons, textvariable=copied).pack(side="left", padx=(8, 0))
    return frame


def build_panel_tab(parent, build, problem, colors):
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
    enable_hidpi()
    try:
        import tkinter as tk
        from tkinter import filedialog, ttk
    except ImportError:
        print("The window needs Tkinter, which this Python doesn't have.\n"
              "  Debian/Ubuntu: sudo apt install python3-tk\n"
              "  Fedora:        sudo dnf install python3-tkinter\n"
              "  macOS (brew):  brew install python-tk\n"
              "Or set up from the terminal: garlic-queue connect")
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
        print("The window can't open here (no screen). Use garlic-queue connect or garlic-queue init instead.")
        return 1
    root.title("garlic-queue")
    if logs.folder() is None:
        logs.setup(current)
    window_log = logs.get("window")
    window_log.info("window opened")

    def window_error(kind, value, tb):
        window_log.error("window error", exc_info=(kind, value, tb))
        try:
            say(f"Something went wrong inside the window ({kind.__name__}: {logs.mask(value)}). The details are in "
                f"the log: {logs.folder()}.")
        except Exception:  # noqa: BLE001
            pass
    root.report_callback_exception = window_error
    colors = THEMES.get(theme, THEMES["dark"])
    apply_theme(root, ttk, colors)
    fit_to_screen(root)
    results = queue.Queue()

    bar_colors = {"ok": LIGHT_COLORS["ok"], "warn": LIGHT_COLORS["warn"], "bad": LIGHT_COLORS["bad"],
                  "wait": colors["muted"], "idle": colors["muted"]}
    bar = tk.Frame(root, background=colors["panel"], highlightthickness=0)
    bar.pack(fill="x")

    # Compact persistent Fleet Count + MASTER KILLSWITCH strip
    ks_strip = tk.Frame(bar, background=colors["bg"], highlightthickness=1, highlightbackground=colors["border"])
    ks_strip.pack(fill="x", padx=12, pady=(6, 0))
    fleet_badge_lbl = tk.Label(
        ks_strip,
        text="· [IDLE]  Fleet starting...",
        font=("TkFixedFont", 9, "bold"),
        background=colors["bg"],
        foreground=colors["fg"],
        anchor="w",
        padx=8,
        pady=4,
        cursor="hand2",
    )
    fleet_badge_lbl.pack(side="left", fill="x", expand=True)
    fleet_badge_lbl.bind("<Button-1>", lambda _e: show_tab(dashboard_tab.DASHBOARD_TAB))

    def _strip_toggle_killswitch():
        from tkinter import messagebox
        from . import handoff_workflow
        s = settings_for_jobs()
        if killswitch.is_engaged(s):
            extra = [w.stop_file for w in handoff_workflow.list_workflows(s, probe_subprocesses=False) if w.stop_file]
            st = killswitch.clear(s, extra_stop_files=extra)
            if st.get("engaged"):
                messagebox.showwarning(
                    "Killswitch Env Var Set",
                    f"Sentinel files cleared, but environment variable lock remains:\n{st.get('reason')}",
                    parent=root,
                )
            refresh_fleet_strip()
            getattr(dash_tab, "refresh_now", lambda: None)()
            check_now()
            return
        if not messagebox.askyesno(
            "Turn ON Persistent Killswitch",
            "Stop ALL background processes, HTTP/FTP transfers, AI queries, and console jobs, "
            "release RAM, and keep the Killswitch ON across restarts?",
            parent=root,
        ):
            return
        for r in runners:
            try:
                r.stop()
            except Exception:  # noqa: BLE001
                pass
        handoff_workflow.engage_killswitch_and_stop_all(
            s, why="User toggled Top Bar Killswitch ON", async_stop_scripts=True
        )
        while not checks.empty():
            try:
                checks.get_nowait()
            except queue.Empty:
                break
        refresh_fleet_strip()
        getattr(dash_tab, "refresh_now", lambda: None)()
        check_now()

    ks_toggle_btn = tk.Button(
        ks_strip,
        text="■ KILLSWITCH: OFF",
        background="#b91c1c",
        foreground="#ffffff",
        activebackground="#dc2626",
        activeforeground="#ffffff",
        font=("TkDefaultFont", 9, "bold"),
        padx=10,
        pady=2,
        relief="flat",
        cursor="hand2",
        command=_strip_toggle_killswitch,
    )
    ks_toggle_btn.pack(side="right", padx=(4, 6), pady=3)

    helper_grid = tk.Frame(bar, background=colors["panel"])
    helper_grid.pack(fill="x", padx=12, pady=(5, 6))
    helper_grid.columnconfigure(2, weight=1)
    helper_rows = {}
    helped_total = tk.Label(bar, text="", background=colors["panel"], foreground=LIGHT_COLORS["ok"],
                            font=("TkDefaultFont", 10, "bold"), anchor="w")

    strip_expanded = [False]
    strip_toggle_btn = ttk.Button(ks_strip, text="Show all rows", width=13)

    def _toggle_strip():
        strip_expanded[0] = not strip_expanded[0]
        _relayout_helpers()

    strip_toggle_btn.configure(command=_toggle_strip)

    def _relayout_helpers():
        total_rows = len(helper_rows)
        limit = total_rows if strip_expanded[0] else 6
        if total_rows > 6:
            strip_toggle_btn.configure(text="Collapse rows" if strip_expanded[0] else f"Show all ({total_rows})")
            if not strip_toggle_btn.winfo_manager():
                strip_toggle_btn.pack(side="right", padx=(4, 0), pady=3)
        elif strip_toggle_btn.winfo_manager():
            strip_toggle_btn.pack_forget()
        for r_idx, widgets in enumerate(helper_rows.values()):
            d_w, t_w, w_w = widgets
            if r_idx < limit:
                d_w.grid(row=r_idx, column=0, sticky="w")
                t_w.grid(row=r_idx, column=1, sticky="w", padx=(4, 14))
                w_w.grid(row=r_idx, column=2, sticky="ew")
            else:
                d_w.grid_remove()
                t_w.grid_remove()
                w_w.grid_remove()

    def helper_row(key, name, tab_name):
        if key in helper_rows:
            helper_rows[key][1].configure(text=name)
            return
        dot = tk.Label(helper_grid, text="· [IDLE]", width=10, font=("TkFixedFont", 9, "bold"),
                       background=colors["panel"], foreground=bar_colors["wait"], anchor="w")
        title = tk.Label(helper_grid, text=name, font=("TkDefaultFont", 10, "bold"), background=colors["panel"],
                         foreground=colors["fg"], anchor="w")
        words = tk.Label(helper_grid, text="checking...", background=colors["panel"], foreground=colors["fg"],
                         anchor="w", justify="left", wraplength=600)
        follow_width(words, margin=210)
        for w in (dot, title, words):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _e, t=tab_name: (show_tab(t), check_now()))
        helper_rows[key] = (dot, title, words)
        _relayout_helpers()

    helper_states = {}

    def _badge_for(level, text):
        try:
            if killswitch.is_engaged(settings_for_jobs()):
                return fleet.symbol_for("kill")
        except Exception:  # noqa: BLE001
            pass
        low = str(text or "").lower()
        if "killswitch" in low:
            st = "kill"
        elif "slowing" in low or "holding back" in low or "cooling" in low or "fan-grace" in low:
            st = "cooling"
        elif "low ram" in low or "ram-low" in low:
            st = "ram-low"
        elif level == "ok":
            st = "busy" if ("busy" in low or "answering" in low or "working" in low) else "online"
        elif level == "warn":
            st = "warn"
        elif level == "bad":
            st = "offline"
        else:
            st = "idle"
        return fleet.symbol_for(st)

    def set_helper(key, level, text):
        helper_states[key] = (level, text)
        if key in helper_rows:
            dot, _, words = helper_rows[key]
            badge, blvl, _ = _badge_for(level, text)
            dot.configure(text=badge, foreground=bar_colors.get(blvl, bar_colors.get(level, bar_colors["wait"])))
            words.configure(text=text)

    def forget_helper(key):
        for w in helper_rows.pop(key, ()):
            w.destroy()
        _relayout_helpers()

    helper_row("main", current.server_name or "Model", SETUP_TAB)
    console_state = {"ps3": "checking", "x360": "checking"}
    XBOX_PLANNED = "planned: its own instruction oracle isn't ready yet; its x87 math runs on this PC (x87_eval)"

    def console_rows():
        for which, name in (("ps3", "PS3"), ("x360", "Xbox 360"), ("xbox", "Original Xbox")):
            helper_row(which, name, CONSOLES_TAB)
        try:
            s_cur = current
            for cid, entry in consoles.all_consoles(s_cur).items():
                if cid not in ("ps3", "x360"):
                    helper_row(f"console:{cid}", entry.get("label") or cid, CONSOLES_TAB)
                    set_helper(f"console:{cid}", "idle", f"{entry.get('type', cid)} @ {entry.get('url') or 'unset'}")
        except Exception:  # noqa: BLE001
            pass
        set_helper("xbox", "idle", XBOX_PLANNED)
    console_rows()

    def show_console(which, status):
        console_state[which] = status.get("state") or "checking"
        refresh_console_line(which)

    def refresh_console_line(which):
        level, short = consoles.light(console_state.get(which, "checking"))
        row_key = which if which in helper_rows else f"console:{which}"
        if row_key not in helper_rows and which not in ("ps3", "x360", "xbox"):
            try:
                u = consoles.ConsoleFleet(settings_for_jobs()).get(which)
                helper_row(row_key, u.label if u else which, CONSOLES_TAB)
            except Exception:  # noqa: BLE001
                pass
        try:
            usage = console_use.load(settings_for_jobs().data_path)
            c = usage.get(which) or {"calls": 0, "instructions": 0}
            used = (f"helped {console_use.helped(c):,} times, {c['instructions']:,} instructions run"
                    if c["calls"] else "not used yet")
        except Exception:  # noqa: BLE001
            used = ""
        if console_state.get(which) in ("unset", "unused") and used == "not used yet":
            used = ""
        set_helper(row_key, level, f"{short} · {used}" if used else short)

    def refresh_fleet_strip():
        try:
            s = settings_for_jobs()
            ks = killswitch.status(s)
            all_srv = [k for k in helper_states if k == "main" or k.startswith("server:")]
            online_srv = sum(1 for k in all_srv if helper_states.get(k, ("", ""))[0] == "ok")
            total_srv = max(len(all_srv), len(config.ordered_server_names(s)))
            con_all = consoles.all_consoles(s)
            online_con = sum(1 for k, v in console_state.items() if v in ("online", "busy"))
            total_con = max(len(con_all), sum(1 for k in ("ps3", "x360") if console_state.get(k) not in ("unset", "unused")))
            conflicts = consoles.detect_conflicts(s)
            indiv_ks = killswitch.engaged_consoles(s)
            indiv_tag = f" · Halted: {', '.join(c.upper() for c in indiv_ks)}" if indiv_ks else ""
            if ks["engaged"]:
                fleet_badge_lbl.configure(
                    text=f"■ [KILL] KILLSWITCH ON (PERSISTENT: {ks['reason'] or 'stop flag'}) — background processes & transfers halted{indiv_tag}",
                    foreground=bar_colors["bad"],
                )
                ks_strip.configure(highlightbackground=bar_colors["bad"])
                ks_toggle_btn.configure(
                    text="▶ KILLSWITCH: ON (Resume)",
                    background="#15803d",
                    activebackground="#16a34a",
                )
            elif conflicts or indiv_ks:
                warn_bits = []
                if conflicts:
                    warn_bits.append(f"{len(conflicts)} oracle conflict(s)")
                if indiv_ks:
                    warn_bits.append(f"Halted: {', '.join(c.upper() for c in indiv_ks)}")
                fleet_badge_lbl.configure(
                    text=f"▲ [WARN] AI online: {online_srv}/{total_srv} · Consoles online: {online_con}/{total_con} · {' · '.join(warn_bits)}",
                    foreground=bar_colors["warn"],
                )
                ks_strip.configure(highlightbackground=bar_colors["warn"])
                ks_toggle_btn.configure(
                    text="■ KILLSWITCH: OFF",
                    background="#b91c1c",
                    activebackground="#dc2626",
                )
            else:
                state_key = "online" if (online_srv or online_con) else "idle"
                badge, lvl, _ = fleet.symbol_for(state_key)
                fleet_badge_lbl.configure(
                    text=f"{badge}  AI online: {online_srv}/{total_srv} · Consoles online: {online_con}/{total_con} · Open Dashboard",
                    foreground=bar_colors.get(lvl, colors["fg"]),
                )
                ks_strip.configure(highlightbackground=colors["border"])
                ks_toggle_btn.configure(
                    text="■ KILLSWITCH: OFF",
                    background="#b91c1c",
                    activebackground="#dc2626",
                )
        except Exception:  # noqa: BLE001
            pass

    trim_counter = [0]

    def refresh_counts():
        trim_counter[0] += 1
        for which in console_state:
            refresh_console_line(which)
        refresh_fleet_strip()
        try:
            total = console_use.total_line(settings_for_jobs().data_path)
        except Exception:  # noqa: BLE001
            total = ""
        if total:
            helped_total.configure(text="✔ " + total)
            helped_total.pack(fill="x", padx=12, pady=(0, 6))
        else:
            helped_total.pack_forget()
        if trim_counter[0] % 15 == 0:
            _trim_process_memory()
        root.after(4000, refresh_counts)

    checks = queue.Queue()
    check_state = {"busy": False, "last": None}

    def show_connection(state, line):
        check_state["last"] = state
        set_helper("main", state, line)
        if state == "ok":
            status_card.configure(text="✔ " + line, foreground=bar_colors["ok"])
        else:
            status_card.configure(text="✖ " + line, foreground=bar_colors[state])

    def show_servers(rows):
        wanted = {key for key, *_ in rows if key != "main"}
        for key in [k for k in helper_rows if k.startswith("server:") and k not in wanted]:
            forget_helper(key)
        for key, name, level, words in rows:
            if key == "main":
                if check_state["last"] == "ok" and words:
                    dot, _, label_w = helper_rows["main"]
                    label_w.configure(text=label_w.cget("text").split(" · ")[0] + " · " + words)
                    helper_states["main"] = ("ok", label_w.cget("text"))
                continue
            if key not in helper_rows:
                for which in ("ps3", "x360", "xbox"):
                    forget_helper(which)
                helper_row(key, name, MODELS_TAB)
                console_rows()
                for which in console_state:
                    refresh_console_line(which)
            set_helper(key, level, words)

    def server_rows(s):
        from . import server_use
        rows, planned = [], []
        for name, table in (s.planned_servers or {}).items():
            key_file = str(table.get("api_key_file") or "")
            paired = "" if not key_file else ("key found" if Path(s.resolved(key_file)).is_file()
                                              else "not paired yet (no key)")
            words = " · ".join(w for w in (table.get("model") or "planned", "not set up yet (enabled = false)",
                                           paired, "never asked") if w)
            planned.append((f"server:{name}", name, "idle", words))
        if not s.servers:
            return planned
        from .pool import ServerPool, thermal_words
        pool = ServerPool(s)
        counts = server_use.load(pool.folder)
        for rank, m in enumerate(pool.members, 1):
            used = server_use.short(counts.get(m.name))
            tag = f"#{rank}"
            if m.name == "main":
                rows.append(("main", m.title, "ok", " · ".join(w for w in (
                    tag, "answering a question now" if m.busy() else "", used) if w)))
                continue
            heat = ""
            if m.unpaired:
                level, state = "warn", f"{tag} · not paired: its key isn't here yet"
            elif not m.is_on():
                level, state = "bad", f"{tag} · off right now ({address_of(m.s)}); questions go to the others"
            else:
                heat = thermal_words(m.thermal())
                if m.cooling():
                    level, state, heat = "warn", f"{tag} · {m.s.model or 'connected'} · {heat}", ""
                elif m.busy():
                    level, state = "ok", f"{tag} · {m.s.model or 'connected'} · answering a question now"
                else:
                    level, state = "ok", f"{tag} · {m.s.model or 'connected'} · ready"
            rows.append((f"server:{m.name}", m.title, level, " · ".join(w for w in (state, heat, used) if w)))
        return rows + planned

    def check_now():
        if check_state["busy"]:
            return
        s, saved = settings_for_jobs(), target.is_file()
        if killswitch.is_engaged(s):
            show_connection("bad", "Killswitch ON (persistent) — background checks & HTTP paused")
            for which in console_state:
                console_state[which] = "kill"
                refresh_console_line(which)
            refresh_fleet_strip()
            return
        for which in console_state:
            if killswitch.is_console_engaged(s, which):
                console_state[which] = "kill"
                refresh_console_line(which)
            elif console_state[which] == "kill":
                console_state[which] = "checking"
                refresh_console_line(which)
        check_state["busy"] = True
        helper_row("main", s.server_name or "Model", SETUP_TAB)

        def work():
            try:
                checks.put(("main", connection_check(s, saved=saved)))
            except Exception as e:  # noqa: BLE001
                checks.put(("main", ("bad", f"Couldn't check the connection: {e}")))
            try:
                checks.put(("servers", server_rows(s)))
            except Exception as e:  # noqa: BLE001
                checks.put(("main", ("bad", f"The extra servers' settings have a problem: {e}")))
            checks.put(("done", None))
        threading.Thread(target=work, daemon=True).start()

    def poll_checks():
        while True:
            try:
                kind, value = checks.get_nowait()
            except queue.Empty:
                break
            if kind == "main":
                show_connection(*value)
            elif kind == "servers":
                show_servers(value)
            else:
                check_state["busy"] = False
        root.after(200, poll_checks)

    def check_every():
        check_now()
        root.after(15_000, check_every)

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True)
    setup_outer, frame = scroll_area(notebook, colors, padding=14)
    notebook.add(setup_outer, text=SETUP_TAB)
    frame.columnconfigure(0, weight=1)

    # --- Step 1: Baby-proof AI connection cards
    ttk.Label(frame, text="Your AI models", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    status_card = tk.Label(frame, text="Checking the connection...", font=("TkDefaultFont", 12, "bold"),
                           background=colors["panel"], foreground=colors["muted"], anchor="w", justify="left",
                           padx=12, pady=10, wraplength=640)
    status_card.grid(row=1, column=0, sticky="ew", pady=(6, 12))
    ttk.Label(frame, text="Pick the box that matches your setup (you only need one).",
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
    ttk.Label(ps4, text="PS4: open Garlic LLM and press L3 on the chat screen. Type the address shown at the top "
              "(like 192.168.1.20:8080), then press Connect.", wraplength=290, justify="left").pack(
              anchor="w", pady=(4, 6))
    typed = tk.StringVar(value="" if current.base_url.startswith("http://localhost") else
                         address_of(current) if target.is_file() else "")
    address_entry = ttk.Entry(ps4, textvariable=typed)
    address_entry.pack(fill="x")
    connect_button = ttk.Button(ps4, text="Connect", style="Big.TButton")
    connect_button.pack(anchor="w", pady=(8, 0))

    here = card(1, "Find my AI automatically")
    ttk.Label(here, text="Checks this computer (LM Studio, Ollama, llama.cpp) AND your home network automatically. "
              "No typing needed!", wraplength=290, justify="left").pack(anchor="w", pady=(4, 6))
    find_auto = ttk.Button(here, text="Find my AI", style="Big.TButton")
    find_auto.pack(anchor="w", pady=(8, 0))

    # --- Step 2: Baby-proof AI Priority Order & Offline Wikipedia Picker
    prio_card = tk.Frame(frame, background=colors["bg"], highlightthickness=1, highlightbackground=colors["border"])
    prio_card.grid(row=4, column=0, sticky="ew", pady=(12, 0))
    prio_inner = ttk.Frame(prio_card, padding=10)
    prio_inner.pack(fill="both", expand=True)
    ttk.Label(prio_inner, text="Which AI should answer first? (Priority order)", style="Heading.TLabel").pack(anchor="w")
    ttk.Label(prio_inner, text="Top of the list is #1 (used first). If #1 is busy, off, or cooling down, the next one takes over.",
              style="Muted.TLabel", wraplength=640, justify="left").pack(anchor="w", pady=(2, 6))
    prio_row = ttk.Frame(prio_inner)
    prio_row.pack(fill="x")
    prio_list = tk.Listbox(prio_row, height=4, background=colors["panel"], foreground=colors["fg"],
                           selectbackground=colors["select"], selectforeground=colors["fg"],
                           highlightthickness=1, highlightbackground=colors["border"], relief="flat")
    prio_list.pack(side="left", fill="x", expand=True)
    prio_btns = ttk.Frame(prio_row)
    prio_btns.pack(side="left", padx=(8, 0), anchor="n")
    prio_names = []

    def _server_display(name, s):
        if name == "main":
            title = s.server_name or "Main AI"
            return f"{title} ({address_of(s)})"
        tbl = (s.servers or {}).get(name) or {}
        model = tbl.get("model") or ""
        return f"{name}" + (f" ({model})" if model else "")

    def refresh_priority_list(select_idx=None):
        s = settings_for_jobs()
        prio_names[:] = config.ordered_server_names(s)
        prio_list.delete(0, "end")
        for idx, name in enumerate(prio_names, 1):
            badge = "#1 First choice" if idx == 1 else f"#{idx} Backup"
            prio_list.insert("end", f" {badge}  —  {_server_display(name, s)}")
        if select_idx is not None and 0 <= select_idx < len(prio_names):
            prio_list.selection_set(select_idx)

    def move_priority(delta):
        nonlocal current
        sel = prio_list.curselection()
        if not sel:
            result_line.set("Click an AI in the priority list first.")
            return
        i = sel[0]
        j = 0 if delta == "top" else i + delta
        if not (0 <= j < len(prio_names)) or i == j:
            return
        item = prio_names.pop(i)
        prio_names.insert(j, item)
        try:
            if not target.is_file():
                save_form(target, settings_for_jobs())
            config.set_value_in_file(target, "server_order", list(prio_names))
            current = config.load(str(target), environ={})
        except (OSError, ValueError, RuntimeError) as e:
            result_line.set(f"Couldn't save priority order: {e}")
            return
        refresh_priority_list(j)
        result_line.set(f"Priority saved! #1 is now {prio_names[0]}.")
        root.after(200, check_now)

    ttk.Button(prio_btns, text="★ Make #1", command=lambda: move_priority("top")).pack(fill="x", pady=(0, 4))
    ttk.Button(prio_btns, text="▲ Move up", command=lambda: move_priority(-1)).pack(fill="x", pady=(0, 4))
    ttk.Button(prio_btns, text="▼ Move down", command=lambda: move_priority(1)).pack(fill="x", pady=(0, 6))

    def _on_wizard_saved(sid):
        nonlocal current
        try:
            current = config.load(str(target), environ={})
        except Exception:  # noqa: BLE001
            pass
        refresh_priority_list()
        result_line.set(f"Saved AI server '{sid}'! Hardware limits & key settings updated.")
        root.after(200, check_now)
        refresh_fleet_strip()

    ttk.Button(
        prio_btns,
        text="+ Add AI / Local LLM...",
        command=lambda: gui_dialogs.open_add_ai_wizard(root, settings_for_jobs, target, colors, on_saved=_on_wizard_saved),
    ).pack(fill="x")

    # Offline Wikipedia / StackOverflow / SMB & Kiwix updates right on Connect
    wiki_row = ttk.Frame(frame)
    wiki_row.grid(row=5, column=0, sticky="ew", pady=(10, 0))

    def _wiki_status_label(s_obj):
        try:
            zims = zim_manager.discover_zims(s_obj, include_gvfs=True)
        except Exception:  # noqa: BLE001
            zims = []
        shared = "All LLMs" if getattr(s_obj, "auto_wiki_all_servers", True) else "Manual"
        if zims:
            names = ", ".join(z.filename for z in zims[:2])
            more = f" (+{len(zims) - 2})" if len(zims) > 2 else ""
            return f"Offline Knowledge ({shared}): {names}{more}"
        if getattr(s_obj, "wiki_zim", ""):
            return f"Offline Wikipedia ({shared}): {Path(s_obj.wiki_zim).name}"
        return "Offline Wikipedia / StackOverflow: not set (supports local, USB, SMB & Kiwix downloads)"

    wiki_status = tk.StringVar(value=_wiki_status_label(current))

    def _reload_wiki_status():
        nonlocal current
        try:
            if target.is_file():
                current = config.load(str(target), environ={})
        except Exception:  # noqa: BLE001
            pass
        wiki_status.set(_wiki_status_label(current))

    def pick_wiki_zim():
        nonlocal current
        chosen_file = filedialog.askopenfilename(
            title="Pick an offline Wikipedia (.zim) file",
            filetypes=[("Kiwix ZIM files", "*.zim *.zimaa"), ("All files", "*.*")],
        )
        if not chosen_file:
            return
        try:
            if not target.is_file():
                save_form(target, settings_for_jobs())
            config.set_value_in_file(target, "wiki_zim", chosen_file)
            current = config.load(str(target), environ={})
        except (OSError, ValueError, RuntimeError) as e:
            result_line.set(f"Couldn't save Wikipedia file: {e}")
            return
        wiki_status.set(_wiki_status_label(current))
        result_line.set("Offline Wikipedia ready! You can tick 'Wikipedia & StackOverflow' on the Ask tab.")

    ttk.Button(
        wiki_row,
        text="Wiki / SMB / Downloads...",
        command=lambda: gui_dialogs.open_zim_manager_dialog(
            root, settings_for_jobs, target, colors, on_changed=_reload_wiki_status
        ),
    ).pack(side="right", padx=(6, 0))
    ttk.Button(wiki_row, text="Pick .zim File...", command=pick_wiki_zim).pack(side="right", padx=(8, 0))
    ttk.Label(wiki_row, textvariable=wiki_status, style="Muted.TLabel", wraplength=420, justify="left").pack(
        side="left", fill="x", expand=True)

    result_line = tk.StringVar(value="")
    ttk.Label(frame, textvariable=result_line, style="Big.TLabel", wraplength=640, justify="left").grid(
        row=6, column=0, sticky="w", pady=(12, 0))

    # --- Advanced settings (hidden until asked for)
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
    ttk.Label(advanced, text="Key").grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)
    key_typed = tk.StringVar(value="")
    key_holder, _key_entry, key_ctrl = secret_ui.make_secret_field(advanced, key_typed, width=26)
    key_holder.grid(row=row, column=1, sticky="ew", pady=3)
    save_key_button = ttk.Button(advanced, text="Save key")
    save_key_button.grid(row=row, column=2, sticky="w", padx=(8, 0))
    row += 1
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

    say_lines = [0]

    def say(text):
        status.configure(state="normal")
        status.insert("end", text + "\n")
        say_lines[0] += str(text).count("\n") + 1
        if say_lines[0] > 500:
            status.delete("1.0", "101.0")
            say_lines[0] = max(0, say_lines[0] - 100)
        status.see("end")
        status.configure(state="disabled")

    say(f"Settings file: {target}")
    if config_problem:
        say(f"The current settings file has a problem: {config_problem}\nSaving from this window fixes the four "
            "settings shown; anything else must be fixed in the file.")
        result_line.set("Your settings file has a problem; pressing Connect or Find my AI writes a fresh one.")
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
            except Exception as e:  # noqa: BLE001
                results.put((done_text, e))
        for b in all_buttons:
            b.state(["disabled"])
        threading.Thread(target=runner, daemon=True).start()

    def poll():
        nonlocal current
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
                fields["model"][1].configure(values=list(result))
                if not fields["model"][0].get():
                    fields["model"][0].set(pick_model("", result))
                say("Models found: " + ", ".join(result[:12]) + (" ..." if len(result) > 12 else "")
                    + (f". Running now: {result.running}. Leave the model name empty to use whichever one is "
                       "running (naming the other makes the server switch models, which takes a while)."
                       if result.marks_loaded and result.running else ""))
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
                    current = config.load(str(target), environ={})
                except (OSError, ValueError) as e:
                    result_line.set(f"It works, but the settings couldn't be saved: {e}")
                else:
                    refresh_priority_list()
                    result_line.set(message + " Taking you to the Ask tab...")
                    show_connection("ok", message.split(" You can")[0].rstrip("."))
                    root.after(300, check_now)
                    root.after(1500, lambda: show_tab(ASK_TAB))
        root.after(150, poll)

    def on_connect(address):
        base = settings_or_say() or current
        result_line.set("Searching this PC and your home network for AI models..."
                        if not address else f"Trying {normalize_address(address)}...")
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
        nonlocal current
        s = settings_or_say()
        if not s:
            return
        try:
            save_form(target, s)
            current = config.load(str(target), environ={})
        except (OSError, ValueError) as e:
            say(f"Not saved: {e}")
            return
        refresh_priority_list()
        say(f"Saved to {target}.\n{next_steps()}")
        show_tab(ASK_TAB)
        root.after(300, check_now)

    def on_save_key():
        nonlocal current
        from . import keys
        typed_key, _ = key_typed.get(), key_typed.set("")
        try:
            if not target.is_file():
                save_form(target, form_to_settings(form(), base=current))
            path = keys.save(target, typed_key, "main")
            current = config.load(str(target), environ={})
        except (OSError, ValueError, RuntimeError) as e:
            say(f"Key not saved: {logs.mask(e)}")
            return
        finally:
            del typed_key
        key_line.set(key_status(current))
        say(f"Key saved in {path} (only your account can read it; it's not in the garlic-queue folder).")
        root.after(300, check_now)

    def settings_for_jobs():
        try:
            return form_to_settings(form(), base=current)
        except ValueError:
            return current

    def show_tab(title):
        low = title.lower()
        if low == "setup":
            title = SETUP_TAB
        elif low == "queue":
            title = JOBS_TAB
        for tab_id in notebook.tabs():
            if notebook.tab(tab_id, "text").lower() == title.lower():
                notebook.select(tab_id)
                return True
        return False

    refresh_priority_list()

    runners = []
    jobs_tab = build_jobs_tab(notebook, settings_for_jobs, colors, runner_holder=runners)

    def queued(job_id):
        jobs_tab.select_job(job_id, auto=True)
        show_tab(JOBS_TAB)

    def make_server_first(server_name):
        nonlocal current
        order = config.ordered_server_names(settings_for_jobs())
        if server_name not in order:
            return
        order.remove(server_name)
        order.insert(0, server_name)
        try:
            if not target.is_file():
                save_form(target, settings_for_jobs())
            config.set_value_in_file(target, "server_order", order)
            current = config.load(str(target), environ={})
        except (OSError, ValueError, RuntimeError) as e:
            result_line.set(f"Couldn't save priority order: {e}")
            return
        refresh_priority_list(0)
        result_line.set(f"Priority saved! #1 is now {order[0]}.")
        root.after(200, check_now)

    def select_tab_by_title(name):
        for tab_id in notebook.tabs():
            if notebook.tab(tab_id, "text") == name:
                notebook.select(tab_id)
                return

    dash_tab = dashboard_tab.build(
        notebook,
        settings_for_jobs,
        colors,
        runner_holder=runners,
        on_tab=select_tab_by_title,
        on_killswitch_change=lambda: (refresh_fleet_strip(), check_now()),
        on_start_queue=lambda: runners[0].start() if runners else "Open Jobs tab to start queue",
        on_console_status=show_console,
    )
    notebook.insert(0, dash_tab, text=dashboard_tab.DASHBOARD_TAB)
    notebook.add(build_ask_tab(notebook, settings_for_jobs, colors, on_queued=queued), text=ASK_TAB)
    notebook.add(jobs_tab, text=JOBS_TAB)
    from . import models_tab
    notebook.add(models_tab.build(
        notebook,
        settings_for_jobs,
        colors,
        state_of=helper_states.get,
        on_make_first=make_server_first,
        on_add_server=lambda: gui_dialogs.open_add_ai_wizard(
            root, settings_for_jobs, target, colors, on_saved=lambda _sid: getattr(dash_tab, "refresh_now", lambda: None)()
        ),
    ), text=MODELS_TAB)
    from . import schedules_tab
    notebook.add(schedules_tab.build(notebook, settings_for_jobs, colors, settings_file=target,
                                     state_of=helper_states.get), text=SCHEDULES_TAB)

    def servers_moved(names):
        nonlocal current
        try:
            fresh = config.load(str(target), environ={})
        except (OSError, ValueError, RuntimeError):
            return
        current = replace(current, servers=fresh.servers, planned_servers=fresh.planned_servers,
                          server_order=fresh.server_order)
        if "main" in names:
            fields["base_url"][0].set(fresh.base_url)
            typed.set(address_of(fresh))
        refresh_priority_list()
        root.after(300, check_now)

    all_panels = load_panels()
    ps4_panels = [p for p in all_panels if "garlic" in p[0].lower() or "ps4" in p[0].lower()]
    other_panels = [p for p in all_panels if p not in ps4_panels]

    from . import consoles_tab
    notebook.add(consoles_tab.build(notebook, settings_for_jobs, target, colors, on_status=show_console,
                                    on_servers_moved=servers_moved, ps4_panels=ps4_panels), text=CONSOLES_TAB)
    notebook.add(build_guide_tab(notebook, colors, settings_now=settings_for_jobs, settings_file=target), text=GUIDE_TAB)
    for title, build, problem in other_panels:
        notebook.add(build_panel_tab(notebook, build, problem, colors), text=title)
    wrap_labels(root)
    wanted = tab or (dashboard_tab.DASHBOARD_TAB if target.is_file() else SETUP_TAB)
    if not show_tab(wanted):
        missing_tab_msg = (f"There is no tab called {wanted!r}; the tabs are: "
                           + ", ".join(notebook.tab(t, "text") for t in notebook.tabs()))
        result_line.set(missing_tab_msg)
        say(missing_tab_msg)

    def on_close():
        for r in runners:
            r.close()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)

    preset_box.bind("<<ComboboxSelected>>", on_preset)
    find_button.configure(command=on_find)
    test_button.configure(command=on_test)
    save_button.configure(command=on_save)
    def _masked_save_key():
        key_ctrl["mask_now"]()
        on_save_key()

    save_key_button.configure(command=_masked_save_key)
    refresh_fleet_strip()
    root.after(150, poll)
    poll_checks()
    root.after(400, check_every)
    root.after(1500, refresh_counts)
    root.mainloop()
    return 0
