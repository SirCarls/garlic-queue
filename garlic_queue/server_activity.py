"""What each model server is working on now, and its last answers: the window's Models tab reads these.

Every request a server takes is written here when it starts and again when it ends, by whichever program sent it
(the window, a queue runner, `garlic-queue ask`, a script or an agent app sharing the slots folder), so the window
shows all of them. Uses a portable cross-process file lock so concurrent programs never clobber each other's updates.
Keys are never written; nothing here ever raises.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

from . import logs
from .tally import file_lock

FOLDER = "activity"
RECENT = 8
QUESTION_CHARS = 600
ANSWER_CHARS = 2400
STALE_SECONDS = 4 * 3600
_LOCK = threading.Lock()
PROGRAM = ""


def who():
    if PROGRAM:
        return PROGRAM
    name = Path(sys.argv[0] or "python").name
    return "garlic-queue" if name in ("__main__.py", "-m", "-c", "") else name


def _path(folder, server):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(server))[:40] or "server"
    return Path(folder) / FOLDER / f"{safe}.json"


def _lock_path(folder, server):
    p = _path(folder, server)
    return p.with_suffix(".lock")


def _clean(text, limit, keys=()):
    text = str(text or "")
    for key in keys:
        if key and len(key) >= 6:
            text = text.replace(key, "[hidden]")
    text = logs.mask(text)
    return text if len(text) <= limit else text[:limit].rstrip() + " ..."


def question_text(messages):
    if isinstance(messages, str):
        return messages
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content")
            if isinstance(content, list):
                content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
            return str(content or "")
    return ""


def load(folder, server):
    try:
        data = json.loads(_path(folder, server).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    now = time.time()
    working = [w for w in data.get("working", []) if isinstance(w, dict)
               and now - float(w.get("started", 0) or 0) < STALE_SECONDS]
    recent = [r for r in data.get("recent", []) if isinstance(r, dict)][:RECENT]
    return {"working": working, "recent": recent}


def _save(folder, server, data):
    path = _path(folder, server)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        for attempt in range(25):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 24:
                    raise
                time.sleep(0.04)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def started(folder, server, messages, keys=()):
    try:
        entry = {"id": uuid.uuid4().hex[:12], "started": time.time(), "by": who(),
                 "question": _clean(question_text(messages), QUESTION_CHARS, keys)}
        with _LOCK, file_lock(_lock_path(folder, server), stale_seconds=15, wait_seconds=5):
            data = load(folder, server)
            data["working"] = [w for w in data["working"] if w.get("id") != entry["id"]] + [entry]
            _save(folder, server, data)
        return entry["id"]
    except Exception:  # noqa: BLE001
        return ""


def finished(folder, server, request_id, answer=None, error=None, keys=(), forget=False):
    try:
        with _LOCK, file_lock(_lock_path(folder, server), stale_seconds=15, wait_seconds=5):
            data = load(folder, server)
            entry = next((w for w in data["working"] if w.get("id") == request_id), None)
            data["working"] = [w for w in data["working"] if w.get("id") != request_id]
            if forget:
                _save(folder, server, data)
                return
            entry = dict(entry or {"started": time.time(), "by": who(), "question": ""})
            entry["ended"] = time.time()
            entry["seconds"] = round(entry["ended"] - float(entry.get("started") or entry["ended"]), 1)
            if error is not None:
                entry["error"] = _clean(error, 400, keys)
            else:
                entry["answer"] = _clean(answer, ANSWER_CHARS, keys)
                entry["answer_chars"] = len(str(answer or ""))
            data["recent"] = [entry] + data["recent"][:RECENT - 1]
            _save(folder, server, data)
    except Exception:  # noqa: BLE001
        pass
