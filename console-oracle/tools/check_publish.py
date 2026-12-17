#!/usr/bin/env python3
"""Run before every push: fails if anything personal would be published.

Checks the files git would publish (or, outside a git repository, every file
not covered by .gitignore's folders) for: home-folder and drive paths, private
IP addresses other than the documented examples, e-mail addresses, files that
must stay private, and long key-like strings in config files.

    python3 tools/check_publish.py
"""
import ipaddress
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIVATE_FILES = {"builder_config.json", "mcp_config.json", "ps3_math_mcp.py", "run_mcp.sh", "build_config.h"}
SKIP_ANYWHERE = {".git", ".runtime", ".local_state", ".ps3dev", ".xenondev", "__pycache__"}
SKIP_TOP = {"build", "source"}  # generated at the top level only; x360/source is real source
# Files the project needs: fail if git would leave any of them out.
MUST_PUBLISH = ["README.md", ".gitignore", "builder_auth.py", "ps3_oracle_core.py", "ps3_builder_web.py",
                "ps3_builder_gui.py", "launch_webui.sh", "launch_gui.sh", "launch_common.sh", "oracle/ops_table.py",
                "oracle/oracle_common.c", "oracle/oracle_common.h", "oracle/sweep.py", "oracle/tvui.c", "oracle/tvui.h",
                "oracle/page.html", "oracle/link.c", "oracle/link.h", "oracle/ps3_pl2303.c", "oracle/ps3_pl2303.h",
                "tools/usb_bridge.py", "tools/bt_bridge.py", "oracle/btlink.c", "oracle/btlink.h", "x360/source/main.c",
                "tools/oracle_client.py", "tools/example_model.py", "tools/check_publish.py",
                "oracle/btadapter.c", "oracle/btadapter.h", "oracle/ps3_btusb.c", "oracle/ps3_btusb.h",
                "oracle/x360_usbbt.c", "tools/test_btadapter.py",
                "x360/peer-pressure/ABOUT.md"]
# Addresses that appear as examples or as the RFC 1918 ranges themselves.
ALLOWED_IPS = {"192.168.1.50", "192.168.1.60", "127.0.0.1", "127.0.0.0", "0.0.0.0", "10.0.0.0", "172.16.0.0", "192.168.0.0",
               "255.255.255.255"}
PATTERNS = [
    ("home folder path", re.compile(r"(/home/[A-Za-z0-9_.-]+|/Users/[A-Za-z0-9_.-]+|[A-Za-z]:\\\\?Users\\\\?[A-Za-z0-9_.-]+)")),
    ("drive or mount path", re.compile(r"(/media/[A-Za-z0-9_.-]+|/mnt/[0-9a-f]{8}-[0-9a-f-]{20,}|/run/media/[A-Za-z0-9_.-]+)")),
    ("e-mail address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
KEYLIKE = re.compile(r"\"(api_key|x360_key|ftp_pass|PS3_API_KEY|X360_API_KEY)\"\s*:\s*\"[^\"]{6,}\"")
EMAIL_OK = {"noreply@anthropic.com"}


def files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
        return [ROOT / line for line in out.splitlines() if line]
    except (OSError, subprocess.CalledProcessError):
        found = []
        for p in ROOT.rglob("*"):
            parts = p.relative_to(ROOT).parts
            if p.is_file() and not (set(parts) & SKIP_ANYWHERE) and not (len(parts) > 1 and parts[0] in SKIP_TOP):
                found.append(p)
        return found


def ignored_project_files() -> list[str]:
    """Project files that .gitignore would keep out of the repository (empty outside git)."""
    try:
        out = subprocess.run(["git", "check-ignore", "--no-index", *MUST_PUBLISH], cwd=ROOT,
                             capture_output=True, text=True)
    except OSError:
        return []
    return [line for line in out.stdout.splitlines() if line]


def main() -> int:
    problems = [f"{f}: needed by the project but ignored by .gitignore, so it would not be published"
                for f in ignored_project_files()]
    for p in files():
        rel = p.relative_to(ROOT).as_posix()
        if p.name in PRIVATE_FILES and not rel.startswith("tools/"):
            problems.append(f"{rel}: private file (it holds keys or addresses); keep it out of git")
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            if p.suffix.lower() in (".pkg", ".self", ".elf", ".elf32", ".bin", ".iso", ".xex",
                                    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".xz", ".zst"):
                problems.append(f"{rel}: binary, archive or console file; don't publish it")
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for label, rx in PATTERNS:
                for m in rx.finditer(line):
                    if label == "e-mail address" and m.group(0) in EMAIL_OK:
                        continue
                    problems.append(f"{rel}:{n}: {label}: {m.group(0)}")
            for m in IP_RE.finditer(line):
                ip = m.group(0)
                try:
                    addr = ipaddress.IPv4Address(ip)
                except ValueError:
                    continue
                if addr.is_private and ip not in ALLOWED_IPS:
                    problems.append(f"{rel}:{n}: private IP address {ip} (use 192.168.1.50 / .60 as examples)")
            if p.suffix == ".json" and KEYLIKE.search(line):
                problems.append(f"{rel}:{n}: looks like a saved key or password")
    if problems:
        print("Not ready to publish:")
        for x in problems:
            print("  " + x)
        return 1
    print("check_publish: nothing personal found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
