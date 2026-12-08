"""A shortcut that opens the garlic-queue window with a click: `garlic-queue shortcut`.

  Linux:   an app-menu entry, ~/.local/share/applications/garlic-queue.desktop (search "garlic-queue")
  Windows: a garlic-queue shortcut on the Desktop (pythonw, so no black window stays open)
  macOS:   garlic-queue.command on the Desktop (it opens in Terminal)

Nothing is installed and no administrator rights are needed; deleting the shortcut undoes it. A launcher of the
same name that some other program made is never overwritten: this one gets its own name instead.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

MARK = "X-Garlic-Queue-Folder"


def app_folder():
    return Path(__file__).resolve().parent.parent


def _desktop():
    return Path.home() / "Desktop"


def linux_entry(folder):
    script = folder / "garlic.sh"
    return ("[Desktop Entry]\nType=Application\nName=garlic-queue\n"
            "Comment=Ask your own AI models, run job queues, check consoles\n"
            f'Exec=sh "{script}"\nPath={folder}\nTerminal=false\nCategories=Development;Utility;\n'
            f"{MARK}={folder}\n")


def _ours(path, folder):
    """Whether an existing launcher is one this garlic-queue folder made (a .lnk holds its folder in UTF-16)."""
    data = path.read_bytes()
    return f"{MARK}={folder}".encode() in data or str(folder).encode("utf-16-le") in data


def _free_name(where, base, suffix, folder):
    """where/base+suffix, unless a launcher of that name belongs to something else: then base-XXXXXX+suffix."""
    path = where / (base + suffix)
    if path.is_file() and not _ours(path, folder):
        tag = hashlib.sha256(str(folder).encode()).hexdigest()[:6]
        path = where / f"{base}-{tag}{suffix}"
    return path


def make(dry_run=False):
    """Makes the shortcut; returns (path, words for the person)."""
    folder = app_folder()
    if sys.platform.startswith("linux"):
        apps = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "applications"
        path = _free_name(apps, "garlic-queue", ".desktop", folder)
        if not dry_run:
            apps.mkdir(parents=True, exist_ok=True)
            path.write_text(linux_entry(folder), encoding="utf-8")
            os.chmod(path, 0o755)
        return path, ("Open your app menu and search for garlic-queue. To remove it, delete that file.")
    if sys.platform == "darwin":
        path = _free_name(_desktop(), "garlic-queue", ".command", folder)
        if not dry_run:
            path.write_text(f'#!/bin/sh\ncd "{folder}" && exec sh ./garlic.sh\n# {MARK}={folder}\n',
                            encoding="utf-8")
            os.chmod(path, 0o755)
        return path, "Double-click garlic-queue on your Desktop. To remove it, delete it."
    if sys.platform == "win32":
        path = _free_name(_desktop(), "garlic-queue", ".lnk", folder)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        target = pythonw if pythonw.is_file() else Path(sys.executable)
        if not dry_run:
            script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:GQ_LINK); "
                      "$s.TargetPath = $env:GQ_TARGET; $s.Arguments = '-m garlic_queue setup'; "
                      "$s.WorkingDirectory = $env:GQ_FOLDER; $s.Description = 'garlic-queue'; $s.Save()")
            env = dict(os.environ, GQ_LINK=str(path), GQ_TARGET=str(target), GQ_FOLDER=str(folder))
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                                  capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise OSError("Windows didn't make the shortcut: " + (done.stderr or done.stdout).strip()[:300])
        return path, "Double-click garlic-queue on your Desktop. To remove it, delete it."
    raise OSError(f"no shortcut for this system ({sys.platform}); open the window with garlic.sh")
