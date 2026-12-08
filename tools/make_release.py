#!/usr/bin/env python3
"""Make RELEASE/: the clean copy of garlic-queue that goes to GitHub.

Copies everything except what .gitignore keeps private (your settings, data, caches), then checks the copy:
no caches or archives, nothing personal in console-oracle (its own check_publish), the build check, and the
unit tests. Run it from anywhere:  python3 tools/make_release.py [--out FOLDER] [--words FILE]

--out FOLDER: where to make the copy, for example your local GitHub clone folder (default: RELEASE/ here). Its
.git folder is kept; everything else in it is replaced. It must be empty or an earlier copy of garlic-queue.

--words FILE: a text file of private words (names, folders), one per line; the copy is refused if any of them
appears in a text file. Keep that file outside the project.
The copy is rebuilt from scratch each time. RELEASE/ itself is never published (it's in .gitignore).
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "RELEASE"    # replaced by --out
NEVER = {"RELEASE", ".git"}
BAD_SUFFIXES = {".pyc", ".zip", ".7z", ".rar", ".pkg", ".self", ".elf", ".elf32", ".bin", ".iso", ".xex", ".key"}


def ignore_rules() -> list[str]:
    rules = []
    for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rules.append(line)
    return rules


def ignored(rel: str, is_dir: bool, rules: list[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    for r in rules:
        pat = r.rstrip("/")
        if r.endswith("/") and not is_dir:
            continue
        if pat.startswith("/"):
            if fnmatch.fnmatch(rel, pat[1:]):
                return True
        elif "/" in pat:
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, "*/" + pat):
                return True
        elif fnmatch.fnmatch(name, pat):
            return True
    return False


def copy_tree(rules: list[str]) -> int:
    count = 0
    for dirpath, dirnames, filenames in os.walk(ROOT):
        d = Path(dirpath)
        rel_dir = d.relative_to(ROOT).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        dirnames[:] = sorted(n for n in dirnames
                             if not (rel_dir == "" and n in NEVER) and not ignored(rel_dir + n, True, rules))
        for f in sorted(filenames):
            rel = rel_dir + f
            if ignored(rel, False, rules):
                continue
            dest = OUT / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(d / f, dest)
            count += 1
    return count


def problems_in_copy(words: list[str]) -> list[str]:
    found = []
    for p in sorted(OUT.rglob("*")):
        rel = p.relative_to(OUT).as_posix()
        if p.is_dir():
            if p.name == "__pycache__":
                found.append(f"{rel}: cache folder")
            continue
        if p.suffix.lower() in BAD_SUFFIXES:
            found.append(f"{rel}: binary, archive or key file")
            continue
        if words:
            try:
                text = p.read_text(encoding="utf-8").lower()
            except (UnicodeDecodeError, OSError):
                continue
            for w in words:
                if w in text:
                    found.append(f"{rel}: contains a private word")
                    break
    return found


def run(cmd: list[str], cwd: Path) -> bool:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    print(f"  {'ok ' if r.returncode == 0 else 'BAD'} {' '.join(cmd[2:])}: {tail[0]}")
    return r.returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, help="where to make the copy (default: RELEASE/ in this folder)")
    ap.add_argument("--words", type=Path, help="file of private words to refuse (kept outside the project)")
    args = ap.parse_args()
    words = []
    if args.words:
        words = [w.strip().lower() for w in args.words.read_text(encoding="utf-8").splitlines()
                 if w.strip() and not w.startswith("#")]
    global OUT
    if args.out:
        OUT = args.out.expanduser().resolve()
        if OUT == ROOT or ROOT in OUT.parents and OUT != ROOT / "RELEASE" or OUT in ROOT.parents:
            print("--out must be outside this folder (or RELEASE/ here).")
            return 2
    if OUT.exists():
        kept = [p for p in OUT.iterdir() if p.name != ".git"]
        meta = OUT / "pyproject.toml"
        if kept and not (meta.is_file() and 'name = "garlic-queue"' in meta.read_text(encoding="utf-8")):
            print(f"{OUT} has other files in it and isn't an earlier garlic-queue copy; nothing was changed.")
            return 2
        for p in kept:
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    n = copy_tree(ignore_rules())
    print(f"Copied {n} files to {OUT}.")
    bad = problems_in_copy(words)
    ok = True
    py = sys.executable
    ok &= run([py, "-I", "tools/check_publish.py"], OUT / "console-oracle")
    ok &= run([py, "-I", "tools/check_build.py"], OUT)
    ok &= run([py, "-I", "-m", "unittest", "discover", "-s", "tests"], OUT)
    for cache in list(OUT.rglob("__pycache__")):
        shutil.rmtree(cache, ignore_errors=True)
    if bad:
        print("Not ready to publish:")
        for b in bad:
            print("  " + b)
    if bad or not ok:
        return 1
    print(f"{OUT} is ready to push." + ("" if words else " (No --words file given: private words not checked.)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
