import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _parse_int(v: Any) -> int:
    return int(v, 0) if isinstance(v, str) else int(v)


def _sign_extend(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val & (sign - 1)) - (val & sign)


def _rotl32(x: int, sh: int) -> int:
    x &= 0xFFFFFFFF
    sh &= 31
    return ((x << sh) | (x >> (32 - sh))) & 0xFFFFFFFF if sh else x


# ============================================================================
# 1. PPC Symbolic Instruction Helper (rlwinm/rlwimi -> C, lis+addi, BO/BI branch)
# ============================================================================
def ppc_mask32(mb: int, me: int) -> int:
    if not (0 <= mb <= 31 and 0 <= me <= 31):
        raise ValueError("mb and me must be in 0..31 (IBM MSB-0)")
    lo = 0xFFFFFFFF >> mb
    hi = (0xFFFFFFFF << (31 - me)) & 0xFFFFFFFF
    return (lo & hi) if mb <= me else ((lo | hi) & 0xFFFFFFFF)


def ppc_rotate_to_c(
    sh: int,
    mb: int,
    me: int,
    op: str = "rlwinm",
    src: str = "x",
    dst: str = "dst",
    test_val: str | None = None,
    dst_val: str = "0x0",
) -> dict:
    """Convert PowerPC rlwinm/rlwimi (IBM MSB-0 sh, mb, me) to exact simplified C."""
    sh &= 31
    mask = ppc_mask32(mb, me)
    inv_mask = (~mask) & 0xFFFFFFFF

    if mask == 0:
        expr = "0u"
    elif sh == 0:
        expr = src if mask == 0xFFFFFFFF else f"({src} & 0x{mask:08x}u)"
    elif (mask & ((1 << sh) - 1)) == 0:
        # Pure left shift (no wrapped bits enter mask)
        shifted = f"({src} << {sh})"
        full_lsh_mask = (0xFFFFFFFF << sh) & 0xFFFFFFFF
        expr = shifted if mask == full_lsh_mask else f"({shifted} & 0x{mask:08x}u)"
    elif (mask >> sh) == 0:
        # Pure logical right shift by (32 - sh)
        rsh = 32 - sh
        shifted = f"((uint32_t){src} >> {rsh})"
        full_rsh_mask = (1 << sh) - 1
        expr = shifted if mask == full_rsh_mask else f"({shifted} & 0x{mask:08x}u)"
    else:
        base = f"rotl32({src}, {sh})"
        expr = base if mask == 0xFFFFFFFF else f"({base} & 0x{mask:08x}u)"

    if op == "rlwimi":
        c_code = f"{dst} = ({dst} & 0x{inv_mask:08x}u) | {expr};"
    elif op == "rlwinm":
        c_code = f"{dst} = {expr};"
    else:
        raise ValueError("op must be 'rlwinm' or 'rlwimi'")

    out = {"op": op, "sh": sh, "mb": mb, "me": me, "mask_hex": f"0x{mask:08x}", "c_expr": expr, "c_stmt": c_code}
    if test_val is not None:
        v = _parse_int(test_val) & 0xFFFFFFFF
        r = _rotl32(v, sh) & mask
        if op == "rlwimi":
            dv = _parse_int(dst_val) & 0xFFFFFFFF
            r = (dv & inv_mask) | r
        out["eval_hex"] = f"0x{r:08x}"
        out["eval_dec"] = r
    return out


def ppc_lis_pair(hi16: str, lo16: str, lo_op: str = "addi") -> dict:
    """Fold lis rD, hi16 + addi/lwz/stw/ori rD, rD, lo16 into exact 32-bit address/value."""
    hi = (_parse_int(hi16) & 0xFFFF) << 16
    lo_raw = _parse_int(lo16)
    if lo_op in ("ori", "oris"):
        res = (hi | (lo_raw & 0xFFFF)) & 0xFFFFFFFF
        eff_lo = lo_raw & 0xFFFF
    else:
        # addi, addis, lwz, stw, lfs, lhz, lbz all sign-extend 16-bit immediate
        eff_lo = _sign_extend(lo_raw & 0xFFFF, 16)
        res = (hi + eff_lo) & 0xFFFFFFFF
    return {
        "hi_shifted": f"0x{hi:08x}",
        "lo_effective": eff_lo,
        "lo_op": lo_op,
        "result_hex": f"0x{res:08x}",
        "result_u32": res,
    }


def ppc_branch_decode(bo: int, bi: int, pc: str = "0x0", disp: int = 0) -> dict:
    """Decode PowerPC bc/bcl/bclr/bcctr BO/BI fields and optional PC-relative branch target."""
    if not (0 <= bo <= 31 and 0 <= bi <= 31):
        raise ValueError("bo and bi must be 0..31")
    cr_field = bi >> 2
    cr_bit = bi & 3
    bit_names = ("lt", "gt", "eq", "so")
    cond_map = {
        (0, True): "blt", (0, False): "bge",
        (1, True): "bgt", (1, False): "ble",
        (2, True): "beq", (2, False): "bne",
        (3, True): "bso", (3, False): "bns",
    }

    ignore_cr = bool(bo & 0x10)
    cond_true = bool(bo & 0x08)
    ignore_ctr = bool(bo & 0x04)
    ctr_zero = bool(bo & 0x02)

    if ignore_cr and ignore_ctr:
        mnemonic = "b (unconditional)"
    elif ignore_cr:
        mnemonic = "bdz" if ctr_zero else "bdnz"
    elif ignore_ctr:
        mnemonic = cond_map[(cr_bit, cond_true)]
    else:
        prefix = "bdz" if ctr_zero else "bdnz"
        suffix = "t" if cond_true else "f"
        mnemonic = f"{prefix}{suffix} cr{cr_field}.{bit_names[cr_bit]}"

    target = (_parse_int(pc) + int(disp)) & 0xFFFFFFFF
    return {
        "bo": bo, "bi": bi,
        "cr": f"cr{cr_field}", "cr_bit": bit_names[cr_bit],
        "mnemonic": mnemonic,
        "target_hex": f"0x{target:08x}",
    }


# ============================================================================
# 2. Game Engine String Hash Verifier
# ============================================================================
def compute_game_hashes(text: str, lowercase: bool = False, target_hex: str = "") -> dict:
    s = text.lower() if lowercase else text
    data = s.encode("utf-8")

    crc32 = zlib.crc32(data) & 0xFFFFFFFF
    crc32_inv = (~crc32) & 0xFFFFFFFF

    fnv1_32 = 0x811C9DC5
    fnv1a_32 = 0x811C9DC5
    fnv1_64 = 0xCBF29CE484222325
    fnv1a_64 = 0xCBF29CE484222325
    djb2 = 5381
    sdbm = 0
    joaat = 0

    for b in data:
        fnv1_32 = ((fnv1_32 * 0x01000193) & 0xFFFFFFFF) ^ b
        fnv1a_32 = ((fnv1a_32 ^ b) * 0x01000193) & 0xFFFFFFFF
        fnv1_64 = ((fnv1_64 * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF) ^ b
        fnv1a_64 = ((fnv1a_64 ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        djb2 = ((djb2 * 33) + b) & 0xFFFFFFFF
        sdbm = (b + (sdbm << 6) + (sdbm << 16) - sdbm) & 0xFFFFFFFF
        joaat = (joaat + b) & 0xFFFFFFFF
        joaat = (joaat + ((joaat << 10) & 0xFFFFFFFF)) & 0xFFFFFFFF
        joaat ^= (joaat >> 6)

    joaat = (joaat + ((joaat << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    joaat ^= (joaat >> 11)
    joaat = (joaat + ((joaat << 15) & 0xFFFFFFFF)) & 0xFFFFFFFF

    hashes = {
        "crc32": f"0x{crc32:08x}",
        "crc32_inv": f"0x{crc32_inv:08x}",
        "fnv1_32": f"0x{fnv1_32:08x}",
        "fnv1a_32": f"0x{fnv1a_32:08x}",
        "fnv1_64": f"0x{fnv1_64:016x}",
        "fnv1a_64": f"0x{fnv1a_64:016x}",
        "djb2": f"0x{djb2:08x}",
        "sdbm": f"0x{sdbm:08x}",
        "joaat": f"0x{joaat:08x}",
    }
    matches = []
    if target_hex:
        tgt = _parse_int(target_hex)
        for k, hv in hashes.items():
            if int(hv, 16) == tgt:
                matches.append(k)
    return {"input": s, "hashes": hashes, "matches": matches}


# ============================================================================
# 3. MSVC Symbol & RTTI Demangler (llvm-undname + pure-Python fallback)
# ============================================================================
_MSVC_PRIM = {
    "X": "void", "D": "char", "C": "signed char", "E": "unsigned char",
    "F": "short", "G": "unsigned short", "H": "int", "I": "unsigned int",
    "J": "long", "K": "unsigned long", "M": "float", "N": "double",
    "O": "long double", "_N": "bool", "_J": "__int64", "_K": "unsigned __int64",
    "PAD": "char*", "PBD": "const char*", "PAX": "void*", "PBX": "const void*",
}
_MSVC_CC = {"A": "__cdecl", "E": "__thiscall", "G": "__stdcall", "I": "__fastcall"}


def _py_demangle_fallback(sym: str) -> str:
    if sym.startswith(".?AV") and sym.endswith("@@"):
        parts = [p for p in sym[4:-2].split("@") if p]
        return f"class {'::'.join(reversed(parts))}"
    if sym.startswith(".?AU") and sym.endswith("@@"):
        parts = [p for p in sym[4:-2].split("@") if p]
        return f"struct {'::'.join(reversed(parts))}"
    if not sym.startswith("?") or "@@" not in sym:
        return sym
    head, tail = sym[1:].split("@@", 1)
    names = [p for p in head.split("@") if p]
    qual = "::".join(reversed(names))
    if len(tail) < 3:
        return qual
    access = {"Q": "public: ", "I": "protected: ", "A": "private: ", "Y": ""}.get(tail[0], "")
    idx = 1
    if tail[0] in ("Q", "I", "A") and idx < len(tail) and tail[idx] in ("A", "B", "E", "U", "S"):
        idx += 1  # storage/const qualifier
    cc = _MSVC_CC.get(tail[idx], "") if idx < len(tail) else ""
    idx += 1 if cc else 0
    rest = tail[idx:]
    # Parse return type + simple params
    types = []
    i = 0
    while i < len(rest) and rest[i] not in ("@", "Z"):
        matched = False
        for k in ("PAD", "PBD", "PAX", "PBX", "_N", "_J", "_K"):
            if rest.startswith(k, i):
                types.append(_MSVC_PRIM[k])
                i += len(k)
                matched = True
                break
        if not matched:
            ch = rest[i]
            types.append(_MSVC_PRIM.get(ch, f"<{ch}>"))
            i += 1
    ret = types[0] if types else "unknown"
    params = ", ".join(types[1:]) if len(types) > 1 else "void"
    cc_str = f"{cc} " if cc else ""
    return f"{access}{ret} {cc_str}{qual}({params})"


def demangle_msvc(symbol: str) -> dict:
    tool = shutil.which("llvm-undname")
    if tool:
        proc = subprocess.run([tool, symbol], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            return {"symbol": symbol, "demangled": proc.stdout.strip(), "backend": "llvm-undname"}
    return {"symbol": symbol, "demangled": _py_demangle_fallback(symbol), "backend": "python-fallback"}


# ============================================================================
# 4. Xbox / Xbox 360 Constants & Verified Kernel Ordinals Lookup
# ============================================================================
# Verified Original Xbox xboxkrnl.exe ordinals (xboxdevwiki)
OG_XBOX_ORDINALS = {
    1: "AvGetSavedDataAddress", 2: "AvSendTVEncoderOption", 3: "AvSetDisplayMode",
    4: "AvSetSavedDataAddress", 5: "DbgBreakPoint", 6: "DbgBreakPointWithStatus",
    7: "DbgLoadImageSymbols", 8: "DbgPrint", 9: "HalReadSMCTrayState",
    10: "DbgPrompt", 11: "DbgUnLoadImageSymbols", 12: "ExAcquireReadWriteLockExclusive",
    13: "ExAcquireReadWriteLockShared", 14: "ExAllocatePool", 15: "ExAllocatePoolWithTag",
    16: "ExEventObjectType", 17: "ExFreePool", 18: "ExInitializeReadWriteLock",
    19: "ExInterlockedAddLargeInteger", 20: "ExInterlockedAddLargeStatistic",
    21: "ExInterlockedCompareExchange64", 22: "ExMutantObjectType",
    23: "ExQueryPoolBlockSize", 24: "ExQueryNonVolatileSetting",
    25: "ExReadWriteRefurbInfo", 26: "ExRaiseException", 27: "ExRaiseStatus",
    28: "ExReleaseReadWriteLock", 29: "ExSaveNonVolatileSetting",
    30: "ExSemaphoreObjectType", 31: "ExTimerObjectType",
    32: "ExfInterlockedInsertHeadList", 33: "ExfInterlockedInsertTailList",
    34: "ExfInterlockedRemoveHeadList", 35: "FscGetCacheSize",
    36: "FscInvalidateIdleBlocks", 37: "FscSetCacheSize",
    38: "HalClearSoftwareInterrupt", 39: "HalDisableSystemInterrupt",
    40: "HalDiskCachePartitionCount", 41: "HalDiskModelNumber",
    42: "HalDiskSerialNumber", 43: "HalEnableSystemInterrupt",
    44: "HalGetInterruptVector", 45: "HalReadSMBusValue",
    46: "HalReadWritePCISpace", 47: "HalRegisterShutdownNotification",
    48: "HalRequestSoftwareInterrupt", 49: "HalReturnToFirmware",
    50: "HalWriteSMBusValue", 51: "InterlockedCompareExchange",
    52: "InterlockedDecrement", 53: "InterlockedIncrement",
    54: "InterlockedExchange", 55: "InterlockedExchangeAdd",
    56: "InterlockedFlushSList", 57: "InterlockedPopEntrySList",
    58: "InterlockedPushEntrySList", 59: "IoAllocateIrp",
    60: "IoBuildAsynchronousFsdRequest", 61: "IoBuildDeviceIoControlRequest",
    62: "IoBuildSynchronousFsdRequest", 63: "IoCheckShareAccess",
    64: "IoCompletionObjectType", 65: "IoCreateDevice", 66: "IoCreateFile",
    67: "IoCreateSymbolicLink", 68: "IoDeleteDevice", 69: "IoDeleteSymbolicLink",
    70: "IoDeviceObjectType", 71: "IoFileObjectType", 72: "IoFreeIrp",
    73: "IoInitializeIrp", 74: "IoInvalidDeviceRequest",
    75: "IoQueryFileInformation", 76: "IoQueryVolumeInformation",
    77: "IoQueueThreadIrp", 78: "IoRemoveShareAccess", 79: "IoSetIoCompletion",
    80: "IoSetShareAccess", 81: "IoStartNextPacket", 82: "IoStartNextPacketByKey",
    83: "IoStartPacket", 84: "IoSynchronousDeviceIoControlRequest",
    85: "IoSynchronousFsdRequest", 86: "IofCallDriver", 87: "IofCompleteRequest",
    88: "KdDebuggerEnabled", 89: "KdDebuggerNotPresent", 90: "IoDismountVolume",
    91: "IoDismountVolumeByName", 156: "KeTickCount", 157: "KeTimeIncrement",
    190: "NtCreateFile", 191: "NtCreateIoCompletion",
}

STATUS_CODES = {
    0x00000000: "STATUS_SUCCESS / S_OK / D3D_OK",
    0x00000001: "S_FALSE",
    0x00000102: "STATUS_TIMEOUT",
    0x00000103: "STATUS_PENDING",
    0x80000005: "STATUS_BUFFER_OVERFLOW",
    0x80000006: "STATUS_NO_MORE_FILES",
    0x80004001: "E_NOTIMPL",
    0x80004005: "E_FAIL",
    0x80070005: "E_ACCESSDENIED",
    0x8007000E: "E_OUTOFMEMORY",
    0x80070057: "E_INVALIDARG",
    0x8876017C: "D3DERR_OUTOFVIDEOMEMORY",
    0x88760868: "D3DERR_DEVICELOST",
    0x88760869: "D3DERR_DEVICENOTRESET",
    0x8876086A: "D3DERR_NOTAVAILABLE",
    0x8876086C: "D3DERR_INVALIDCALL",
    0xC0000001: "STATUS_UNSUCCESSFUL",
    0xC0000002: "STATUS_NOT_IMPLEMENTED",
    0xC0000005: "STATUS_ACCESS_VIOLATION",
    0xC0000008: "STATUS_INVALID_HANDLE",
    0xC000000D: "STATUS_INVALID_PARAMETER",
    0xC000000F: "STATUS_NO_SUCH_FILE",
    0xC0000011: "STATUS_END_OF_FILE",
    0xC0000017: "STATUS_NO_MEMORY",
    0xC0000022: "STATUS_ACCESS_DENIED",
    0xC0000023: "STATUS_BUFFER_TOO_SMALL",
    0xC0000034: "STATUS_OBJECT_NAME_NOT_FOUND",
    0xC0000035: "STATUS_OBJECT_NAME_COLLISION",
    0xC000003A: "STATUS_OBJECT_PATH_NOT_FOUND",
    0xC0000043: "STATUS_SHARING_VIOLATION",
}

D3D_RENDER_STATES = {
    7: "D3DRS_ZENABLE", 8: "D3DRS_FILLMODE", 9: "D3DRS_SHADEMODE",
    14: "D3DRS_ZWRITEENABLE", 15: "D3DRS_ALPHATESTENABLE",
    19: "D3DRS_SRCBLEND", 20: "D3DRS_DESTBLEND", 22: "D3DRS_CULLMODE",
    23: "D3DRS_ZFUNC", 24: "D3DRS_ALPHAREF", 25: "D3DRS_ALPHAFUNC",
    27: "D3DRS_ALPHABLENDENABLE", 28: "D3DRS_FOGENABLE",
    52: "D3DRS_STENCILENABLE", 53: "D3DRS_STENCILFAIL",
    54: "D3DRS_STENCILZFAIL", 55: "D3DRS_STENCILPASS",
    56: "D3DRS_STENCILFUNC", 57: "D3DRS_STENCILREF",
    58: "D3DRS_STENCILMASK", 59: "D3DRS_STENCILWRITEMASK",
    168: "D3DRS_COLORWRITEENABLE", 171: "D3DRS_BLENDOP",
    174: "D3DRS_SCISSORTESTENABLE", 195: "D3DRS_SRGBWRITEENABLE",
}


def _load_optional_ordinals(filename: str) -> dict[int, str]:
    p = HERE / filename
    if not p.is_file():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    return {int(k, 0) if isinstance(k, str) else int(k): str(v) for k, v in raw.items()}


def lookup_xbox_const(category: str, value: str) -> dict:
    """
    category: 'status' (NTSTATUS/HRESULT/D3DERR), 'd3drs' (D3D render state),
    'xbox_ordinal' (Original Xbox xboxkrnl.exe), or 'xbox360_ordinal' (loads ordinals_xbox360.json if present).
    """
    v = _parse_int(value)
    if category == "status":
        v &= 0xFFFFFFFF
        return {"category": category, "hex": f"0x{v:08x}", "name": STATUS_CODES.get(v, "UNKNOWN")}
    if category == "d3drs":
        return {"category": category, "value": v, "name": D3D_RENDER_STATES.get(v, "UNKNOWN")}
    if category == "xbox_ordinal":
        table = dict(OG_XBOX_ORDINALS)
        table.update(_load_optional_ordinals("ordinals_xbox.json"))
        return {"category": category, "ordinal": v, "name": table.get(v, "UNKNOWN (add to ordinals_xbox.json)")}
    if category == "xbox360_ordinal":
        table = _load_optional_ordinals("ordinals_xbox360.json")
        return {"category": category, "ordinal": v, "name": table.get(v, "UNKNOWN (drop ordinals_xbox360.json in bridge dir)")}
    raise ValueError("category must be 'status', 'd3drs', 'xbox_ordinal', or 'xbox360_ordinal'")


# ============================================================================
# 5. XBE (Original Xbox) & XEX2 (Xbox 360) Binary Header / VA<->File Inspector
# ============================================================================
XBE_EP_KEYS = {"retail": 0xA8FC57AB, "debug": 0x94859D4B}
XBE_KT_KEYS = {"retail": 0x5B6D40B6, "debug": 0xEFB1F152, "beta": 0x46437DCD}


def decode_xbe_xor(entry_raw: str = "0x0", thunk_raw: str = "0x0") -> dict:
    ep = _parse_int(entry_raw) & 0xFFFFFFFF
    kt = _parse_int(thunk_raw) & 0xFFFFFFFF
    return {
        "entry_point_candidates": {k: f"0x{(ep ^ m):08x}" for k, m in XBE_EP_KEYS.items()},
        "kernel_thunk_candidates": {k: f"0x{(kt ^ m):08x}" for k, m in XBE_KT_KEYS.items()},
    }


def _read_cstr(data: bytes, off: int, maxlen: int = 64) -> str:
    if off < 0 or off >= len(data):
        return ""
    end = data.find(b"\x00", off, min(len(data), off + maxlen))
    if end == -1:
        end = min(len(data), off + maxlen)
    return data[off:end].decode("ascii", errors="replace")


def inspect_xbe_xex(file_path: str = "", mode: str = "header", query_addr: str = "0x0", entry_raw: str = "0x0", thunk_raw: str = "0x0") -> dict:
    if mode == "xbe_xor":
        return decode_xbe_xor(entry_raw, thunk_raw)

    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")
    data = p.read_bytes()
    magic = data[:4]

    if magic == b"XBEH":
        base_addr, header_size, image_size = struct.unpack_from("<III", data, 0x0104)
        num_secs, sec_hdrs_va = struct.unpack_from("<II", data, 0x011C)
        ep_raw = struct.unpack_from("<I", data, 0x0128)[0]
        kt_raw = struct.unpack_from("<I", data, 0x0154)[0]

        def _pick(raw_val, key_map):
            for build, key in key_map.items():
                cand = raw_val ^ key
                if base_addr <= cand < base_addr + image_size:
                    return {"build": build, "va": f"0x{cand:08x}"}
            return {"build": "unknown", "candidates": {k: f"0x{(raw_val ^ m):08x}" for k, m in key_map.items()}}

        sections = []
        sec_off = sec_hdrs_va - base_addr
        for i in range(num_secs):
            o = sec_off + i * 0x38
            if o + 0x38 > len(data):
                break
            flags, va, vsize, raw_addr, raw_size, name_va = struct.unpack_from("<IIIIII", data, o)
            name = _read_cstr(data, name_va - base_addr)
            sections.append({
                "name": name, "flags": f"0x{flags:08x}",
                "va": f"0x{va:08x}", "vsize": f"0x{vsize:x}",
                "file_off": f"0x{raw_addr:x}", "raw_size": f"0x{raw_size:x}",
                "_va": va, "_vsize": vsize, "_raw": raw_addr, "_rsize": raw_size,
            })

        if mode == "va_to_file":
            q = _parse_int(query_addr) & 0xFFFFFFFF
            for s in sections:
                if s["_va"] <= q < s["_va"] + s["_rsize"]:
                    fo = s["_raw"] + (q - s["_va"])
                    return {"format": "XBE", "section": s["name"], "va": f"0x{q:08x}", "file_off": f"0x{fo:x}"}
            return {"format": "XBE", "va": f"0x{q:08x}", "error": "VA not in raw-backed section"}

        if mode == "file_to_va":
            q = _parse_int(query_addr)
            for s in sections:
                if s["_raw"] <= q < s["_raw"] + s["_rsize"]:
                    va = s["_va"] + (q - s["_raw"])
                    return {"format": "XBE", "section": s["name"], "file_off": f"0x{q:x}", "va": f"0x{va:08x}"}
            return {"format": "XBE", "file_off": f"0x{q:x}", "error": "File offset not in any section"}

        clean_secs = [{k: v for k, v in s.items() if not k.startswith("_")} for s in sections]
        return {
            "format": "XBE",
            "base_addr": f"0x{base_addr:08x}",
            "header_size": f"0x{header_size:x}",
            "image_size": f"0x{image_size:x}",
            "entry_point": _pick(ep_raw, XBE_EP_KEYS),
            "kernel_thunk": _pick(kt_raw, XBE_KT_KEYS),
            "sections": clean_secs,
        }

    if magic == b"XEX2":
        mod_flags, pe_off, _res, sec_off, opt_count = struct.unpack_from(">IIIII", data, 4)
        opt_headers = {}
        entry_point = None
        base_addr = None
        for i in range(opt_count):
            o = 0x18 + i * 8
            if o + 8 > len(data):
                break
            key, val = struct.unpack_from(">II", data, o)
            opt_headers[f"0x{key:08x}"] = f"0x{val:08x}"
            if key == 0x00010100:
                entry_point = f"0x{val:08x}"
            elif key == 0x00010201:
                base_addr = f"0x{val:08x}"
        image_size = struct.unpack_from(">I", data, sec_off + 4)[0] if sec_off + 8 <= len(data) else 0
        return {
            "format": "XEX2",
            "module_flags": f"0x{mod_flags:08x}",
            "pe_data_offset": f"0x{pe_off:x}",
            "security_info_offset": f"0x{sec_off:x}",
            "image_size": f"0x{image_size:x}",
            "base_addr": base_addr,
            "entry_point": entry_point,
            "optional_header_count": opt_count,
            "optional_headers": opt_headers,
        }

    raise ValueError(f"Unrecognized binary magic: {magic!r} (expected b'XBEH' or b'XEX2')")


def register_re_tools(mcp, target: str = "all") -> list[str]:
    """Attach RE/symbolic tools filtered by target ('xbox', 'xbox360', 'all')."""
    registered = []

    if target in ("xbox360", "all"):
        @mcp.tool()
        def ppc_inst_helper(
            mode: str,
            sh: int = 0,
            mb: int = 0,
            me: int = 31,
            op: str = "rlwinm",
            src: str = "x",
            dst: str = "dst",
            test_val: str | None = None,
            hi16: str = "0x0",
            lo16: str = "0x0",
            lo_op: str = "addi",
            bo: int = 12,
            bi: int = 2,
            pc: str = "0x0",
            disp: int = 0,
        ) -> dict:
            """
            Xbox 360 PowerPC symbolic decoder.
            mode='rlwinm': IBM MSB-0 rlwinm/rlwimi -> exact C expression.
            mode='lis_pair': Fold lis hi16 + signed addi/lwz/stw or unsigned ori lo16 -> 32-bit hex.
            mode='branch': Decode PowerPC bc BO/BI fields + PC-relative branch target.
            """
            if mode == "rlwinm":
                return ppc_rotate_to_c(sh, mb, me, op=op, src=src, dst=dst, test_val=test_val)
            if mode == "lis_pair":
                return ppc_lis_pair(hi16, lo16, lo_op=lo_op)
            if mode == "branch":
                return ppc_branch_decode(bo, bi, pc=pc, disp=disp)
            raise ValueError("mode must be 'rlwinm', 'lis_pair', or 'branch'")
        registered.append("ppc_inst_helper")

    @mcp.tool()
    def hash_eval(text: str, lowercase: bool = False, target_hex: str = "") -> dict:
        """Compute CRC32/FNV1/FNV1a(32/64)/DJB2/SDBM/JOAAT hashes for a string and check against target_hex."""
        return compute_game_hashes(text, lowercase=lowercase, target_hex=target_hex)
    registered.append("hash_eval")

    @mcp.tool()
    def msvc_demangle(symbol: str) -> dict:
        """Demangle MSVC C++ symbol or RTTI TypeDescriptor (uses llvm-undname with Python fallback)."""
        return demangle_msvc(symbol)
    registered.append("msvc_demangle")

    @mcp.tool()
    def xbox_const_lookup(category: str, value: str) -> dict:
        """Lookup verified constants: category in ['status', 'd3drs', 'xbox_ordinal', 'xbox360_ordinal']."""
        return lookup_xbox_const(category, value)
    registered.append("xbox_const_lookup")

    @mcp.tool()
    def xbe_xex_inspect(file_path: str = "", mode: str = "header", query_addr: str = "0x0", entry_raw: str = "0x0", thunk_raw: str = "0x0") -> dict:
        """Inspect Original Xbox .xbe or Xbox 360 .xex headers, map VA<->file offsets, or decode XBE XOR keys (mode: header|va_to_file|file_to_va|xbe_xor)."""
        return inspect_xbe_xex(file_path=file_path, mode=mode, query_addr=query_addr, entry_raw=entry_raw, thunk_raw=thunk_raw)
    registered.append("xbe_xex_inspect")

    return registered
