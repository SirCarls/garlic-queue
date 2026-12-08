"""What each model server is working on now, and its last answers: the window's Models tab reads these.

Owner 2026-12-08: "make sure the garlic-queue shows the output for each connected llm." Every request a server
takes is written here when it starts and again when it ends, by whichever program sent it (the window, a queue
runner, `garlic-queue ask`, a script or an agent app sharing the slots folder), so the window shows all of them.

One small file per server in the slots folder: activity/<server>.json, "main" for the first server and NAME for a
[servers.NAME] table, holding
  working   the requests it is answering right now: when they started, who sent them, the question's start
  recent    its last RECENT requests, newest first: the question's start, the answer's start (or what went wrong),
            how long it took, who sent it
Only the start of each question and answer is kept (QUESTION_CHARS, ANSWER_CHARS). Keys are never written: the
server's own key and every key the logs know are blanked out first. Nothing here ever raises: keeping the record
must never break a question.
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

FOLDER = "activity"
RECENT = 8                # requests kept per server
QUESTION_CHARS = 600
ANSWER_CHARS = 2400
STALE_SECONDS = 4 * 3600  # a "working" entry this old belongs to a program that stopped without saying so
_LOCK = threading.Lock()

# Who is asking, as shown in the window. Programs set it once (the window, the queue, ask.py); otherwise it's the
# program's own name.
PROGRAM = ""


def who():
    if PROGRAM:
        return PROGRAM
    name = Path(sys.argv[0] or "python").name
    return "garlic-queue" if name in ("__main__.py", "-m", "-c", "") else name


def _path(folder, server):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(server))[:40] or "server"
    return Path(folder) / FOLDER / f"{safe}.json"


def _clean(text, limit, keys=()):
    text = str(text or "")
    for key in keys:
        if key and len(key) >= 6:
            text = text.replace(key, "[hidden]")
    text = logs.mask(text)
    return text if len(text) <= limit else text[:limit].rstrip() + " ..."


def question_text(messages):
    """The part of a request worth showing: the last thing the user (or program) asked."""
    if isinstance(messages, str):
        return messages
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content")
            if isinstance(content, list):           # [{"type": "text", "text": ...}, ...]
                content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
            return str(content or "")
    return ""


def load(folder, server):
    """{"working": [...], "recent": [...]} for one server (empty lists when it has none yet)."""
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
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def started(folder, server, messages, keys=()):
    """Notes that `server` took a request; returns its id for finished() ("" when it couldn't be noted)."""
    try:
        entry = {"id": uuid.uuid4().hex[:12], "started": time.time(), "by": who(),
                 "question": _clean(question_text(messages), QUESTION_CHARS, keys)}
        with _LOCK:
            data = load(folder, server)
            data["working"] = [w for w in data["working"] if w.get("id") != entry["id"]] + [entry]
            _save(folder, server, data)
        return entry["id"]
    except Exception:  # noqa: BLE001 - never break a question
        return ""


def finished(folder, server, request_id, answer=None, error=None, keys=(), forget=False):
    """Moves the request from working to recent with the answer's start, or what went wrong. forget: it was never
    sent (too big for this server), so it's only taken off the working list."""
    try:
        with _LOCK:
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
    except Exception:  # noqa: BLE001 - never break a question
        pass
