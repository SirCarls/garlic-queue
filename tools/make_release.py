#!/usr/bin/env python3
"""Make RELEASE/: the clean copy of garlic-queue that goes to GitHub.

Copies everything except what .gitignore keeps private (your settings, data, caches), then checks the copy:
no caches or archives, nothing personal in console-oracle (its own check_publish), the build check, and the
unit tests. Run it from anywhere:  python3 tools/make_release.py [--out FOLDER] [--words FILE]

--out FOLDER: where to make the copy, for example your local GitHub clone folder (default: RELEASE/ here). Its
.git folder is kept; everything else in it is replaced. It must be empty or an earlier copy of garlic-queue.

--words FILE: a text file of private words (names, folders), one per line; the copy is refused if any of them
appears in a text file. Keep that file outside the project.

--secret-file FILE (any number of times): a file holding a key or password (a .key file, a settings file with
keys). Every value in it (each line, or each text value of a JSON file, 8 characters or more) must not appear in
the copy. The values are only compared, never printed.

--secret-env NAME (any number of times): the same for the value of an environment variable. The usual key
variables (GARLIC_QUEUE_API_KEY, PS3_API_KEY, X360_API_KEY) are always checked when they're set.

The instruction oracle's own settings (builder_config.json: the consoles' keys and the webMAN password) are always
checked too, found by themselves: in console-oracle/ here and in the oracle folder a settings file here names
(oracle_dir). Their keys aren't hex, so the key-like-string check below can't see them. Only the values of fields
named like a key, password, token or secret are taken, so an ordinary value there (a user name) can't block a copy.

Machine details are always checked, without any option: network addresses other than the documented examples,
home-folder and drive paths, e-mail addresses, graphics card model names and long key-like strings.
The copy is rebuilt from scratch each time. RELEASE/ itself is never published (it's in .gitignore).
"""
from __future__ import annotations

import argparse
import fnmatch
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "RELEASE"    # replaced by --out
NEVER = {"RELEASE", ".git", ".runtime", ".garlic_cache", ".local_state", ".ps3dev", ".xenondev"}
BAD_SUFFIXES = {".pyc", ".zip", ".7z", ".rar", ".pkg", ".self", ".elf", ".elf32", ".bin", ".iso", ".xex", ".key", ".docx"}

# Machine details: nothing about the computers this was made on may be published.
# Addresses the docs use as examples, loopback and "any", the private ranges' own names, and public DNS servers.
EXAMPLE_IPS = {"192.168.1.20", "192.168.1.50", "192.168.1.60", "127.0.0.1", "127.0.0.0", "0.0.0.0", "10.0.0.0",
               "172.16.0.0", "192.168.0.0", "255.255.255.255", "8.8.8.8", "1.1.1.1", "62.210.38.117"}
DOCUMENTATION_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
# Things that look like addresses but aren't, per file: (file, text, why).
NOT_ADDRESSES = {("console-oracle/oracle/btadapter.c", "5.2.1.2"): "a section number of the TS 07.10 standard",
                 ("tools/make_release.py", "5.2.1.2"): "this list"}
IP_RE = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)")
# Placeholder names the docs and tests use in example paths.
PLACEHOLDER_USERS = {"you", "jane", "exampleuser", "someone", "user", "username", "name", "me", "public"}
USER_PATH_RE = re.compile(r"(?:/home/|/Users/|/media/|/run/media/|\b[A-Za-z]:\\{1,2}Users\\{1,2})([A-Za-z0-9._-]+)")
UUID_MOUNT_RE = re.compile(r"/mnt/[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,}")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
EMAIL_OK_DOMAINS = {"example.com", "example.org", "example.net", "anthropic.com", "users.noreply.github.com"}
CARD_RE = re.compile(r"(?<![-\w])(?:RTX|GTX|RX|Quadro|Titan|Radeon)[ -]?\d{3,4}\b", re.I)
# A long run of hex digits is a key unless the line (or the two before it) says it's a checksum or a commit.
HEX_RE = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{48,}(?![0-9A-Za-z])")
PIN_WORDS = ("sha", "hash", "checksum", "integrity", "commit", "digest", "pinned")
KEY_VARIABLES = ("GARLIC_QUEUE_API_KEY", "PS3_API_KEY", "X360_API_KEY")
ORACLE_CONFIG = "builder_config.json"     # the instruction oracle's own settings: console keys, webMAN password
SECRET_FIELD = re.compile(r"key|pass|token|secret", re.I)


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


def address_problem(rel: str, text: str) -> str:
    """Why this address mustn't be published, or "" when it may."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return ""                                   # 999.1.2.3 and the like: not an address
    if text in EXAMPLE_IPS or ip.is_loopback or (rel, text) in NOT_ADDRESSES:
        return ""
    if any(ip in net for net in DOCUMENTATION_NETS):
        return ""
    return "a network address (use 192.168.1.50 or another documented example)"


def machine_details(rel: str, text: str, secrets: list[str]) -> list[str]:
    """Everything in one text file that says something about a real computer, a person or a key. Messages name
    the kind and the line, never the value itself (it could be the very thing that mustn't be shown)."""
    found = []
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        where = f"{rel}:{n}"
        for m in IP_RE.finditer(line):
            why = address_problem(rel, m.group(0))
            if why:
                found.append(f"{where}: {why}")
        for m in USER_PATH_RE.finditer(line):
            if m.group(1).lower() not in PLACEHOLDER_USERS:
                found.append(f"{where}: a home-folder or drive path with a real-looking name (use <you>)")
        if UUID_MOUNT_RE.search(line):
            found.append(f"{where}: a drive's mount path")
        for m in EMAIL_RE.finditer(line):
            if m.group(1).lower() not in EMAIL_OK_DOMAINS:
                found.append(f"{where}: an e-mail address")
        if CARD_RE.search(line):
            found.append(f"{where}: a graphics card model name (say what's needed, like '6 GB NVIDIA card')")
        for m in HEX_RE.finditer(line):
            run = m.group(0)
            nearby = " ".join(lines[max(0, n - 3):n]).lower()
            if re.search(r"[a-fA-F]", run) and re.search(r"\d", run) and not any(w in nearby for w in PIN_WORDS):
                found.append(f"{where}: a long key-like string (if it's a checksum, say so on that line)")
    lowered = text
    for i, secret in enumerate(secrets, 1):
        if secret in lowered:
            found.append(f"{rel}: contains a value from secret file {i}")
    return found


def secret_values(paths: list[Path]) -> list[str]:
    """The values in the --secret-file files, read here and only compared, never printed."""
    values = []
    for path in paths:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        found = []
        if data is not None:
            stack = [data]
            while stack:
                item = stack.pop()
                if isinstance(item, dict):
                    stack.extend(item.values())
                elif isinstance(item, list):
                    stack.extend(item)
                elif isinstance(item, str):
                    found.append(item.strip())
        else:
            found = [line.strip() for line in raw.splitlines()]
        values.extend(v for v in found if len(v) >= 8 and not v.startswith("#"))
    return values


def problems_in_copy(words: list[str], secrets: list[str] | None = None) -> list[str]:
    found = []
    for p in sorted(OUT.rglob("*")):
        rel = p.relative_to(OUT).as_posix()
        if rel == ".git" or rel.startswith(".git/"):
            continue        # the clone's own git folder: kept as it is, never part of what this copy publishes
        if p.is_dir():
            if p.name == "__pycache__":
                found.append(f"{rel}: cache folder")
            continue
        if p.suffix.lower() in BAD_SUFFIXES:
            found.append(f"{rel}: binary, archive or key file")
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        found.extend(machine_details(rel, text, secrets or []))
        lowered = text.lower()
        for w in words:
            if w in lowered:
                found.append(f"{rel}: contains a private word")
                break
    return found


def run(cmd: list[str], cwd: Path) -> bool:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    print(f"  {'ok ' if r.returncode == 0 else 'BAD'} {' '.join(cmd[2:])}: {tail[0]}")
    return r.returncode == 0


def oracle_config_files() -> list[Path]:
    """The oracle settings files to check (see the docstring): console-oracle/builder_config.json, and the one in each
    oracle_dir named by this folder's settings files or the user's garlic-queue settings."""
    import tomllib
    settings_files = [ROOT / "settings.toml", ROOT / "garlic-queue.toml"]
    try:
        sys.path.insert(0, str(ROOT))
        from garlic_queue.config import user_config_path
        settings_files.append(user_config_path())
    except Exception:  # noqa: BLE001 - the user's settings are an extra place to look, never a reason to stop
        pass
    found = [ROOT / "console-oracle" / ORACLE_CONFIG]
    for path in settings_files:
        try:
            folder = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("oracle_dir")
        except (OSError, ValueError):
            continue
        if isinstance(folder, str) and folder.strip():
            found.append(Path(folder.strip()).expanduser() / ORACLE_CONFIG)
    unique = []
    for path in found:
        if path.is_file() and path.resolve() not in [u.resolve() for u in unique]:
            unique.append(path)
    return unique


def oracle_secret_values(paths: list[Path]) -> list[str]:
    """The key, password, token and secret values in the oracle's settings files: only compared, never printed."""
    values = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, ValueError):
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for name, value in item.items():
                    if isinstance(value, (dict, list)):
                        stack.append(value)
                    elif isinstance(value, str) and SECRET_FIELD.search(str(name)) and len(value.strip()) >= 8:
                        values.append(value.strip())
            elif isinstance(item, list):
                stack.extend(item)
    return values


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, help="where to make the copy (default: RELEASE/ in this folder)")
    ap.add_argument("--words", type=Path, help="file of private words to refuse (kept outside the project)")
    ap.add_argument("--secret-file", type=Path, action="append", default=[],
                    help="a file holding a key or password; none of its values may appear in the copy")
    ap.add_argument("--secret-env", action="append", default=[], metavar="NAME",
                    help="an environment variable holding a key; its value may not appear in the copy")
    args = ap.parse_args()
    try:
        secrets = secret_values(args.secret_file)
    except OSError as e:
        print(f"--secret-file: can't read {e.filename} ({e.strerror}); nothing was changed.")
        return 2
    oracle_files = oracle_config_files()
    secrets.extend(oracle_secret_values(oracle_files))
    if oracle_files:
        print(f"Also checking the values of {len(oracle_files)} oracle settings file(s) (never shown).")
    for name in (*KEY_VARIABLES, *args.secret_env):
        value = (os.environ.get(name) or "").strip()
        if len(value) >= 8:
            secrets.append(value)
        elif name in args.secret_env:
            print(f"--secret-env: {name} isn't set (or is shorter than 8 characters); nothing was changed.")
            return 2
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
    bad = problems_in_copy(words, secrets)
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
