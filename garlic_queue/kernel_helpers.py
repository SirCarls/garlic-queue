"""Deterministic kernel-level helpers for PS3 (LV2), Xbox 360 (PPC32 xboxkrnl/XAM),
and Original Xbox (x86 xboxkrnl/NV2A/PIII).

Zero external dependencies, read-only against local tables (`data/xboxkrnl_ordinals.tsv`),
and strictly enforces target isolation so 64-bit Cell LV2, 32-bit Xenon PPC, and
x86 Original Xbox kernel semantics are never mixed.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import struct
from typing import Any

from . import x360_ordinals

_DATA_DIR = Path(__file__).resolve().parent / "data"
_OG_XBOX_TSV = _DATA_DIR / "xboxkrnl_ordinals.tsv"

# PS3 Cell LV2 syscalls (PPU: r11=num, r3..r10=args, r3=ret CELL_OK / CELL_E*)
PS3_LV2_SYSCALLS: dict[int, tuple[str, str, str]] = {
    1: ("sys_process_getpid", "process", "Return current PS3 process ID"),
    2: ("sys_process_wait_for_child", "process", "Wait for child process completion"),
    3: ("sys_process_exit", "process", "Terminate current process with exit code"),
    22: ("sys_process_exit2", "process", "Terminate process and optionally spawn self"),
    41: ("sys_ppu_thread_exit", "thread", "Exit calling PPU thread with status"),
    43: ("sys_ppu_thread_yield", "thread", "Yield PPU thread quantum"),
    44: ("sys_ppu_thread_join", "thread", "Join target PPU thread"),
    48: ("sys_ppu_thread_get_priority", "thread", "Query PPU thread priority"),
    49: ("sys_ppu_thread_set_priority", "thread", "Set PPU thread priority"),
    52: ("sys_ppu_thread_create", "thread", "Create a new PPU thread"),
    90: ("sys_semaphore_create", "sync", "Create LV2 counting semaphore"),
    92: ("sys_semaphore_wait", "sync", "Wait on LV2 semaphore (optional timeout)"),
    94: ("sys_semaphore_post", "sync", "Signal/post LV2 semaphore"),
    95: ("sys_lwmutex_create", "sync", "Create lightweight mutex attribute"),
    100: ("sys_mutex_create", "sync", "Create LV2 mutex"),
    102: ("sys_mutex_lock", "sync", "Acquire LV2 mutex"),
    104: ("sys_mutex_unlock", "sync", "Release LV2 mutex"),
    105: ("sys_cond_create", "sync", "Create condition variable"),
    128: ("sys_event_queue_create", "event", "Create LV2 event queue"),
    130: ("sys_event_queue_receive", "event", "Receive event from LV2 queue"),
    138: ("sys_event_port_create", "event", "Create LV2 event port"),
    140: ("sys_event_port_send", "event", "Send event to bound queue"),
    141: ("sys_timer_usleep", "time", "Sleep calling thread for microseconds"),
    142: ("sys_timer_sleep", "time", "Sleep calling thread for seconds"),
    145: ("sys_time_get_current_time", "time", "Read LV2 timebase wall clock"),
    147: ("sys_time_get_timebase_frequency", "time", "Read Cell timebase ticks/sec (79.8 MHz)"),
    169: ("sys_spu_initialize", "spu", "Configure raw & usable SPU count"),
    170: ("sys_spu_thread_group_create", "spu", "Create SPU thread group"),
    172: ("sys_spu_thread_initialize", "spu", "Initialize SPU thread in group"),
    173: ("sys_spu_thread_group_start", "spu", "Start SPU thread group execution"),
    181: ("sys_spu_thread_write_ls", "spu", "Write bytes into SPU 256 KiB Local Store"),
    182: ("sys_spu_thread_read_ls", "spu", "Read bytes from SPU 256 KiB Local Store"),
    324: ("sys_memory_container_create", "memory", "Create LV2 memory container"),
    330: ("sys_mmapper_allocate_address", "memory", "Reserve virtual address range (256 MiB aligned)"),
    332: ("sys_mmapper_allocate_memory", "memory", "Allocate physical pages for mmapper"),
    334: ("sys_mmapper_map_memory", "memory", "Map allocated pages to reserved EA"),
    348: ("sys_memory_allocate", "memory", "Allocate LV2 user memory pages"),
    349: ("sys_memory_free", "memory", "Free LV2 user memory allocation"),
    352: ("sys_memory_get_user_memory_size", "memory", "Query total & available user RAM"),
    480: ("sys_prx_load_module", "prx", "Load signed/SPRX shared module into process"),
    482: ("sys_prx_start_module", "prx", "Invoke SPRX module start entry"),
    494: ("sys_prx_get_module_list", "prx", "Enumerate loaded PRX module IDs"),
    668: ("sys_rsx_memory_allocate", "rsx", "Allocate RSX main/IOMMU memory"),
    670: ("sys_rsx_context_allocate", "rsx", "Allocate RSX FIFO/command context"),
    674: ("sys_rsx_context_iomap", "rsx", "Map main memory into RSX IO address space"),
    801: ("sys_fs_open", "vfs", "Open file on PS3 VFS (/dev_hdd0, /dev_usb000)"),
    802: ("sys_fs_read", "vfs", "Read bytes from open VFS descriptor"),
    803: ("sys_fs_write", "vfs", "Write bytes to open VFS descriptor"),
    804: ("sys_fs_close", "vfs", "Close open VFS descriptor"),
    805: ("sys_fs_opendir", "vfs", "Open directory handle on PS3 VFS"),
    806: ("sys_fs_readdir", "vfs", "Read directory entry on PS3 VFS"),
    808: ("sys_fs_stat", "vfs", "Stat path on PS3 VFS"),
}

PS3_CELL_ERRORS: dict[int, tuple[str, str]] = {
    0x00000000: ("CELL_OK", "Success"),
    0x80010001: ("CELL_EAGAIN", "Resource temporarily unavailable / try again"),
    0x80010002: ("CELL_EINVAL", "Invalid argument or alignment"),
    0x80010003: ("CELL_ENOSYS", "Syscall or function not implemented"),
    0x80010004: ("CELL_ENOMEM", "Out of LV2 or container memory"),
    0x80010005: ("CELL_ESRCH", "No such thread, process, or object"),
    0x80010006: ("CELL_ENOENT", "No such file or directory"),
    0x80010007: ("CELL_ENOEXEC", "Invalid ELF/SELF/PRX executable format"),
    0x80010009: ("CELL_EACCES", "Permission denied"),
    0x8001000A: ("CELL_EBUSY", "Device or kernel resource busy"),
    0x8001000B: ("CELL_EEXIST", "File or object already exists"),
    0x8001000C: ("CELL_EFAULT", "Bad user pointer or unmapped EA"),
    0x8001000F: ("CELL_EPERM", "Operation not permitted (insufficient LV2/LV1 privilege)"),
    0x80010025: ("CELL_ETIMEDOUT", "Wait or mutex/semaphore operation timed out"),
    0x8001002B: ("CELL_ENOTMOUNTED", "Filesystem device not mounted"),
}

X360_NTSTATUS: dict[int, tuple[str, str]] = {
    0x00000000: ("STATUS_SUCCESS", "Success (NT_SUCCESS=True)"),
    0x00000103: ("STATUS_PENDING", "Async I/O operation pending (NT_SUCCESS=True)"),
    0x80000005: ("STATUS_BUFFER_OVERFLOW", "Warning: caller buffer smaller than full output"),
    0xC0000001: ("STATUS_UNSUCCESSFUL", "Generic kernel failure"),
    0xC0000005: ("STATUS_ACCESS_VIOLATION", "Invalid virtual memory read/write"),
    0xC000000D: ("STATUS_INVALID_PARAMETER", "Invalid parameter passed to xboxkrnl/XAM"),
    0xC000000F: ("STATUS_NO_SUCH_FILE", "Target file does not exist"),
    0xC0000017: ("STATUS_NO_MEMORY", "Insufficient virtual/physical pool memory"),
    0xC0000022: ("STATUS_ACCESS_DENIED", "Privilege/XEX privilege check failed"),
    0xC0000023: ("STATUS_BUFFER_TOO_SMALL", "Caller buffer too small for requested data"),
    0xC0000034: ("STATUS_OBJECT_NAME_NOT_FOUND", "NT object path not found"),
    0xC00000BB: ("STATUS_NOT_SUPPORTED", "Unsupported kernel request"),
}

X360_TRAP_VECTORS: dict[int, tuple[str, str]] = {
    0x600: ("Alignment Exception", "Unaligned load/store or dcbz to non-cacheable memory"),
    0x700: ("Program Exception", "Illegal instruction (e.g. lvsl128/lvsr128 on Xenon), privileged op, or trap"),
    0xF20: ("VMX / AltiVec Unavailable", "Vector unit instruction executed with MSR[VEC]=0"),
}

_KERNEL_PROFILES: dict[str, dict[str, Any]] = {
    "ps3": {
        "target": "ps3",
        "cpu": "Cell BE PPU (64-bit PowerPC) + 6/7 usable SPUs",
        "endian": "big",
        "mode_bits": 64,
        "msr_sf": 1,
        "cache_line_bytes": 128,
        "syscall_abi": "sc instruction; r11=LV2 syscall #, r3..r10=args, r3=CELL_OK/CELL_E* (negative u32/s64)",
        "carry_rule": "64-bit CR0 & XER[CA] (PS3 is NOT authoritative for Xbox 360 32-bit carry ops)",
        "kernel": "LV2 (GameOS) over LV1 hypervisor",
    },
    "x360": {
        "target": "x360",
        "cpu": "Xenon PPE (3x SMT PowerPC cores + VMX128)",
        "endian": "big",
        "mode_bits": 32,
        "msr_sf": 0,
        "cache_line_bytes": 32,
        "l2_cache_line_bytes": 128,
        "syscall_abi": "Direct XEX import thunks to xboxkrnl.exe / xam.xex ordinals; r3..r10=args, r3=NTSTATUS",
        "carry_rule": "32-bit CR0 & XER[CA] (MSR[SF]=0 cleared at boot; dcbz clears 32B vs dcbz128 128B)",
        "kernel": "xboxkrnl.exe + Hypervisor (4-bit security/page checks, encrypted RAM)",
    },
    "xbox": {
        "target": "xbox",
        "cpu": "Intel Pentium III Coppermine (x86-32, x87 + SSE1, NO SSE2/DAZ)",
        "endian": "little",
        "mode_bits": 32,
        "msr_sf": None,
        "cache_line_bytes": 32,
        "syscall_abi": "stdcall/fastcall imports to x86 xboxkrnl.exe ordinals 1..378; 64 MiB retail RAM, NV2A @ 0xFD000000",
        "carry_rule": "x86 EFLAGS CF/OF/ZF/SF/PF + x87 CW (0x027F / 0x0C7F) + SSE1 MXCSR (bit 6 DAZ invalid)",
        "kernel": "xboxkrnl.exe (NT-lite single-address-space kernel, IRQL 0/1/2)",
    },
}


def normalize_kernel_target(target: str) -> str:
    t = (target or "").strip().lower()
    if t in ("ps3", "cell", "lv2"):
        return "ps3"
    if t in ("x360", "xbox360", "xbox 360", "xenon"):
        return "x360"
    if t in ("xbox", "og_xbox", "og-xbox", "original_xbox", "x86"):
        return "xbox"
    raise ValueError(f"Unsupported kernel target {target!r}; choose 'ps3', 'x360', or 'xbox'.")


def _load_og_xbox_ordinals() -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    if not _OG_XBOX_TSV.is_file():
        return out
    for line in _OG_XBOX_TSV.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split("\t")
        if len(parts) < 2:
            continue
        try:
            ord_num = int(parts[0].strip(), 0)
        except ValueError:
            continue
        sym = parts[1].strip()
        note = parts[2].strip() if len(parts) > 2 else "Original Xbox x86 xboxkrnl.exe export"
        out[ord_num] = (sym, note)
    return out


class KernelHelperSuite:
    """Unified OOP kernel-level lookup, status decoding, and architecture guard."""

    _PRX_SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

    def __init__(self) -> None:
        self._og_xbox = _load_og_xbox_ordinals()

    def lookup(self, target: str, query: str) -> dict[str, Any]:
        tgt = normalize_kernel_target(target)
        q = str(query or "").strip()
        if not q:
            raise ValueError("Provide a syscall number/name, ordinal, or symbol.")

        if tgt == "ps3":
            try:
                num = int(q, 0)
                if num in PS3_LV2_SYSCALLS:
                    sym, cat, desc = PS3_LV2_SYSCALLS[num]
                    return {"target": "ps3", "found": True, "syscall": num, "hex": f"0x{num:X}", "symbol": sym, "category": cat, "summary": desc, "mode_bits": 64}
                return {"target": "ps3", "found": False, "syscall": num, "note": "Not in built-in LV2 table"}
            except ValueError:
                low = q.lower()
                hits = [
                    {"syscall": n, "symbol": sym, "category": cat, "summary": desc}
                    for n, (sym, cat, desc) in sorted(PS3_LV2_SYSCALLS.items())
                    if low in sym.lower() or low in desc.lower() or low == cat
                ]
                nid = hashlib.sha1(q.encode("utf-8") + self._PRX_SUFFIX).digest()
                nid_hex = f"0x{struct.unpack('<I', nid[:4])[0]:08X}"
                return {"target": "ps3", "query": q, "found": bool(hits), "matches": hits[:12], "prx_nid_hex": nid_hex}

        if tgt == "x360":
            mod = "xam.xex" if q.lower().startswith("xam") else "xboxkrnl.exe"
            try:
                return {"target": "x360", "mode_bits": 32, **x360_ordinals.lookup_x360_ordinal(q, module=mod)}
            except ValueError:
                low = q.lower()
                hits: list[dict[str, Any]] = []
                for mname, table in x360_ordinals._BUILTIN_X360_ORDINALS.items():
                    for ord_id, info in sorted(table.items()):
                        if low in info["symbol"].lower() or low in info["notes"].lower():
                            hits.append({"module": mname, "ordinal": ord_id, "ordinal_hex": f"0x{ord_id:04X}", **info})
                return {"target": "x360", "mode_bits": 32, "query": q, "found": bool(hits), "matches": hits[:12]}

        # Original Xbox x86
        try:
            ord_num = int(q, 0)
            if ord_num in self._og_xbox:
                sym, note = self._og_xbox[ord_num]
                return {"target": "xbox", "arch": "x86_32_p3", "found": True, "ordinal": ord_num, "ordinal_hex": f"0x{ord_num:04X}", "symbol": sym, "notes": note}
            return {"target": "xbox", "arch": "x86_32_p3", "found": False, "ordinal": ord_num}
        except ValueError:
            low = q.lower()
            hits = [
                {"ordinal": n, "ordinal_hex": f"0x{n:04X}", "symbol": sym, "notes": note}
                for n, (sym, note) in sorted(self._og_xbox.items())
                if low in sym.lower() or low in note.lower()
            ]
            return {"target": "xbox", "arch": "x86_32_p3", "query": q, "found": bool(hits), "matches": hits[:12]}

    def decode_status(self, target: str, code: int | str) -> dict[str, Any]:
        tgt = normalize_kernel_target(target)
        val = int(code, 0) if isinstance(code, str) else int(code)
        u32 = val & 0xFFFFFFFF

        if tgt == "ps3":
            if u32 in PS3_CELL_ERRORS:
                name, desc = PS3_CELL_ERRORS[u32]
                return {"target": "ps3", "code_hex": f"0x{u32:08X}", "name": name, "ok": u32 == 0, "summary": desc}
            return {"target": "ps3", "code_hex": f"0x{u32:08X}", "name": "CELL_UNKNOWN", "ok": (u32 & 0x80000000) == 0, "summary": "Unrecognized LV2 return code"}

        if tgt == "x360":
            if u32 in X360_TRAP_VECTORS:
                name, desc = X360_TRAP_VECTORS[u32]
                return {"target": "x360", "kind": "trap_vector", "code_hex": f"0x{u32:X}", "name": name, "summary": desc}
            if u32 in X360_NTSTATUS:
                name, desc = X360_NTSTATUS[u32]
                return {"target": "x360", "kind": "ntstatus", "code_hex": f"0x{u32:08X}", "name": name, "nt_success": (u32 & 0x80000000) == 0, "summary": desc}
            return {"target": "x360", "kind": "ntstatus", "code_hex": f"0x{u32:08X}", "nt_success": (u32 & 0x80000000) == 0, "summary": "Unknown NTSTATUS or vector"}

        if u32 in X360_NTSTATUS:
            name, desc = X360_NTSTATUS[u32]
            return {"target": "xbox", "kind": "ntstatus", "code_hex": f"0x{u32:08X}", "name": name, "nt_success": (u32 & 0x80000000) == 0, "summary": desc}
        return {"target": "xbox", "kind": "ntstatus", "code_hex": f"0x{u32:08X}", "nt_success": (u32 & 0x80000000) == 0, "summary": "Unknown x86 NTSTATUS"}

    def compare_targets(self, a: str, b: str) -> dict[str, Any]:
        ta = normalize_kernel_target(a)
        tb = normalize_kernel_target(b)
        pa = _KERNEL_PROFILES[ta]
        pb = _KERNEL_PROFILES[tb]
        warnings: list[str] = []
        if {ta, tb} == {"ps3", "x360"}:
            warnings.append("PS3 runs 64-bit MSR[SF]=1 while Xbox 360 runs 32-bit MSR[SF]=0: NEVER use PS3 for 32-bit CR0 or XER[CA] carry, VMX128, or dcbz 32B behavior.")
        if {ta, tb} == {"x360", "xbox"}:
            warnings.append("xboxkrnl.exe ordinals differ completely between Original Xbox (x86-32 LE) and Xbox 360 (Xenon PPC32 BE).")
        if {ta, tb} == {"ps3", "xbox"}:
            warnings.append("PS3 (Cell BE 64-bit) and Original Xbox (x86-32 PIII LE) share no ABI, endianness, or float control-word rules.")
        return {"left": pa, "right": pb, "isolation_warnings": warnings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PS3 / Xbox 360 / Original Xbox kernel lookup & diff helper.")
    parser.add_argument("target", choices=["ps3", "x360", "xbox"])
    parser.add_argument("--lookup", default="")
    parser.add_argument("--status", default="")
    parser.add_argument("--compare", default="")
    args = parser.parse_args(argv)
    suite = KernelHelperSuite()
    if args.compare:
        print(json.dumps(suite.compare_targets(args.target, args.compare), indent=2))
        return 0
    if args.status:
        print(json.dumps(suite.decode_status(args.target, args.status), indent=2))
        return 0
    if args.lookup:
        print(json.dumps(suite.lookup(args.target, args.lookup), indent=2))
        return 0
    print(json.dumps(_KERNEL_PROFILES[normalize_kernel_target(args.target)], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
