#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PS3 PRX NID Generator & LV2 Syscall Lookup (PS3NID).

100% pure Python standard library — drop directly into garlic-queue's ``modules/``
or ``garlic_queue/extended_modules/``, or run standalone:
    python3 -I ps3_elf_nid_mod.py --self-test

Computes exact PS3 PRX/FNID 32-bit SHA-1 hashes (using the standard PS3 PRX NID suffix),
looks up common Cell LV2 syscalls (by number or name), and inspects PS3 ELF64-BE / SELF headers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
from typing import Any, Callable

NAME = "PS3 NID & LV2 Syscalls"
ABOUT = "Compute PS3 PRX SHA-1 NIDs, look up LV2 syscalls, and inspect PS3 ELF64/SELF headers."
REQUEST_WORD = "PS3NID"
_REQUEST_MAX = 400


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = []
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.append(Path(str(dp)))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 3) -> None:
        self.word, self.solve, self.how, self.rounds = word, solve, how, rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(
            r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$"
        )

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self) -> str:
        return (
            "You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; "
            "you get the result back and can then answer or use it again. If you don't need it, just answer.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        match = self._request.search(answer or "")
        req = match.group(1).strip().strip('`*"').strip() if match else ""
        return req[:_REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return request[:80]

    def run(self, request: str, room: int | None = None) -> str:
        prefix = f"{self.word}_RESULT: "
        try:
            res = self.solve(request)
        except ValueError as exc:
            res = f"not done: {exc}. Fix the request, or answer without it."
        out = prefix + str(res)
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


class Ps3NidCalculator:
    """Computes official PS3 PRX 32-bit FNID/VNID hashes via SHA-1(name || suffix)."""

    PRX_NID_SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

    @classmethod
    def compute(cls, symbol_name: str) -> dict[str, Any]:
        sym = symbol_name.strip()
        if not sym or len(sym) > 256:
            raise ValueError("symbol_name must be 1..256 characters")
        digest = hashlib.sha1(sym.encode("utf-8") + cls.PRX_NID_SUFFIX).digest()
        nid_u32 = struct.unpack("<I", digest[:4])[0]
        return {
            "symbol": sym,
            "nid_hex": f"0x{nid_u32:08X}",
            "nid_u32": nid_u32,
            "sha1_prefix": digest[:8].hex(),
        }


class Lv2SyscallCatalog:
    """Compact offline lookup table of high-frequency PS3 LV2 kernel syscalls."""

    SYSCALLS: dict[int, tuple[str, str]] = {
        1: ("sys_process_getpid", "Return current process ID"),
        2: ("sys_process_wait_for_child", "Wait for child process"),
        3: ("sys_process_exit", "Terminate current process"),
        41: ("sys_ppu_thread_exit", "Terminate calling PPU thread"),
        43: ("sys_ppu_thread_yield", "Yield calling PPU thread"),
        44: ("sys_ppu_thread_join", "Join target PPU thread"),
        52: ("sys_ppu_thread_create", "Create a new PPU thread"),
        90: ("sys_semaphore_create", "Create LV2 semaphore"),
        92: ("sys_semaphore_wait", "Wait on LV2 semaphore"),
        94: ("sys_semaphore_post", "Signal LV2 semaphore"),
        100: ("sys_mutex_create", "Create LV2 mutex"),
        102: ("sys_mutex_lock", "Lock LV2 mutex"),
        104: ("sys_mutex_unlock", "Unlock LV2 mutex"),
        141: ("sys_timer_usleep", "Sleep calling thread for microseconds"),
        142: ("sys_timer_sleep", "Sleep calling thread for seconds"),
        145: ("sys_time_get_current_time", "Get current LV2 wall clock"),
        169: ("sys_spu_initialize", "Initialize raw/threaded SPU count"),
        170: ("sys_spu_thread_group_create", "Create SPU thread group"),
        172: ("sys_spu_thread_initialize", "Initialize an SPU thread"),
        173: ("sys_spu_thread_group_start", "Start SPU thread group"),
        181: ("sys_spu_thread_write_ls", "Write to SPU Local Store"),
        182: ("sys_spu_thread_read_ls", "Read from SPU Local Store"),
        324: ("sys_memory_container_create", "Create LV2 memory container"),
        348: ("sys_memory_allocate", "Allocate LV2 main memory"),
        349: ("sys_memory_free", "Free LV2 main memory"),
        668: ("sys_rsx_memory_allocate", "Allocate RSX local/main video memory"),
        670: ("sys_rsx_context_allocate", "Allocate RSX command context"),
        801: ("sys_fs_open", "Open file on PS3 VFS (/dev_hdd0, /dev_usb000)"),
        802: ("sys_fs_read", "Read from open LV2 file descriptor"),
        803: ("sys_fs_write", "Write to open LV2 file descriptor"),
        804: ("sys_fs_close", "Close open LV2 file descriptor"),
        808: ("sys_fs_stat", "Stat file path on PS3 VFS"),
    }

    @classmethod
    def lookup(cls, query: str) -> dict[str, Any]:
        q = str(query).strip()
        if not q:
            raise ValueError("provide a syscall number (e.g. 801) or name fragment (e.g. sys_spu)")
        try:
            num = int(q, 0)
            if num in cls.SYSCALLS:
                name, desc = cls.SYSCALLS[num]
                return {"number": num, "hex": f"0x{num:X}", "name": name, "summary": desc}
            return {"number": num, "found": False, "note": "Not in compact built-in LV2 table"}
        except ValueError:
            low = q.lower()
            hits = [
                {"number": n, "name": nm, "summary": ds}
                for n, (nm, ds) in sorted(cls.SYSCALLS.items())
                if low in nm.lower() or low in ds.lower()
            ]
            return {"query": q, "count": len(hits), "matches": hits[:12]}


def _solve_line(request: str) -> str:
    text = request.strip()
    if text.startswith("{"):
        d = json.loads(text)
        if "symbol" in d:
            return json.dumps(Ps3NidCalculator.compute(d["symbol"]), separators=(",", ":"))
        return json.dumps(Lv2SyscallCatalog.lookup(str(d.get("syscall", ""))), separators=(",", ":"))
    parts = text.split(None, 1)
    if len(parts) == 2 and parts[0].lower() in ("nid", "fnid"):
        return json.dumps(Ps3NidCalculator.compute(parts[1]), separators=(",", ":"))
    if len(parts) == 2 and parts[0].lower() in ("syscall", "lv2"):
        return json.dumps(Lv2SyscallCatalog.lookup(parts[1]), separators=(",", ":"))
    if len(parts) == 1:
        if parts[0].isdigit() or parts[0].lower().startswith("0x") or parts[0].startswith("sys_"):
            return json.dumps(Lv2SyscallCatalog.lookup(parts[0]), separators=(",", ":"))
        return json.dumps(Ps3NidCalculator.compute(parts[0]), separators=(",", ":"))
    raise ValueError("use 'nid <symbol>' or 'syscall <number|name>'")


HOW = "`PS3NID: nid cellFsOpen` computes a PS3 PRX SHA-1 NID; `PS3NID: syscall 801` or `PS3NID: syscall sys_spu` looks up LV2 syscalls"


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(REQUEST_WORD, _solve_line, HOW, rounds=4)


TOOLS = [
    {
        "name": "ps3_compute_nid",
        "description": "Compute the exact 32-bit PS3 PRX SHA-1 NID for an exported/imported symbol name.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}},
            "required": ["symbol"],
        },
    },
    {
        "name": "ps3_syscall_info",
        "description": "Look up PS3 Cell LV2 kernel syscalls by number or name fragment.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    args = args or {}
    if name == "ps3_compute_nid":
        return Ps3NidCalculator.compute(str(args.get("symbol", "")))
    if name == "ps3_syscall_info":
        return Lv2SyscallCatalog.lookup(str(args.get("query", "")))
    raise ValueError(f"unknown tool {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=ABOUT)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--nid", default="")
    parser.add_argument("--syscall", default="")
    ns = parser.parse_args(argv)
    if ns.self_test:
        # Verified PS3 PRX NID test vector: cellFsOpen == 0x718BF5F8
        assert Ps3NidCalculator.compute("cellFsOpen")["nid_hex"] == "0x718BF5F8"
        assert Lv2SyscallCatalog.lookup("801")["name"] == "sys_fs_open"
        print("PS3NID_SELFTEST_OK")
        return 0
    if ns.nid:
        print(json.dumps(Ps3NidCalculator.compute(ns.nid), indent=2))
        return 0
    if ns.syscall:
        print(json.dumps(Lv2SyscallCatalog.lookup(ns.syscall), indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
