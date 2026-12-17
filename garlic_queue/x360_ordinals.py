"""Xbox 360 (`xboxkrnl.exe` & `xam.xex`) ordinal resolver and XEX header helper.

Pure standard-library module for `garlic-queue`:
1. Resolves Xbox 360 `xboxkrnl.exe` and `xam.xex` import ordinals (accepting decimal
   or hex such as `0x0059` or `0x0266`) from a built-in table plus optional TSV/JSON
   files—without confusing them with Original Xbox x86 `xboxkrnl.exe` ordinals.
2. Inspects `XEX1` / `XEX2` binary headers (big-endian Xbox 360 executables) from bytes
   or files without executing untrusted images.
"""
from __future__ import annotations

import argparse
import json
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Representative Xbox 360 `xboxkrnl.exe` and `xam.xex` ordinals (hex/int ordinal -> metadata)
_BUILTIN_X360_ORDINALS: dict[str, dict[int, dict[str, str]]] = {
    "xboxkrnl.exe": {
        0x0059: {"symbol": "KeDebugMonitorData", "notes": "Pointer to kernel debug monitor data block (4B/struct)"},
        0x0096: {"symbol": "ExCreateThread", "notes": "Create Xbox 360 kernel/title thread"},
        0x00B8: {"symbol": "ExGetXConfigSetting", "notes": "Read XConfig category/setting (e.g. AV region, language, country)"},
        0x012B: {"symbol": "NtAllocateVirtualMemory", "notes": "Allocate guest virtual memory pages"},
        0x012F: {"symbol": "NtCreateFile", "notes": "Open or create a file/device object in NT object namespace"},
        0x013C: {"symbol": "NtQueryInformationFile", "notes": "Query file information class"},
        0x01C8: {"symbol": "RtlInitAnsiString", "notes": "Initialize ANSI_STRING structure from C string"},
        0x0266: {"symbol": "KeCertMonitorData", "notes": "Pointer to kernel certificate monitor data block"},
        0x0293: {"symbol": "XexCheckExecutablePrivilege", "notes": "Test XEX system privilege bit mask"},
        0x0294: {"symbol": "XexGetModuleHandle", "notes": "Resolve module handle by name (or current executable)"},
        0x0295: {"symbol": "XexGetModuleSection", "notes": "Look up named PE/XEX section address and size"},
        0x0298: {"symbol": "XexLoadImage", "notes": "Load an XEX module image"},
        0x029A: {"symbol": "XexUnloadImage", "notes": "Unload a previously loaded XEX module"},
        0x02A3: {"symbol": "HalReturnToFirmware", "notes": "Reboot or return from Xbox 360 firmware routine"},
    },
    "xam.xex": {
        0x01F4: {"symbol": "XamUserGetXUID", "notes": "Retrieve user XUID for sign-in slot 0..3"},
        0x01F6: {"symbol": "XamUserGetSigninState", "notes": "Query sign-in state (signed out, local, live)"},
        0x01F8: {"symbol": "XamUserGetSigninInfo", "notes": "Read X_USER_SIGNIN_INFO structure for slot"},
        0x0202: {"symbol": "XamUserGetName", "notes": "Read ANSI user profile name"},
        0x0204: {"symbol": "XamUserGetGamerTag", "notes": "Read wide-char gamertag string"},
        0x025E: {"symbol": "XamShowMessageBoxUI", "notes": "Display system message box UI"},
        0x02F8: {"symbol": "XamContentCreateEnumerator", "notes": "Create content enumerator for HDD/ODD/USB"},
        0x0318: {"symbol": "XamInputGetCapabilities", "notes": "Query XInput controller capabilities"},
        0x0319: {"symbol": "XamInputGetState", "notes": "Poll XInput controller button/thumbstick state"},
        0x031A: {"symbol": "XamInputSetState", "notes": "Set XInput rumble/vibration motors"},
        0x0386: {"symbol": "XamNotifyCreateListener", "notes": "Create system notification listener handle"},
        0x0387: {"symbol": "XNotifyGetNext", "notes": "Dequeue next pending XAM system notification"},
    },
}


@dataclass(frozen=True)
class XexHeaderSummary:
    """Summary of an Xbox 360 XEX1 / XEX2 header."""

    magic: str
    endian: str
    module_flags_hex: str
    security_offset_hex: str
    optional_header_count: int
    optional_header_keys_hex: tuple[str, ...]
    notes: tuple[str, ...]


def normalize_module_name(module: str) -> str:
    """Normalize Xbox 360 module name to 'xboxkrnl.exe' or 'xam.xex' (or lowercase name)."""
    cleaned = (module or "").strip().lower().replace("\\", "/")
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    if cleaned in ("xboxkrnl", "xboxkrnl.exe", "krnl", "kernel"):
        return "xboxkrnl.exe"
    if cleaned in ("xam", "xam.xex"):
        return "xam.xex"
    return cleaned or "xboxkrnl.exe"


def parse_ordinal(ordinal: int | str) -> int:
    """Parse an integer or hex string ordinal (e.g., 89, '89', '0x0059', '1F4') into an int."""
    if isinstance(ordinal, int):
        val = ordinal
    else:
        s = str(ordinal).strip()
        if not s:
            raise ValueError("Empty Xbox 360 ordinal.")
        if s.lower().startswith("0x"):
            val = int(s, 16)
        elif any(c in "abcdefABCDEF" for c in s):
            val = int(s, 16)
        else:
            val = int(s, 10)
    if val < 0 or val > 0xFFFF:
        raise ValueError(f"Xbox 360 ordinal out of range: {ordinal!r}")
    return val


def lookup_x360_ordinal(
    ordinal: int | str,
    *,
    module: str = "xboxkrnl.exe",
    extra_map: dict[int, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Look up an Xbox 360 ordinal for `xboxkrnl.exe` or `xam.xex`."""
    ord_num = parse_ordinal(ordinal)
    mod_norm = normalize_module_name(module)
    table = dict(_BUILTIN_X360_ORDINALS.get(mod_norm, {}))
    if extra_map:
        for k, v in extra_map.items():
            table[parse_ordinal(k)] = v

    entry = table.get(ord_num)
    return {
        "module": mod_norm,
        "ordinal": ord_num,
        "ordinal_hex": f"0x{ord_num:04X}",
        "found": entry is not None,
        "symbol": entry.get("symbol", "") if entry else "",
        "notes": entry.get("notes", "Unknown Xbox 360 ordinal; check full xboxkrnl/XAM symbol table.") if entry else "",
        "arch_note": "Xbox 360 PPC32 big-endian import (do not confuse with Original Xbox x86 xboxkrnl ordinals).",
    }


def inspect_xex_bytes(data: bytes) -> XexHeaderSummary:
    """Inspect a big-endian XEX1 or XEX2 binary header from raw bytes."""
    if len(data) < 0x18:
        raise ValueError("XEX buffer too short (< 24 bytes).")
    magic_bytes = data[0:4]
    if magic_bytes not in (b"XEX1", b"XEX2"):
        raise ValueError(f"Not an XEX1/XEX2 binary (magic={magic_bytes!r}).")

    magic = magic_bytes.decode("ascii")
    module_flags, sec_off, opt_count = struct.unpack_from(">III", data, 4)
    keys: list[str] = []
    max_keys = min(opt_count, (len(data) - 0x18) // 8)
    for i in range(max_keys):
        key_val, _val_or_off = struct.unpack_from(">II", data, 0x18 + i * 8)
        keys.append(f"0x{key_val:08X}")

    notes = [
        "Xbox 360 XEX header is big-endian; optional headers start at offset 0x18 (8 bytes each: key + value/offset)."
    ]
    if opt_count > max_keys:
        notes.append(f"Header declares {opt_count} optional headers, but only {max_keys} fit in provided buffer.")

    return XexHeaderSummary(
        magic=magic,
        endian="big",
        module_flags_hex=f"0x{module_flags:08X}",
        security_offset_hex=f"0x{sec_off:08X}",
        optional_header_count=opt_count,
        optional_header_keys_hex=tuple(keys),
        notes=tuple(notes),
    )


def inspect_xex_file(path: Path | str) -> XexHeaderSummary:
    """Read only the first 4096 bytes of an .xex file and inspect its XEX1/XEX2 header."""
    p = Path(path)
    with p.open("rb") as f:
        return inspect_xex_bytes(f.read(4096))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Xbox 360 xboxkrnl/XAM ordinal lookup and XEX header inspector.")
    parser.add_argument("--module", default="xboxkrnl.exe", help="xboxkrnl.exe or xam.xex")
    parser.add_argument("--ordinal", default="", help="Ordinal in decimal or hex (e.g. 0x0059 or 0x01F8)")
    parser.add_argument("--xex", default="", help="Path to .xex file")
    args = parser.parse_args(argv)

    out: dict[str, Any] = {}
    if args.ordinal:
        out["ordinal"] = lookup_x360_ordinal(args.ordinal, module=args.module)
    if args.xex:
        out["xex_header"] = asdict(inspect_xex_file(args.xex))
    if not out:
        parser.print_help()
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
