"""How many questions each model server has answered: the counters on the window's server lines and in doctor.

The counts live beside the pool's slot files (server_use.json in the slots folder), so every program that shares
the servers (the window, a queue runner, a script, an agent app) adds to the same numbers. Numbers and dates only,
never an address, a question or a key. Servers are named as in the settings: "main" for the first one, NAME for a
[servers.NAME] table.

Per server:
  answered     questions it answered
  failed       questions it took but didn't answer (timed out, or a server error); the pool may have asked
               another server then, so these aren't lost questions
  first_used, last_used   dates (YYYY-MM-DD)
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

FILE = "server_use.json"
FIELDS = ("answered", "failed")
_LOCK = threading.Lock()


def _path(folder):
    return Path(folder) / FILE


def load(folder):
    """{server: {"answered": n, "failed": n, "first_used": date, "last_used": date}}, only servers ever used."""
    try:
        saved = json.loads(_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    out = {}
    for name, entry in (saved.items() if isinstance(saved, dict) else ()):
        if not isinstance(name, str) or not isinstance(entry, dict):
            continue
        counts = {f: entry[f] if isinstance(entry.get(f), int) and entry[f] >= 0 else 0 for f in FIELDS}
        for day in ("first_used", "last_used"):
            if isinstance(entry.get(day), str):
                counts[day] = entry[day][:10]
        out[name] = counts
    return out


def record(folder, name, answered, today=None):
    """Adds one question to a server's counts. Never raises: counting must never break a question."""
    try:
        day = today or time.strftime("%Y-%m-%d")
        with _LOCK:
            counts = load(folder)
            entry = counts.setdefault(name, {f: 0 for f in FIELDS})
            entry["answered" if answered else "failed"] += 1
            entry.setdefault("first_used", day)
            entry["last_used"] = day
            path = _path(folder)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(counts, indent=1), encoding="utf-8")
            os.replace(temporary, path)          # whole file or nothing, even if two programs count at once
    except Exception:  # noqa: BLE001
        pass


def short(counts):
    """A few words for next to a server's light: "answered 1,234 questions (2 not answered)"; "" when unused."""
    if not counts or not (counts.get("answered") or counts.get("failed")):
        return ""
    words = f"answered {counts['answered']:,} question{'s' if counts['answered'] != 1 else ''}"
    if counts.get("failed"):
        words += f" ({counts['failed']:,} not answered)"
    return words
