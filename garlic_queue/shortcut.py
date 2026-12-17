"""A shortcut that opens the garlic-queue window with a click: `garlic-queue shortcut`.

  Linux:   an app-menu entry, ~/.local/share/applications/garlic-queue.desktop
  Windows: a garlic-queue shortcut on the real Desktop (supports OneDrive Known Folder Move)
  macOS:   garlic-queue.command on the Desktop (opens in Terminal)

Nothing is installed system-wide and no administrator rights are needed; deleting the shortcut undoes it.
"""
from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import sys
from pathlib import Path

MARK = "X-Garlic-Queue-Folder"


def app_folder():
    return Path(__file__).resolve().parent.parent


def _desktop():
    """Finds the user's real Desktop folder (including OneDrive-redirected Desktops on Windows)."""
    if sys.platform == "win32":
        try:
            done = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "[Environment]::GetFolderPath('Desktop')"],
                capture_output=True, text=True, timeout=10,
            )
            found = (done.stdout or "").strip()
            if done.returncode == 0 and found and Path(found).is_dir():
                return Path(found)
        except (OSError, subprocess.SubprocessError):
            pass
    return Path.home() / "Desktop"


def _desktop_exec_quote(text):
    """Escapes a path for a FreeDesktop .desktop Exec= quoted argument."""
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`") + '"'


def linux_entry(folder):
    launcher = folder / "garlic-queue.sh"
    if launcher.is_file():
        exec_line = f"bash {_desktop_exec_quote(launcher)} app"
    else:
        exec_line = f"sh {_desktop_exec_quote(folder / 'garlic.sh')}"
    return (
        "[Desktop Entry]\nType=Application\nName=garlic-queue\n"
        "Comment=Ask your own AI models, run job queues, check consoles\n"
        f"Exec={exec_line}\nPath={folder}\nTerminal=false\nCategories=Development;Utility;\n"
        f"{MARK}={folder}\n"
    )


def _ours(path, folder):
    data = path.read_bytes()
    return f"{MARK}={folder}".encode() in data or str(folder).encode("utf-16-le") in data


def _free_name(where, base, suffix, folder):
    path = where / (base + suffix)
    if path.is_file() and not _ours(path, folder):
        tag = hashlib.sha256(str(folder).encode()).hexdigest()[:6]
        path = where / f"{base}-{tag}{suffix}"
    return path


def make(dry_run=False):
    folder = app_folder()
    if sys.platform.startswith("linux"):
        apps = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "applications"
        path = _free_name(apps, "garlic-queue", ".desktop", folder)
        if not dry_run:
            apps.mkdir(parents=True, exist_ok=True)
            path.write_text(linux_entry(folder), encoding="utf-8")
            os.chmod(path, 0o755)
        return path, "Open your app menu and search for garlic-queue. To remove it, delete that file."
    if sys.platform == "darwin":
        path = _free_name(_desktop(), "garlic-queue", ".command", folder)
        if not dry_run:
            qfolder = shlex.quote(str(folder))
            runner = "bash ./garlic-queue.sh app" if (folder / "garlic-queue.sh").is_file() else "sh ./garlic.sh"
            path.write_text(f"#!/bin/sh\ncd {qfolder} && exec {runner}\n# {MARK}={folder}\n", encoding="utf-8")
            os.chmod(path, 0o755)
        return path, "Double-click garlic-queue on your Desktop. To remove it, delete it."
    if sys.platform == "win32":
        desk = _desktop()
        desk.mkdir(parents=True, exist_ok=True)
        path = _free_name(desk, "garlic-queue", ".lnk", folder)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        target = pythonw if pythonw.is_file() else Path(sys.executable)
        if not dry_run:
            script = (
                "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:GQ_LINK); "
                "$s.TargetPath = $env:GQ_TARGET; $s.Arguments = '-m garlic_queue setup'; "
                "$s.WorkingDirectory = $env:GQ_FOLDER; $s.Description = 'garlic-queue'; $s.Save()"
            )
            env = dict(os.environ, GQ_LINK=str(path), GQ_TARGET=str(target), GQ_FOLDER=str(folder))
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                                  capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise OSError("Windows didn't make the shortcut: " + (done.stderr or done.stdout).strip()[:300])
        return path, f"Double-click garlic-queue on your Desktop ({desk}). To remove it, delete it."
    raise OSError(f"no shortcut for this system ({sys.platform}); open the window with garlic-queue.sh")
