"""Log files, so problems can be found afterwards.

Everything garlic-queue does goes to `<data folder>/logs/` (in the portable folder: `data/logs/`):

- `garlic-queue.log`: every command, the queue runner, the agent tools (MCP), the window, each request to the model
  server (address, sizes, time, result; never the question or the answer unless debug is on) and every error with
  its full traceback.
- `console-oracle.log`: everything the Consoles tab's steps print (downloads, builds, installs, tests).

Each file is kept to 2 MB, with the 5 before it kept as .1 to .5, so old logs never fill the disk. Turn on debug
(more detail, and the log is also printed in the terminal) with `--debug`, `GARLIC_QUEUE_DEBUG=1` or
`log_level = "debug"` in the settings.

Keys and passwords never reach a log: every line passes a filter that replaces any known secret (the API key in
the variable named by api_key_env, the console keys, the webMAN password) with [hidden].
"""
import logging
import logging.handlers
import os
import platform
import sys
import threading
import time
from pathlib import Path

MAIN_LOG = "garlic-queue.log"
CONSOLE_LOG = "console-oracle.log"
MAX_BYTES = 2_000_000
BACKUPS = 5
FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

# Until setup() runs (garlic-queue used as a library), log lines go nowhere instead of to the screen.
logging.getLogger("garlic_queue").addHandler(logging.NullHandler())

_secrets = set()
_lock = threading.Lock()
_state = {"folder": None, "debug": False}


def add_secret(value):
    """Never write this value to a log (keys, passwords). Short values aren't masked: they'd blank out ordinary
    words."""
    if value and len(str(value)) >= 6:
        with _lock:
            _secrets.add(str(value))


def mask(text):
    text = str(text)
    with _lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, "[hidden]")
    return text


class _MaskSecrets(logging.Filter):
    def filter(self, record):
        record.msg = mask(record.getMessage())
        record.args = ()
        if record.exc_info and not record.exc_text:
            record.exc_text = mask(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = mask(record.exc_text)
        return True


def folder():
    return _state["folder"]


def debug_on(settings=None):
    if os.environ.get("GARLIC_QUEUE_DEBUG", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    return bool(settings is not None and getattr(settings, "log_level", "") == "debug")


def setup(settings, debug=False, to_terminal=None):
    """Starts logging into the settings' data folder. Safe to call again (it changes the folder or level).
    Returns the log folder, or None if it can't be written (logging then goes nowhere; nothing fails)."""
    debug = debug or debug_on(settings)
    root = logging.getLogger("garlic_queue")
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.propagate = False
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    add_secret(getattr(settings, "api_key", None))
    target = Path(settings.data_path) / "logs"
    try:
        target.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(target / MAIN_LOG, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                                       encoding="utf-8", delay=True)
    except OSError:
        target, handler = None, logging.NullHandler()
    handler.setFormatter(logging.Formatter(FORMAT))
    handler.addFilter(_MaskSecrets())
    root.addHandler(handler)
    if to_terminal if to_terminal is not None else debug:
        terminal = logging.StreamHandler(sys.stderr)    # stderr: stdout may carry answers or MCP messages
        terminal.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        terminal.addFilter(_MaskSecrets())
        root.addHandler(terminal)
    _state["folder"], _state["debug"] = target, debug
    # LOGS_SAFEGUARD_V1: rebind console_logger if setup() changed folder
    clog = logging.getLogger("garlic_queue_console")
    for ch in list(clog.handlers):
        clog.removeHandler(ch)
        ch.close()
    _catch_crashes()
    return target


def get(name):
    """A logger under garlic_queue (it writes nothing until setup() ran)."""
    return logging.getLogger("garlic_queue." + name)


def console_logger():
    """The console oracle's own log file (its builds print a lot), next to the main one."""
    log = logging.getLogger("garlic_queue_console")
    log.setLevel(logging.INFO)
    log.propagate = False
    if not log.handlers and _state["folder"]:
        handler = logging.handlers.RotatingFileHandler(_state["folder"] / CONSOLE_LOG, maxBytes=MAX_BYTES,
                                                       backupCount=BACKUPS, encoding="utf-8", delay=True)
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        handler.addFilter(_MaskSecrets())
        log.addHandler(handler)
    return log


def about():
    """One line on the program and the computer, for the start of each run."""
    from . import __version__
    return (f"garlic-queue {__version__}, Python {platform.python_version()}, {platform.system()} "
            f"{platform.release()} ({platform.machine()})")


def _catch_crashes():
    """Any crash, in the main program or a background thread, lands in the log with its traceback."""
    if getattr(sys, "_garlic_queue_hooks", False):
        return
    sys._garlic_queue_hooks = True
    previous_main, previous_thread = sys.excepthook, threading.excepthook

    def main_hook(kind, value, tb):
        if not issubclass(kind, KeyboardInterrupt):
            get("crash").critical("unexpected error", exc_info=(kind, value, tb))
        previous_main(kind, value, tb)

    def thread_hook(args):
        if args.exc_type is not SystemExit:
            get("crash").critical(f"unexpected error in thread {getattr(args.thread, 'name', '?')}",
                                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        previous_thread(args)
    sys.excepthook, threading.excepthook = main_hook, thread_hook


def tail(name=MAIN_LOG, lines=60):
    """The last lines of a log file, already masked when written."""
    if not _state["folder"]:
        return []
    path = _state["folder"] / name
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 256 * 1024))
            return f.read().decode("utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def write_report(sections):
    """A debug report to attach when asking for help: [(title, text)] plus the end of both logs. Everything in it
    is masked. Returns its path."""
    if not _state["folder"]:
        raise OSError("the log folder can't be written")
    path = _state["folder"] / time.strftime("debug-report-%Y%m%d-%H%M%S.txt")
    parts = [f"garlic-queue debug report, {time.strftime('%Y-%m-%d %H:%M:%S')}", about(), ""]
    for title, text in sections:
        parts += [f"===== {title}", mask(text), ""]
    for name in (MAIN_LOG, CONSOLE_LOG):
        parts += [f"===== last lines of {name}", *tail(name, 300), ""]
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    try:
        old_reports = sorted(_state["folder"].glob("debug-report-*.txt"))
        for stale in old_reports[:-10]:
            stale.unlink(missing_ok=True)
    except OSError:
        pass
    return path
