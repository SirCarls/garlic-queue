"""Console Import Ordinal (OG Xbox / Xbox 360) & PS3 PRX SHA-1 NID Resolver."""
from __future__ import annotations

import argparse
import hashlib
import json
import struct

PS3_NID_SUFFIX = bytes.fromhex("6759659904250490566427499489741A")

X360_KRNL_ORDINALS: dict[int, str] = {
    1: "DbgBreakPoint",
    3: "DbgPrint",
    13: "ExCreateThread",
    14: "ExTerminateThread",
    40: "KeBugCheck",
    77: "KeDelayExecutionThread",
    102: "KeQueryPerformanceCounter",
    103: "KeQueryPerformanceFrequency",
    132: "KeSetEvent",
    157: "KeWaitForSingleObject",
    205: "MmAllocatePhysicalMemoryEx",
    213: "MmFreePhysicalMemory",
    220: "MmGetPhysicalAddress",
    299: "RtlInitAnsiString",
    300: "RtlInitUnicodeString",
    404: "VdDisplayFatalError",
    442: "VdSwap",
}

X360_XAM_ORDINALS: dict[int, str] = {
    400: "XamInputGetCapabilities",
    401: "XamInputGetState",
    402: "XamInputSetState",
    522: "XamUserGetName",
    526: "XamUserGetSigninState",
    651: "XamNotifyCreateListener",
}


class OrdinalsAndNidsResolver:
    @staticmethod
    def ps3_compute_nid(symbol_name: str) -> str:
        """Computes standard PS3 PRX export NID: first 4 bytes (LE u32) of SHA-1(name + Sony suffix)."""
        digest = hashlib.sha1(symbol_name.encode("utf-8") + PS3_NID_SUFFIX).digest()
        nid = struct.unpack("<I", digest[:4])[0]
        return f"0x{nid:08X}"

    @staticmethod
    def lookup_x360(module: str, ordinal: int) -> dict[str, object]:
        m = module.strip().lower()
        table = X360_XAM_ORDINALS if "xam" in m else X360_KRNL_ORDINALS
        return {"module": module, "ordinal": ordinal, "name": table.get(ordinal, "UNKNOWN_ORDINAL")}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Resolve Xbox 360 ordinals and compute PS3 PRX NIDs.")
    p.add_argument("--ps3-nid", default="")
    p.add_argument("--x360-ord", type=int, default=None)
    p.add_argument("--module", default="xboxkrnl.exe")
    a = p.parse_args()
    r = OrdinalsAndNidsResolver()
    if a.ps3_nid:
        print(json.dumps({"symbol": a.ps3_nid, "nid": r.ps3_compute_nid(a.ps3_nid)}, indent=2))
    elif a.x360_ord is not None:
        print(json.dumps(r.lookup_x360(a.module, a.x360_ord), indent=2))
    else:
        print(json.dumps({"x360_krnl_count": len(X360_KRNL_ORDINALS), "x360_xam_count": len(X360_XAM_ORDINALS), "sample_nid_sys_process_exit": r.ps3_compute_nid("sys_process_exit")}, indent=2))
