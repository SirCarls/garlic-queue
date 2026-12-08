"""The window's Schedules tab: hands-off jobs that write a status file (docs/JOB-STATUS.md), one panel each.

Owner 2026-12-08, about a nightly decompile job that sends work to the model servers by itself: "Make sure it's
included in the garlic-queue gui", "Any other details you think would help would be great." So each panel shows the
job's state, schedule, what it works on and with which server, its counts and pass rate (overall, per part of the work
and per day and server), the latest failures with their reasons, its ETA, queue, free disk space, when its summary
was last read and the summary itself, plus the servers' own health and heat from this window.

Owner, same day: "Make sure the garlic queue has a clear test builds button." and "Make robust rules for it." So a
job that names a `test_file` gets a big "Test build now" button: it asks the job for a test build by making that one
request file, and the job runs its own fixed, sandboxed test and reports back in its status (`test`).

Safety rules this file keeps (docs/JOB-STATUS.md, section 3, lists the job's half):
- It reads only the status file and the summary it names, and only inside the status file's folder.
- It writes or removes only two files the status names, in that folder: the stop file (Stop makes it, Start removes
  it) and the test request file (Test build now makes it, Withdraw removes it). Neither may be a link, the status
  file, the summary or each other, and the folder they're in must stay inside the status file's folder.
- A request file holds one fixed line and nothing the job may run; it's made only if it isn't there (never
  overwritten), and Withdraw removes only a file this window made (its first line says so).
- Test build now is off while the job is stopped or paused (the stop file wins), while a request waits or a test
  runs, while the status file isn't being updated (nobody would take the request), and for a minute after a press.
- Nothing in a status file is ever run, and the window starts no program for a job. The one program it starts is
  `crontab -l`, read-only, at most once a minute and only for a status that names `install.cron_marker`, to see
  whether the job's cron line is there; its output is never shown or kept.

Coordinator 2026-12-08, about the decomp scheduler parked until its cron line is installed: show "waiting for cron
install" with the exact install command, and count the job's load on the model servers. So a job may name its
install command (`install`), shown with a Copy button and never run, and the servers it uses (`load`); the panel
then shows what each of those servers is answering right now, for this job and for other programs, from the same
activity files the Models tab reads (every program sharing the slots folder writes them).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

REFRESH_MS = 5000
STATES = {"running": "ok", "idle": "ok", "waiting": "wait", "paused": "warn", "stopped": "warn", "error": "bad"}
NOT_UPDATING_MIN = 900          # seconds: never call a file stale sooner than this
SUMMARY_LINES = 60
RATE_DAYS = 7
FAILURES_SHOWN = 10
TEST_COOLDOWN = 60              # seconds between two presses of Test build now
TEST_NOT_TAKEN_MIN = 900        # seconds: a request no job took for this long (and 2x its every_seconds) is flagged
REQUEST_MARK = "test build requested from the garlic-queue window"
TEST_BUSY = ("queued", "running")
TEST_DONE = ("passed", "failed", "error", "refused", "cancelled")
INSTALL_WAITING = "waiting for cron install"
CRON_RECHECK = 60               # seconds a crontab answer is believed
CRON_TIMEOUT = 5                # seconds `crontab -l` may take
LOAD_SERVERS_SHOWN = 8


# ---------------------------------------------------------------- reading (no Tk: tested on their own)

def parse_time(text):
    """An ISO 8601 time as an aware datetime (UTC when it has no offset), or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    value = re.sub(r"(\.\d{6})\d+", r"\1", text.strip()).replace("Z", "+00:00")
    try:
        when = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86400:.1f} days"


def when_words(text, now=None):
    """"in 8 min", "12 min ago" or the text as it is when it isn't a time."""
    when = parse_time(text)
    if when is None:
        return str(text or "")
    delta = (when - (now or utc_now())).total_seconds()
    local = when.astimezone().strftime("%H:%M" if abs(delta) < 43200 else "%b %d %H:%M")
    return f"{local} (in {ago(delta)})" if delta >= 0 else f"{local} ({ago(-delta)} ago)"


def read_status(path):
    """(data, problem): the status file as a dict, or None and why not."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, "waiting for the job's first status file"
    except OSError as e:
        return None, f"can't read it ({type(e).__name__})"
    if len(raw) > 2_000_000:
        return None, "the status file is over 2 MB; it should be a short summary"
    try:
        data = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except ValueError:
        return None, "the status file isn't complete JSON (being written?)"
    if not isinstance(data, dict):
        return None, "the status file isn't a JSON object"
    return data, None


def inside(folder, name):
    """folder/name when `name` is a plain relative path that stays inside `folder`, else None."""
    if not isinstance(name, str) or not name.strip():
        return None
    rel = Path(name.strip())
    if rel.is_absolute() or rel.drive or ".." in rel.parts:
        return None
    folder = Path(folder).resolve()
    target = (folder / rel).resolve()
    try:
        target.relative_to(folder)
    except ValueError:
        return None
    return target


def own_file(folder, name):
    """folder/name for a file this window may make or remove: a plain relative name whose folder stays inside
    `folder`, that isn't a link (a link could point Start or Withdraw at another file). The path is returned
    unresolved, so removing it removes that name and never what a link points to. None when it isn't safe."""
    if not isinstance(name, str) or not name.strip():
        return None
    rel = Path(name.strip())
    if rel.is_absolute() or rel.drive or ".." in rel.parts or rel.name in ("", "."):
        return None
    base = Path(folder).resolve()
    target = base / rel
    try:
        target.parent.resolve().relative_to(base)
    except ValueError:
        return None
    if target.is_symlink() or (target.exists() and not target.is_file()):
        return None
    return target


def stop_path(status_path, data):
    folder = Path(status_path).parent
    path = own_file(folder, (data or {}).get("stop_file"))
    if path is None or same_file(path, status_path) or same_file(path, summary_path(status_path, data)):
        return None
    return path


def same_file(a, b):
    if a is None or b is None:
        return False
    return Path(a).resolve() == Path(b).resolve()


def summary_path(status_path, data):
    return inside(Path(status_path).parent, (data or {}).get("summary"))


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def rate(passed, tried):
    p, t = number(passed), number(tried)
    return f"{100.0 * p / t:.0f}%" if p is not None and t else "-"


def state_line(data, now=None, installed=None):
    """(level, words) for the panel's top line: ok, wait, warn or bad. `installed` False (the job's cron line isn't
    there) puts "waiting for cron install" first: until then nothing runs the job, whatever its old file says."""
    if installed is False:
        updated = parse_time(data.get("updated"))
        words = INSTALL_WAITING
        if updated is not None:
            words += f" · its status file below is from {ago(((now or utc_now()) - updated).total_seconds())} ago"
        return "warn", words
    state = str(data.get("state") or "unknown").lower()
    level = STATES.get(state, "wait")
    words = state + (f": {data['state_reason']}" if data.get("state_reason") else "")
    updated = parse_time(data.get("updated"))
    if updated is not None:
        age = ((now or utc_now()) - updated).total_seconds()
        every = number(data.get("every_seconds")) or 0
        limit = max(NOT_UPDATING_MIN, 3 * every)
        if state in ("running", "idle", "waiting") and age > limit:
            return "bad", f"{words} · not updating for {ago(age)} (the job may have stopped)"
        words += f" · updated {ago(age)} ago"
    return level, words


def detail_lines(data, now=None):
    """The panel's lines of text, in order."""
    now = now or utc_now()
    out = []
    plan = [str(data["schedule"])] if data.get("schedule") else []
    if data.get("mode"):
        plan.append(f"mode: {data['mode']}")
    if data.get("next_run"):
        plan.append(f"next run {when_words(data['next_run'], now)}")
    if plan:
        out.append("Schedule: " + " · ".join(plan))
    cur = data.get("current") if isinstance(data.get("current"), dict) else {}
    if cur.get("item"):
        bits = [str(cur["item"])]
        if cur.get("step"):
            bits.append(str(cur["step"]))
        if cur.get("server"):
            bits.append(f"on {cur['server']}")
        since = parse_time(cur.get("since"))
        if since is not None:
            bits.append(f"for {ago((now - since).total_seconds())}")
        out.append("Now: " + " · ".join(bits))
    tot = data.get("totals") if isinstance(data.get("totals"), dict) else {}
    if tot:
        done, passed, failed = number(tot.get("done")), number(tot.get("passed")), number(tot.get("failed"))
        tried = (passed or 0) + (failed or 0)
        bits = []
        if done is not None:
            bits.append(f"{done:,} done")
        counts = [f"{number(tot.get(k)):,} {k}" for k in ("passed", "failed", "skipped") if number(tot.get(k)) is not None]
        if counts:
            bits.append(", ".join(counts) + (f" ({rate(passed, tried)} passed)" if tried else ""))
        if number(tot.get("remaining")) is not None:
            bits.append(f"{number(tot['remaining']):,} remaining")
        if data.get("eta"):
            bits.append(f"done by {when_words(data['eta'], now)}")
        out.append("Totals: " + " · ".join(bits))
    elif data.get("eta"):
        out.append(f"Done by {when_words(data['eta'], now)}")
    more = []
    if number(data.get("queue_depth")) is not None:
        more.append(f"{number(data['queue_depth']):,} waiting")
    if number(data.get("disk_free_gb")) is not None:
        more.append(f"{number(data['disk_free_gb']):,.0f} GB free on its drive")
    if data.get("last_read"):
        more.append(f"summary last read {when_words(data['last_read'], now)}")
    if more:
        out.append(" · ".join(more))
    return out


def group_rows(data):
    """[(name, done, passed, failed, remaining, pass rate)] for the per-part table."""
    rows = []
    for g in data.get("groups") or []:
        if not isinstance(g, dict):
            continue
        passed, failed = number(g.get("passed")), number(g.get("failed"))
        tried = (passed or 0) + (failed or 0)
        rows.append((str(g.get("name", "")), *(f"{number(g.get(k)):,}" if number(g.get(k)) is not None else "-"
                                               for k in ("done", "passed", "failed", "remaining")),
                     rate(passed, tried) if tried else "-"))
    return rows


def rate_rows(data, days=RATE_DAYS):
    """[(day, server, tried, passed, pass rate)] for the last `days` days present, newest first."""
    good = [r for r in data.get("rates") or [] if isinstance(r, dict) and r.get("day")]
    keep = sorted({str(r["day"]) for r in good}, reverse=True)[:days]
    rows = [(str(r["day"]), str(r.get("server", "")), number(r.get("tried")), number(r.get("passed")))
            for r in good if str(r["day"]) in keep]
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return [(d, s, f"{t:,}" if t is not None else "-", f"{p:,}" if p is not None else "-", rate(p, t))
            for d, s, t, p in rows]


def failure_lines(data, now=None, limit=FAILURES_SHOWN):
    """The latest failures, one line each, newest first."""
    out = []
    for r in data.get("recent") or []:
        if not isinstance(r, dict) or str(r.get("result", "failed")).lower() in ("passed", "pass", "ok"):
            continue
        when = parse_time(r.get("when"))
        head = when.astimezone().strftime("%m-%d %H:%M") if when else ""
        bits = [b for b in (str(r.get("item") or ""), str(r.get("reason") or r.get("result") or "failed"),
                            f"on {r['server']}" if r.get("server") else "") if b]
        out.append((head + "  " if head else "") + " · ".join(bits))
        if len(out) >= limit:
            break
    return out


def summary_text(status_path, data, lines=SUMMARY_LINES):
    path = summary_path(status_path, data)
    if path is None:
        return "" if not (data or {}).get("summary") else "(the summary must be a file inside the status file's folder)"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = [next(f, None) for _ in range(lines)]
    except OSError:
        return f"(no summary yet: {path.name})"
    head = [l.rstrip("\n") for l in head if l is not None]
    return "\n".join(head)


# ---------------------------------------------------------------- install and load

def install_info(data):
    """{"command": words, "cron_marker": text} from the status's `install`, only the parts that are plain text."""
    raw = (data or {}).get("install")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, limit in (("command", 400), ("cron_marker", 200)):
        value = raw.get(key)
        if isinstance(value, str) and value.strip() and len(value) <= limit and "\n" not in value:
            out[key] = value.strip()
    return out


def cron_has(marker, run=None, which=shutil.which):
    """True when this user's crontab has an active (not commented-out) line holding `marker`, False when it hasn't
    or there's no crontab yet, None when it can't be told (no crontab program, as on Windows, or it failed). Runs
    only `crontab -l`, which reads and changes nothing; the output is used for this check and dropped."""
    if not isinstance(marker, str) or not marker.strip():
        return None
    if os.name == "nt" or which("crontab") is None:
        return None
    try:
        done = (run or subprocess.run)(["crontab", "-l"], capture_output=True, text=True, timeout=CRON_TIMEOUT,
                                       stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if done.returncode != 0:
        return False if "no crontab" in str(done.stderr or "").lower() else None
    marker = marker.strip()
    for line in str(done.stdout or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and marker in line:
            return True
    return False


def install_line(data, installed):
    """The panel's install line: the command to run once while the cron line is missing, a gentler line when it
    can't be checked, nothing once it's installed or the job names no command."""
    command = install_info(data).get("command")
    if not command or installed is True:
        return ""
    if installed is False:
        return f"Install it once (copy this into a terminal and run it; this window never runs it):\n    {command}"
    return f"If it isn't installed yet, run this once in a terminal:\n    {command}"


def load_lines(data, titles, activity_of=None, now=None):
    """Lines on the job's load on your model servers: the servers it says it uses (its `load`), then what each of
    them is answering right now, for this job (requests whose sender holds its `load.sender`) and for other
    programs. `titles` maps a server's settings name ("main", or NAME of [servers.NAME]) to the name people see;
    `activity_of(name)` gives that server's activity record (server_activity.load)."""
    load = (data or {}).get("load")
    if not isinstance(load, dict):
        return []
    names = [n for n in (load.get("servers") or []) if isinstance(n, str) and n.strip()][:LOAD_SERVERS_SHOWN]
    out, plan = [], []
    if names:
        plan.append("uses " + ", then ".join(titles.get(n, n) for n in names))
    tokens = number(load.get("max_tokens"))
    if tokens:
        plan.append(f"replies up to {tokens:,.0f} tokens")
    if isinstance(load.get("notes"), str) and load["notes"].strip():
        plan.append(load["notes"].strip())
    if plan:
        out.append("Load: " + " · ".join(plan))
    if activity_of is None or not names:
        return out
    sender = str(load.get("sender") or "").strip()
    stamp_now = now.timestamp() if now is not None else time.time()
    live = []
    for name in names:
        title = titles.get(name, name)
        if name not in titles:
            live.append(f"{title} isn't in your settings")
            continue
        try:
            record = activity_of(name) or {}
        except Exception:  # noqa: BLE001 - an odd activity file must not stop the panel
            record = {}
        working = [w for w in record.get("working") or [] if isinstance(w, dict)]
        if not working:
            live.append(f"{title} free")
            continue
        mine = [w for w in working if sender and sender in str(w.get("by") or "")]
        bits = []
        if mine:
            starts = [number(w.get("started")) for w in mine if number(w.get("started")) is not None]
            bits.append(f"{len(mine)} for this job" + (f" (for {ago(stamp_now - min(starts))})" if starts else ""))
        if len(working) > len(mine):
            bits.append(f"{len(working) - len(mine)} for other programs")
        live.append(f"{title} answering " + ", ".join(bits))
    out.append("Right now: " + " · ".join(live))
    return out


def stamp(now=None):
    return (now or utc_now()).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_new(path, line):
    """Makes `path` holding one line, only if nothing is there (never overwrites, never follows a link)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(line + "\n")


def set_stopped(status_path, data, stopped):
    """Creates (Stop) or removes (Start) the job's stop file. Returns a sentence saying what happened."""
    path = stop_path(status_path, data)
    if path is None:
        return "This job didn't name a stop file inside its folder, so it can't be stopped from here."
    try:
        if stopped:
            if path.exists():
                return f"It's already stopped ({path.name} is there)."
            make_new(path, f"stopped from the garlic-queue window at {stamp()}")
            return f"Stop file made ({path.name}): the job stops before its next step."
        if path.exists():
            path.unlink()
            return f"Stop file removed ({path.name}): the job starts at its next run."
        return "It wasn't stopped by its stop file; nothing to remove."
    except OSError as e:
        return f"Couldn't change {path.name}: {type(e).__name__}: {e}"


# ---------------------------------------------------------------- the test build button

def test_request_path(status_path, data):
    """The job's test request file, or None when the job takes no requests or names an unsafe file."""
    path = own_file(Path(status_path).parent, (data or {}).get("test_file"))
    if path is None:
        return None
    for other in (status_path, summary_path(status_path, data), stop_path(status_path, data)):
        if same_file(path, other):
            return None
    return path


def test_info(data):
    t = (data or {}).get("test")
    return t if isinstance(t, dict) else {}


def request_age(path, now=None):
    try:
        made = datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc)
    except OSError:
        return None
    return max(0.0, ((now or utc_now()) - made).total_seconds())


def not_updating(data, now=None):
    updated = parse_time((data or {}).get("updated"))
    if updated is None:
        return False
    every = number(data.get("every_seconds")) or 0
    return ((now or utc_now()) - updated).total_seconds() > max(NOT_UPDATING_MIN, 3 * every)


def test_blocked(status_path, data, now=None, last_press=None, installed=None):
    """Why Test build now is off right now (a sentence), or None when it may be pressed."""
    path = test_request_path(status_path, data)
    if path is None:
        if (data or {}).get("test_file"):
            return "Its test_file isn't a plain file inside the job's folder, so no request can be made."
        return "This job takes no test build requests (its status names no test_file)."
    if installed is False:
        return "The job isn't installed yet (its cron line isn't there), so nothing would take the request."
    stop = stop_path(status_path, data)
    if stop is not None and stop.exists():
        return "The job is stopped: press Start first. (The stop file always wins.)"
    state = str((data or {}).get("state") or "").lower()
    if state in ("stopped", "paused"):
        return f"The job is {state}" + (f" ({data['state_reason']})" if data.get("state_reason") else "") + "."
    if not_updating(data, now):
        return "The job isn't updating its status file, so nothing would take the request."
    if path.exists():
        return "A test build is already requested; the job hasn't taken it yet."
    if str(test_info(data).get("state") or "").lower() in TEST_BUSY:
        return "A test build is running."
    if last_press is not None:
        wait = TEST_COOLDOWN - (time.monotonic() - last_press)
        if wait > 0:
            return f"Wait {wait:.0f} s before asking again."
    return None


def test_line(status_path, data, now=None):
    """One line about test builds for the panel, or "" for a job that takes no requests."""
    now = now or utc_now()
    path = test_request_path(status_path, data)
    t = test_info(data)
    if path is None and not t:
        return ""
    words = []
    if path is not None and path.exists():
        age = request_age(path, now) or 0
        every = number((data or {}).get("every_seconds")) or 0
        words.append(f"requested {ago(age)} ago, waiting for the job to take it")
        if age > max(TEST_NOT_TAKEN_MIN, 2 * every):
            words.append("not taken yet: the job may not be running")
    state = str(t.get("state") or "").lower()
    started, finished = parse_time(t.get("started")), parse_time(t.get("finished"))
    if state in TEST_BUSY:
        bits = [state]
        if started is not None:
            bits.append(f"for {ago((now - started).total_seconds())}")
        if t.get("step"):
            bits.append(str(t["step"]))
        words.append(" ".join(bits[:2]) + (f" · {bits[2]}" if len(bits) > 2 else ""))
    elif state:
        bits = [f"last one {state}"]
        if finished is not None:
            bits.append(when_words(t["finished"], now))
            if started is not None and finished >= started:
                bits.append(f"took {ago((finished - started).total_seconds())}")
        if t.get("result"):
            bits.append(str(t["result"]))
        if t.get("reason"):
            bits.append(str(t["reason"]))
        words.append(" · ".join(bits))
    elif not words:
        words.append("none yet")
    if t.get("log"):
        words.append(f"log: {t['log']}")
    return "Test build: " + " · ".join(words)


def request_test(status_path, data, now=None, last_press=None, installed=None):
    """Asks the job for a test build by making its request file. (made, sentence)."""
    why_not = test_blocked(status_path, data, now, last_press, installed)
    if why_not:
        return False, why_not
    path = test_request_path(status_path, data)
    try:
        make_new(path, f"{REQUEST_MARK} at {stamp(now)}")
    except FileExistsError:
        return False, "A test build is already requested; the job hasn't taken it yet."
    except OSError as e:
        return False, f"Couldn't make {path.name}: {type(e).__name__}: {e}"
    return True, f"Test build requested ({path.name}): the job starts it at its next check and reports back here."


def withdraw_test(status_path, data):
    """Removes a request this window made that the job hasn't taken yet. Returns a sentence."""
    path = test_request_path(status_path, data)
    if path is None or not path.exists():
        return "No test build request is waiting."
    try:
        with open(path, "rb") as f:
            head = f.read(200).decode("utf-8", errors="replace")
        if not head.startswith(REQUEST_MARK):
            return f"{path.name} wasn't made by this window, so it's left alone."
        path.unlink()
    except FileNotFoundError:
        return "The job took the request just now."
    except OSError as e:
        return f"Couldn't remove {path.name}: {type(e).__name__}: {e}"
    return "Test build request withdrawn."


# ---------------------------------------------------------------- the tab

def build(parent, settings_now, colors, settings_file=None, state_of=None):
    """The tab. `settings_now()` gives the current settings, `settings_file` is where Add saves status_files, and
    `state_of(key)` (optional) gives a server's (level, words) from the status bar, as on the Models tab."""
    import threading
    import tkinter as tk
    from tkinter import filedialog, ttk
    from . import server_activity
    from .gui import LIGHT_COLORS, open_file, scroll_area, set_text, text_box
    from .models_tab import servers_of
    from .pool import activity_folder

    outer, frame = scroll_area(parent, colors, padding=14)
    ttk.Label(frame, text="Hands-off jobs: what each one is doing", style="Heading.TLabel").pack(anchor="w")
    ttk.Label(frame, wraplength=760, justify="left", style="Muted.TLabel",
              text="Jobs that run by themselves (a nightly job sending work to your model servers, for example) "
                   "show up here when they write a status file (docs/JOB-STATUS.md). This tab only reads it. Stop "
                   "makes the job's stop file and Start removes it; Test build now makes the job's test request "
                   "file, and the job runs its own test and reports back. Nothing else is ever done to the job.")\
        .pack(anchor="w", pady=(2, 8))
    bar = ttk.Frame(frame)
    bar.pack(fill="x", pady=(0, 8))
    holder = ttk.Frame(frame)
    holder.pack(fill="both", expand=True)
    added = []
    panels = {}           # str(path) -> widgets
    shown = {"paths": None}
    level_color = {"ok": LIGHT_COLORS["ok"], "warn": LIGHT_COLORS["warn"], "bad": LIGHT_COLORS["bad"]}
    cron_seen = {}        # cron marker -> {"at": when last asked, "result": True/False/None, "asking": bool}

    def installed_now(data):
        """Whether the job's cron line is there (cron_has), asked at most once a minute: the first time at once,
        later in the background so a slow crontab never holds the window."""
        marker = install_info(data).get("cron_marker")
        if not marker:
            return None
        seen = cron_seen.setdefault(marker, {"at": None, "result": None, "asking": False})
        if seen["at"] is None:
            seen["result"], seen["at"] = cron_has(marker), time.monotonic()
        elif time.monotonic() - seen["at"] > CRON_RECHECK and not seen["asking"]:
            seen["asking"] = True

            def ask():
                try:
                    seen["result"] = cron_has(marker)
                finally:
                    seen["at"], seen["asking"] = time.monotonic(), False

            threading.Thread(target=ask, daemon=True).start()
        return seen["result"]

    def paths_now():
        try:
            s = settings_now()
            paths = list(s.status_paths)
        except Exception:  # noqa: BLE001 - a settings problem shows on the Connect tab
            paths = []
        for p in added:
            if p not in paths:
                paths.append(p)
        return paths

    def on_add():
        name = filedialog.askopenfilename(title="A job's status file", filetypes=[("Status file", "*.json"),
                                                                                  ("Any file", "*")])
        if not name:
            return
        path = Path(name)
        if path not in paths_now():
            added.append(path)
        if settings_file:
            try:
                from . import config
                config.set_value_in_file(settings_file, "status_files", [str(p) for p in paths_now()])
                note.configure(text=f"Saved in {Path(settings_file).name}.")
            except OSError as e:
                note.configure(text=f"Shown now, but not saved: {type(e).__name__}: {e}")
        refresh(again=False)

    ttk.Button(bar, text="Add a status file...", command=on_add).pack(side="left")
    note = ttk.Label(bar, text="", style="Muted.TLabel")
    note.pack(side="left", padx=10)
    empty = ttk.Label(holder, wraplength=740, justify="left",
                      text="No job is watched yet. A job writes a small status.json (docs/JOB-STATUS.md says what's "
                           "in it); add it with the button above, or list it in your settings:\n"
                           "    status_files = [\"C:/jobs/decompile/status.json\"]")

    def table(box, columns, height):
        tree = ttk.Treeview(box, columns=columns, show="headings", height=height)
        for c in columns:
            tree.heading(c, text=c)
            tree.column(c, width=150 if c in ("name", "server", "day") else 90,
                        anchor="w" if c in ("name", "server", "day") else "e", stretch=True)
        return tree

    def make_panel(path):
        box = tk.Frame(holder, background=colors["panel"], highlightthickness=1,
                       highlightbackground=colors.get("border", colors["panel"]))
        top = tk.Frame(box, background=colors["panel"])
        top.pack(fill="x", padx=10, pady=(8, 2))
        dot = tk.Label(top, text="●", font=("TkDefaultFont", 13), background=colors["panel"],
                       foreground=colors["muted"])
        dot.pack(side="left")
        title = tk.Label(top, text=path.name, background=colors["panel"], foreground=colors["fg"],
                         font=("TkDefaultFont", 11, "bold"))
        title.pack(side="left", padx=(4, 10))
        state = tk.Label(top, text="", background=colors["panel"], foreground=colors["muted"], anchor="w",
                         justify="left", wraplength=560)
        state.pack(side="left", fill="x", expand=True)
        # Shown only while the job's install command still has to be run once (install_line).
        installrow = tk.Frame(box, background=colors["panel"])
        installwords = tk.Label(installrow, text="", background=colors["panel"], foreground=colors["fg"],
                                anchor="w", justify="left", wraplength=740)
        installwords.pack(side="top", fill="x")
        installcmd = tk.Entry(installrow, relief="flat", font="TkFixedFont", foreground=colors["fg"],
                              readonlybackground=colors["bg"], highlightthickness=0, borderwidth=4)
        installcmd.pack(side="left", fill="x", expand=True)
        installcopy = ttk.Button(installrow, text="Copy install command")
        installcopy.pack(side="left", padx=(8, 0))
        lines = tk.Label(box, text="", background=colors["panel"], foreground=colors["fg"], anchor="w",
                         justify="left", wraplength=740)
        lines.pack(fill="x", padx=10, pady=(0, 4))
        testrow = tk.Frame(box, background=colors["panel"])
        testrow.pack(fill="x", padx=10, pady=(2, 6))
        test_button = ttk.Button(testrow, text="Test build now", style="Big.TButton")
        test_button.pack(side="left")
        withdraw = ttk.Button(testrow, text="Withdraw request")
        withdraw.pack(side="left", padx=(8, 0))
        testwords = tk.Label(testrow, text="", background=colors["panel"], foreground=colors["fg"], anchor="w",
                             justify="left", wraplength=520)
        testwords.pack(side="left", padx=10, fill="x", expand=True)
        groups = table(box, ("name", "done", "passed", "failed", "remaining", "pass rate"), 4)
        rates = table(box, ("day", "server", "tried", "passed", "pass rate"), 5)
        fails = tk.Label(box, text="", background=colors["panel"], foreground=colors["fg"], anchor="w",
                         justify="left", wraplength=740)
        servers = tk.Label(box, text="", background=colors["panel"], foreground=colors["muted"], anchor="w",
                           justify="left", wraplength=740)
        area, text = text_box(box, colors, height=10, read_only=True)
        text.configure(wrap="word")
        buttons = tk.Frame(box, background=colors["panel"])
        said = tk.Label(buttons, text="", background=colors["panel"], foreground=colors["muted"], anchor="w")
        widgets = {"box": box, "dot": dot, "title": title, "state": state, "lines": lines, "groups": groups,
                   "rates": rates, "fails": fails, "servers": servers, "area": area, "text": text,
                   "buttons": buttons, "said": said, "data": None, "test": test_button, "withdraw": withdraw,
                   "testwords": testwords, "pressed": None, "installrow": installrow,
                   "installwords": installwords, "installcmd": installcmd, "installed": None}

        def copy_install():
            command = install_info(widgets["data"]).get("command")
            if not command:
                return
            try:
                box.clipboard_clear()
                box.clipboard_append(command)
                said.configure(text="Install command copied: paste it in a terminal and run it once. This window "
                                    "never runs it.")
            except tk.TclError as e:
                said.configure(text=f"Couldn't copy it ({e}); select the command and copy it by hand.")

        installcopy.configure(command=copy_install)

        def ask_test():
            made, words = request_test(path, widgets["data"], last_press=widgets["pressed"],
                                       installed=widgets["installed"])
            if made:
                widgets["pressed"] = time.monotonic()
            said.configure(text=words)
            refresh(again=False)

        def withdraw_now():
            said.configure(text=withdraw_test(path, widgets["data"]))
            refresh(again=False)

        test_button.configure(command=ask_test)
        withdraw.configure(command=withdraw_now)

        def act(stopped):
            said.configure(text=set_stopped(path, widgets["data"], stopped))
            refresh(again=False)

        def open_summary():
            p = summary_path(path, widgets["data"])
            if p is not None and p.exists():
                open_file(p)
            else:
                said.configure(text="No summary file to open yet.")

        widgets["stop"] = ttk.Button(buttons, text="Stop", command=lambda: act(True))
        widgets["start"] = ttk.Button(buttons, text="Start", command=lambda: act(False))
        widgets["stop"].pack(side="left")
        widgets["start"].pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Open summary", command=open_summary).pack(side="left", padx=(12, 0))
        ttk.Button(buttons, text="Open folder", command=lambda: open_file(path.parent)).pack(side="left", padx=(6, 0))
        said.pack(side="left", padx=10, fill="x", expand=True)
        return widgets

    def fill_tree(tree, rows):
        tree.delete(*tree.get_children())
        for r in rows:
            tree.insert("", "end", values=r)
        tree.configure(height=max(1, min(len(rows), 8)))

    def place(w, widget, show, **pack):
        if show and not widget.winfo_manager():
            widget.pack(fill="x", padx=10, pady=(0, 6), before=w["buttons"], **pack)
        elif not show and widget.winfo_manager():
            widget.pack_forget()

    def server_words(s):
        if not state_of:
            return ""
        words = []
        for key, title, _model, planned in servers_of(s):
            if planned:
                continue
            level, text = state_of(key) or ("wait", "")
            words.append(f"{title}: {text or level}")
        return "Servers: " + " · ".join(words) if words else ""

    def show(path, w):
        data, problem = read_status(path)
        if data is None and w["data"] is not None and "first status file" not in problem:
            data = w["data"]                       # keep the last good view while it's being rewritten
            problem = f"{problem}; showing the last good one"
        w["data"] = data
        if data is None:
            w["dot"].configure(foreground=colors["muted"])
            w["title"].configure(text=path.name)
            w["state"].configure(text=problem)
            w["lines"].configure(text=str(path))
            if w["installrow"].winfo_manager():
                w["installrow"].pack_forget()
            for k in ("groups", "rates", "fails", "servers", "area"):
                place(w, w[k], False)
            w["stop"].state(["disabled"])
            w["start"].state(["disabled"])
            w["test"].state(["disabled"])
            w["withdraw"].state(["disabled"])
            w["testwords"].configure(text="")
            return
        installed = w["installed"] = installed_now(data)
        level, words = state_line(data, installed=installed)
        w["dot"].configure(foreground=level_color.get(level, colors["muted"]))
        how = install_line(data, installed)
        if how:
            words_only, _, command = how.partition("\n")
            w["installwords"].configure(text=words_only)
            cmd = w["installcmd"]
            if cmd.get() != command.strip():
                cmd.configure(state="normal")
                cmd.delete(0, "end")
                cmd.insert(0, command.strip())
                cmd.configure(state="readonly")
            if not w["installrow"].winfo_manager():
                w["installrow"].pack(fill="x", padx=10, pady=(0, 6), before=w["lines"])
        elif w["installrow"].winfo_manager():
            w["installrow"].pack_forget()
        w["title"].configure(text=str(data.get("name") or path.stem))
        w["state"].configure(text=words + (f" · {problem}" if problem else ""))
        w["lines"].configure(text="\n".join(detail_lines(data)) or str(path))
        g = group_rows(data)
        fill_tree(w["groups"], g)
        place(w, w["groups"], bool(g))
        r = rate_rows(data)
        fill_tree(w["rates"], r)
        place(w, w["rates"], bool(r))
        f = failure_lines(data)
        w["fails"].configure(text="Latest failures:\n" + "\n".join(f) if f else "")
        place(w, w["fails"], bool(f))
        try:
            s_now = settings_now()
        except Exception:  # noqa: BLE001 - a settings problem shows on the Connect tab
            s_now = None
        load, sw = [], ""
        if s_now is not None:
            try:
                sw = server_words(s_now)
                titles = {(key if key == "main" else key.split(":", 1)[1]): title
                          for key, title, _model, planned in servers_of(s_now) if not planned}
                folder = activity_folder(s_now)
                load = load_lines(data, titles, lambda name: server_activity.load(folder, name))
            except Exception:  # noqa: BLE001 - the server lines are extras; never stop the panel for them
                pass
        server_text = "\n".join(load + ([sw] if sw else []))
        w["servers"].configure(text=server_text)
        place(w, w["servers"], bool(server_text))
        summary = summary_text(path, data)
        if getattr(w["text"], "_shown", None) != summary:
            set_text(w["text"], summary)
            w["text"]._shown = summary
        place(w, w["area"], bool(summary), expand=True)
        can = stop_path(path, data) is not None
        stopped = can and stop_path(path, data).exists()
        w["stop"].state(["!disabled"] if can and not stopped else ["disabled"])
        w["start"].state(["!disabled"] if stopped else ["disabled"])
        why_not = test_blocked(path, data, last_press=w["pressed"], installed=installed)
        w["test"].state(["disabled"] if why_not else ["!disabled"])
        request = test_request_path(path, data)
        w["withdraw"].state(["!disabled"] if request is not None and request.exists() else ["disabled"])
        line = test_line(path, data)
        w["testwords"].configure(text="\n".join(x for x in (line, why_not and f"Off: {why_not}") if x))

    def refresh(again=True):
        paths = paths_now()
        keys = [str(p) for p in paths]
        if keys != shown["paths"]:
            for w in panels.values():
                w["box"].destroy()
            panels.clear()
            for p in paths:
                panels[str(p)] = make_panel(p)
                panels[str(p)]["box"].pack(fill="x", pady=(0, 10))
                panels[str(p)]["buttons"].pack(fill="x", padx=10, pady=(0, 10))
            shown["paths"] = keys
            if paths:
                empty.pack_forget()
            else:
                empty.pack(anchor="w")
        for p in paths:
            try:
                show(p, panels[str(p)])
            except Exception as e:  # noqa: BLE001 - one odd status file must not stop the tab
                panels[str(p)]["state"].configure(text=f"can't show it: {type(e).__name__}: {e}")
        if again:
            frame.after(REFRESH_MS, refresh)

    frame.after(250, refresh)
    return outer
