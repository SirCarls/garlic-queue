"""Helps with placing the Xbox 360 program on its USB stick by hand: finds the stick and checks it after the copy.

Only reads. Nothing here can change a stick: copying by program is x360_usb_safety's job and stays off until its safety
review. Only sticks that pass every one of its drive checks are ever looked at. [console-oracles 2026-12-15]"""
import shutil
from pathlib import Path

from . import consoles


OLD_LAUNCHER = "Apps/XeLL Launch"      # what the oracle's launcher folder was called until 2026-12-15


def find(settings, chosen=""):
    """(top folder, what the drive is) of the stick to use, or (None, what to do). `chosen` is the drive itself (its model,
    size, serial and device, as the checks read them), never a folder: another stick can turn up under the same folder."""
    sticks = consoles.usb_sticks(settings)
    if chosen:
        return next(((folder, about) for folder, about in sticks if about == chosen), None) or \
            (None, "The stick you chose isn't plugged in, or no longer passes the drive checks. Choose it again.")
    if len(sticks) == 1:
        return sticks[0]
    if sticks:
        return None, "More than one USB stick is plugged in. Press Choose... and pick the one for the 360."
    return None, "No FAT32 USB stick found. Plug it in and open it once in your file manager."


def misplaced(top, wanted):
    """[(path on the stick, the right path)] of our files that ended up in another folder: the whole for-the-stick folder
    copied, Apps inside Apps, the launcher's folder at the top, xenon.elf in Apps. Looks four folders deep, and not in Content."""
    right = {rel.lower() for rel in wanted}
    out, todo = [], [(Path(top), ())]
    while todo:
        folder, parts = todo.pop()
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            here = (*parts, entry.name)
            rel = "/".join(here)
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if len(here) < 4 and entry.name.lower() not in ("content", "system volume information"):
                    todo.append((entry, here))
                continue
            if rel.lower() in right:
                continue
            for target in wanted:
                *folders, name = target.split("/")
                same_folder = not folders or (len(here) > 1 and here[-2].lower() == folders[-1].lower())
                if entry.name.lower() == name.lower() and same_folder or (name == "xell.bin" and rel.lower() == name):
                    out.append((rel, target))
    return sorted(out)


def check(folder, wanted):
    """[(ok, line)] comparing the stick with `wanted`, {path on the stick: contents}."""
    top, out = Path(folder), []
    for rel, content in wanted.items():
        try:
            size = (top / rel).stat().st_size
            same = size == len(content) and (top / rel).read_bytes() == content
        except FileNotFoundError:
            out.append((False, f"{rel} is missing."))
            continue
        except OSError as e:
            out.append((False, f"{rel} can't be read ({e.strerror or e})."))
            continue
        if same:
            out.append((True, f"{rel} is the newest one."))
        elif size == len(content) or rel == "xenon.elf":
            out.append((False, f"{rel} is an older build, or the copy is damaged. Copy it again."))
        else:
            out.append((False, f"{rel} is a different file. Copy it again."))
    try:
        names = {p.name.lower(): p.name for p in top.iterdir()}
    except OSError as e:
        return out + [(False, f"The stick can't be read ({e.strerror or e}).")]
    for bad in consoles.XELL_FIRST:
        if bad in names:
            why = "it would rewrite the console's own memory" if bad.startswith("upd") else "XeLL would use it first"
            out.append((False, f"{names[bad]} must not be at the top of the stick: {why}. Remove it before you use the stick."))
    for found, target in misplaced(top, wanted):
        where = "the top of the stick" if "/" not in target else f"the folder {target.rpartition('/')[0]}"
        out.append((False, f"{found} is in the wrong place. It belongs in {where}, as {target}. Move it there, or delete it if "
                           "the right one is already there."))
    launcher = next((rel.rpartition("/")[0] for rel in wanted if rel.endswith("/default.xex")), "")
    if launcher and (top / OLD_LAUNCHER / "default.xex").is_file():
        if (top / launcher / "default.xex").is_file():
            out.append((True, f"{OLD_LAUNCHER} is the same launcher under its earlier name. You can delete that folder."))
        else:
            out.append((False, f"The launcher has a new name, so you can spot it in XeXMenu. Rename the folder {OLD_LAUNCHER} "
                               f"to {launcher.rpartition('/')[2]}, then check again."))
    if any(not ok for ok, _ in out) and shutil.disk_usage(top).free < sum(map(len, wanted.values())):
        out.append((False, "The stick is nearly full: there may be no room for the files."))
    return out


def report(folder, identity, wanted, log):
    """Says in the log whether the stick is ready. True if it is."""
    log(f"Checking {identity}")
    lines = check(folder, wanted)
    for ok, line in lines:
        log(("[OK] " if ok else "[FAIL] ") + line)
    ready = all(ok for ok, _ in lines)
    log("[OK] The stick is ready. Eject it in your file manager before you pull it out." if ready else
        "[FAIL] The stick isn't ready yet. Open the folder, copy what is listed above, and check again.")
    return ready
