"""Use tally: one JSON line per model call in <data_dir>/tally.jsonl, plus a Markdown table on demand.

Several processes may write at once (the ask CLI and a running queue), so each append holds a small lock file.
Topics are free text you choose; keep them abstract if the tally will be shared.
"""
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


@contextmanager
def file_lock(path, stale_seconds=60, wait_seconds=30):
    """Portable exclusive lock: create the lock file with O_EXCL; break it if older than stale_seconds."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > stale_seconds:
                    path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(f"lock busy: {path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


class Tally:
    def __init__(self, data_dir):
        self.dir = Path(data_dir)
        self.path = self.dir / "tally.jsonl"
        self.lock = self.dir / "tally.lock"

    def rows(self):
        if not self.path.exists():
            return []
        rows = []
        with open(self.path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # e.g. half a line left by a power cut; the rest of the tally stays readable
                if isinstance(row, dict) and isinstance(row.get("call"), int):
                    rows.append(row)
        return rows

    def add(self, source, topic, result, seconds):
        """Appends a row and returns its call number."""
        with file_lock(self.lock):
            number = max((r["call"] for r in self.rows()), default=0) + 1
            self.dir.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size:
                with open(self.path, "rb") as f:   # make sure a broken last line can't swallow this row
                    f.seek(-1, os.SEEK_END)
                    needs_newline = f.read(1) != b"\n"
                if needs_newline:
                    with open(self.path, "a", encoding="utf-8") as f:
                        f.write("\n")
            row = {"call": number, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "source": source, "topic": " ".join(str(topic).split())[:200],
                   "result": result, "seconds": round(seconds, 1), "verdict": "unchecked"}
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        return number

    def set_verdict(self, number, verdict):
        """Records how a call's answer held up when checked (e.g. right, wrong, partly)."""
        with file_lock(self.lock):
            rows = self.rows()
            hit = [r for r in rows if r["call"] == int(number)]
            if not hit:
                raise KeyError(f"no call {number} in the tally")
            hit[0]["verdict"] = " ".join(verdict.split())[:80]
            from .queue import atomic_write
            atomic_write(self.path, "".join(json.dumps(r) + "\n" for r in rows))

    def markdown(self):
        rows = self.rows()
        out = ["# Model use tally", "", f"{len(rows)} calls.", "",
               "| # | time (UTC) | source | topic | result | seconds | verdict |",
               "|---|---|---|---|---|---|---|"]
        for r in rows:
            cells = [str(r.get(k, "")).replace("|", "/") for k in
                     ("call", "time", "source", "topic", "result", "seconds", "verdict")]
            out.append("| " + " | ".join(cells) + " |")
        return "\n".join(out) + "\n"
