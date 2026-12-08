"""Three local helpers for porting 32-bit console code, offered to agent apps as MCP tools (mcp_server.py).

x87_eval      runs one x87 instruction on this PC's own FPU with a chosen control word (real hardware: the Original
              Xbox's Pentium III has the same x87 unit). A tiny C program (native/x87_oracle.c) is built for it the
              first time, with the PC's own gcc or clang, into garlic-queue's data folder.
mem32_to_64   32-bit guest addresses to 64-bit host ones, and C struct layouts on 32-bit vs 64-bit. Pure Python.
vmx128_eval   a software model of a few Xbox 360 VMX128 instructions, following the semantics the Xenia emulator
              and the ReXGlue recompiler implement (and XNAMath's documented intrinsics). It is not hardware: for the
              real bits, run the instruction on an Xbox 360 with the instruction oracle (oracle_exec).

Every result is short (one line of JSON or a small table), because small local models call these too.
"""
import hashlib
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from .console_ask import RequestError, f32_to_f64_bits, float_bits, vector_bits

NATIVE = Path(__file__).resolve().parent / "native"


# =========================================================================== x87_eval
X87_OPS = {"add": "add", "sub": "sub", "mul": "mul", "div": "div", "sqrt": "sqrt", "sin": "sin", "cos": "cos",
           "atan2": "atan2", "fstps": "fstps", "f32": "fstps", "fistp": "fistp", "fistpll": "fistpll"}
TWO_INPUTS = {"add", "sub", "mul", "div", "atan2"}
PRECISION = {0: "24-bit", 1: "reserved", 2: "53-bit", 3: "64-bit"}
ROUNDING = {0: "nearest", 1: "down", 2: "up", 3: "toward zero"}
STATUS_FLAGS = ((0x01, "invalid"), (0x02, "denormal"), (0x04, "divide-by-zero"), (0x08, "overflow"),
                (0x10, "underflow"), (0x20, "inexact"), (0x40, "stack fault"))
X86 = {"x86_64", "amd64", "i386", "i486", "i586", "i686", "x86"}
CPU_MAKERS = {"GenuineIntel": "Intel", "AuthenticAMD": "AMD", "HygonGenuine": "Hygon", "CentaurHauls": "VIA",
              "__Shanghai__": "Zhaoxin"}   # the helper prints spaces as _


def f64_to_x80(bits):
    """A double's bits as an 80-bit extended value (sign+exponent, mantissa), exactly: denormals normalized, NaN
    payloads (signaling ones too) kept."""
    sign = (bits >> 63) << 15
    exponent, fraction = (bits >> 52) & 0x7FF, bits & ((1 << 52) - 1)
    if exponent == 0x7FF:
        return sign | 0x7FFF, (1 << 63) | (fraction << 11)
    if exponent == 0:
        if fraction == 0:
            return sign, 0
        n = fraction.bit_length()
        return sign | (n - 1075 + 16383), fraction << (64 - n)
    return sign | (exponent - 1023 + 16383), (1 << 63) | (fraction << 11)


def x87_input(text):
    """(sign+exponent, mantissa) from a decimal, or 0x and 16 (double), 8 (single) or 20 (80-bit) hex digits."""
    text = str(text).strip().lower()
    digits = text[2:] if text.startswith("0x") else ""
    if len(digits) == 20 and all(c in "0123456789abcdef" for c in digits):
        return int(digits[:4], 16), int(digits[4:], 16)
    return f64_to_x80(float_bits(text))


def x87_operand(text):
    """(width, hex bits) for the helper, at the input's own width as a game's code loads it: 0x + 8 hex digits is a
    float (flds), 16 a double (fldl), 20 an 80-bit value (fldt); a decimal number is a double."""
    text = str(text).strip().lower()
    digits = text[2:] if text.startswith("0x") else ""
    if digits and all(c in "0123456789abcdef" for c in digits) and len(digits) in (8, 16, 20):
        return {8: 32, 16: 64, 20: 80}[len(digits)], digits
    return 64, f"{float_bits(text):016x}"


def x87_supported():
    return platform.machine().lower() in X86


def _compiler():
    for name in (os.environ.get("CC"), "cc", "gcc", "clang"):
        if name and shutil.which(name):
            return shutil.which(name)
    return None


def x87_buildable(settings):
    """Whether x87_eval can run here: its helper is built already, or a C compiler is there to build it."""
    try:
        digest = hashlib.sha256((NATIVE / "x87_oracle.c").read_bytes()).hexdigest()[:12]
    except OSError:
        return False
    built = Path(settings.data_path) / "native" / f"x87_oracle-{digest}{'.exe' if sys.platform == 'win32' else ''}"
    return built.is_file() or _compiler() is not None


def native_program(settings, name, extra_flags=()):
    """The built helper program `name` (from native/<name>.c), building it first if needed. Kept in the data
    folder (the install folder may be read-only) under a name with the source's hash, so an update rebuilds it."""
    source = NATIVE / f"{name}.c"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    folder = Path(settings.data_path) / "native"
    program = folder / f"{name}-{digest}{'.exe' if sys.platform == 'win32' else ''}"
    if program.is_file():
        return program
    compiler = _compiler()
    if not compiler:
        raise RuntimeError(f"{name} needs a C compiler (gcc or clang) the first time, to build its helper")
    folder.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=folder, prefix=f".{name}-", suffix=program.suffix)
    os.close(handle)
    try:
        done = subprocess.run([compiler, "-O2", *extra_flags, str(source), "-o", temp],
                              capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise RuntimeError(f"building {name} failed: {(done.stderr or done.stdout).strip()[:400]}")
        os.replace(temp, program)                 # whole file or nothing, even with two calls at once
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return program


def _status(sw):
    words = [word for bit, word in STATUS_FLAGS if sw & bit]
    if sw & 0x20 and sw & 0x200:
        words.append("rounded up")
    return ", ".join(words) or "none"


def _double(bits):
    value = struct.unpack(">d", struct.pack(">Q", bits))[0]
    return repr(value) if not math.isnan(value) else "nan"


def x87_eval(settings, op, a, b="0.0", cw_hex="0x027F", run=subprocess.run):
    """One x87 instruction on this PC's FPU. Returns a dict for the tool's one-line JSON answer."""
    op_name = X87_OPS.get(str(op).strip().lower())
    if not op_name:
        raise ValueError("op is one of: " + ", ".join(sorted(set(X87_OPS.values()))))
    if not x87_supported():
        raise ValueError(f"x87_eval needs an x86 PC (this one is {platform.machine() or 'unknown'})")
    try:
        cw = int(str(cw_hex).strip(), 16) if str(cw_hex).strip() else 0x027F
        if not 0 <= cw <= 0xFFFF:
            raise ValueError
    except ValueError:
        raise ValueError("cw_hex is a 16-bit control word in hex, such as 0x027F (Original Xbox games) or "
                         "0x037F (64-bit precision)") from None
    if (cw >> 8) & 3 == 1:
        raise ValueError("precision control 01 is reserved on the x87 (no compiler or game uses it): use 0x007F "
                         "(24-bit), 0x027F (53-bit) or 0x037F (64-bit)")
    try:
        w_a, a_bits = x87_operand(a)
        w_b, b_bits = x87_operand(b if b not in (None, "") else "0.0")
    except RequestError as e:
        raise ValueError(str(e)) from None
    program = native_program(settings, "x87_oracle")
    done = run([str(program), op_name, str(w_a), a_bits, str(w_b), b_bits, f"{cw:x}"],
               capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise RuntimeError(f"the x87 helper failed: {(done.stderr or done.stdout).strip()[:200]}")
    out = dict(pair.split("=", 1) for pair in done.stdout.split())
    used = cw | 0x3F
    result = {"op": op_name, "cw": f"0x{used:04x}",
              "mode": f"{PRECISION[(used >> 8) & 3]} precision, round {ROUNDING[(used >> 10) & 3]}"}
    if "f64" in out:
        bits = int(out["f64"], 16)
        result.update(result=_double(bits), hex=f"0x{bits:016x}", x80=f"0x{out['r80']}",
                      sw=f"0x{out['sw']}", flags=_status(int(out["sw"], 16)))
        if op_name in ("sin", "cos", "atan2"):
            maker = CPU_MAKERS.get(out.get("cpu", ""), out.get("cpu", "unknown"))
            result["note"] = (f"computed by this PC's {maker} x87: an approximation whose last bits can differ from "
                              "the Original Xbox's Intel Pentium III" if maker != "Intel" else
                              "an approximation: the last bits can differ between Intel generations, so the "
                              "Original Xbox's Pentium III may differ")
        if int(out["sw"], 16) & 0x400 and op_name in ("sin", "cos"):
            result["note"] = "input out of range (|a| >= 2^63): the FPU left it unchanged"
    elif "f32" in out:
        bits = int(out["f32"], 16)
        result.update(result=_double(f32_to_f64_bits(bits)), hex=f"0x{bits:08x}", sw=f"0x{out['sw']}",
                      flags=_status(int(out["sw"], 16)))
    else:
        width = 32 if "i32" in out else 64
        bits = int(out["i32" if width == 32 else "i64"], 16)
        value = bits - (1 << width) if bits >> (width - 1) else bits
        result.update(result=str(value), hex=f"0x{bits:0{width // 4}x}", sw=f"0x{out['sw']}",
                      flags=_status(int(out["sw"], 16)))
    if cw != used:
        result["cw_note"] = "exception mask bits were set so nothing traps"
    if op_name not in TWO_INPUTS and b not in (None, "", "0.0", "0"):
        result["b_note"] = f"{op_name} uses only a"
    return result


# =========================================================================== mem32_to_64
SIZES = {"i8": 1, "u8": 1, "i16": 2, "u16": 2, "i32": 4, "u32": 4, "i64": 8, "u64": 8, "f32": 4, "f64": 8}
FIELD_TYPE = re.compile(r"^(i8|u8|i16|u16|i32|u32|i64|u64|f32|f64|ptr)((?:\[\d+\])*)$")


def _int(value, name, bits=64):
    try:
        number = value if isinstance(value, int) and not isinstance(value, bool) else int(str(value).strip(), 0)
    except ValueError:
        raise ValueError(f"{name} is a number: decimal or 0x hex") from None
    if not -(1 << bits) < number < (1 << bits):
        raise ValueError(f"{name} doesn't fit in {bits} bits")
    return number


def translate_address(guest_addr, offset=0, host_base=0, mask=0xFFFFFFFF):
    """(guest + offset) wrapped to 32 bits, ANDed with mask (0x1FFFFFFF drops mirror bits), plus host_base."""
    wrapped = (_int(guest_addr, "guest_addr", 33) + _int(offset, "offset", 33)) & 0xFFFFFFFF
    masked = wrapped & _int(mask, "mask", 32) & 0xFFFFFFFF
    host = (_int(host_base, "host_base") + masked) & 0xFFFFFFFFFFFFFFFF
    return {"wrapped_guest32": f"0x{wrapped:08x}", "masked_guest32": f"0x{masked:08x}", "host64": f"0x{host:016x}"}


def parse_fields(fields):
    """[[name, type], ...] or "name:type, name:type" -> [(name, base type, element count)]."""
    if isinstance(fields, str):
        fields = [part.split(":", 1) for part in re.split(r"[,;\n]", fields) if part.strip()]
    if not isinstance(fields, list) or not fields:
        raise ValueError("fields is a list of [name, type] pairs, such as [[\"next\", \"ptr\"], [\"id\", \"u32\"]]")
    out = []
    for item in fields:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"{item!r}: each field is [name, type]")
        name, typ = str(item[0]).strip(), str(item[1]).strip().lower().replace(" ", "")
        m = FIELD_TYPE.match(typ)
        if not name or not m:
            raise ValueError(f"{name or '?'}: type {item[1]!r} isn't one of i8 u8 i16 u16 i32 u32 i64 u64 f32 f64 "
                             "ptr, or an array of one such as u8[16]")
        count = 1
        for n in re.findall(r"\d+", m.group(2)):
            count *= int(n)
        out.append((name, m.group(1), count))
    if len(out) > 200:
        raise ValueError("at most 200 fields")
    return out


def struct_layout(fields, pointer_size, pack=0):
    """[(offset, size)] for each field and (total size, alignment), with MSVC's rules: each type aligned to its
    own size (8-byte types to 8 on both the 360's PowerPC and x86), capped by #pragma pack."""
    offset, alignment, rows = 0, 1, []
    for _, base, count in fields:
        size = pointer_size if base == "ptr" else SIZES[base]
        align = min(size, pack) if pack else size
        offset = -(-offset // align) * align
        rows.append((offset, size * count))
        offset += size * count
        alignment = max(alignment, align)
    return rows, (-(-offset // alignment) * alignment, alignment)


def compare_structs(fields, pack=0):
    fields = parse_fields(fields)
    pack = _int(pack or 0, "pack", 8)
    if pack not in (0, 1, 2, 4, 8, 16):
        raise ValueError("pack is 1, 2, 4, 8 or 16 (or 0 for none)")
    rows32, (size32, align32) = struct_layout(fields, 4, pack)
    rows64, (size64, align64) = struct_layout(fields, 8, pack)
    width = max(5, max(len(name) for name, _, _ in fields))
    lines = [f"{'field':<{width}}  type      off32  off64  moved"]
    moved = 0
    for (name, base, count), (o32, s32), (o64, s64) in zip(fields, rows32, rows64):
        typ = base + (f"[{count}]" if count > 1 else "")
        note = ""
        if o64 != o32:
            moved += 1
            note = f"+{o64 - o32}"
        if s64 != s32:
            note += (" " if note else "") + f"size {s32}->{s64}"
        lines.append(f"{name:<{width}}  {typ:<8}  {o32:>5}  {o64:>5}  {note}")
    lines.append(f"size: {size32} (align {align32}) on 32-bit, {size64} (align {align64}) on 64-bit; "
                 f"{moved} field{'s' if moved != 1 else ''} moved" + (f"; pack {pack}" if pack else ""))
    return "\n".join(lines)


# =========================================================================== vmx128_eval
VMX_OPS = {"vmsum3fp": "vmsum3fp", "vmsum3fp128": "vmsum3fp", "vmsum4fp": "vmsum4fp", "vmsum4fp128": "vmsum4fp",
           "vpermwi128": "vpermwi128", "vpermwi": "vpermwi128", "vrlimi128": "vrlimi128", "vrlimi": "vrlimi128",
           "vpkd3d_d3dcolor": "vpkd3d_d3dcolor", "vupkd3d_d3dcolor": "vupkd3d_d3dcolor"}
DEFAULT_NAN = 0x7FC00000


def lanes(value, name):
    """A vector argument as four 32-bit words, lane 0 (x) first."""
    try:
        bits = vector_bits(str(value))
    except RequestError as e:
        raise ValueError(f"{name}: {e}") from None
    return [(bits >> (96 - 32 * i)) & 0xFFFFFFFF for i in range(4)]


def _f(word):
    return struct.unpack(">f", struct.pack(">I", word))[0]


def _is_nan(word):
    return (word & 0x7F800000) == 0x7F800000 and word & 0x7FFFFF


def _flush(word):
    """Denormals become zero of the same sign (VMX128 runs with denormals flushed, inputs and results)."""
    return word & 0x80000000 if (word & 0x7F800000) == 0 else word


def _single(value):
    """A Python float rounded to single precision, as bits, results flushed. Exact for one +, - or * of two
    singles (a double holds the exact product, and rounding a sum twice is harmless at these widths)."""
    if math.isnan(value):
        return DEFAULT_NAN
    try:
        word = struct.unpack(">I", struct.pack(">f", value))[0]
    except OverflowError:
        word = 0xFF800000 if value < 0 else 0x7F800000
    return _flush(word)


def dot(a, b, count):
    """(x*x' + y*y') + (z*z' + w*w'), each step rounded to single and flushed; for 3 lanes w's product is +0."""
    words = a[:count] + b[:count]
    nan = next((w for w in words if _is_nan(w)), None)
    if nan is not None:
        return nan | 0x00400000                     # the first NaN operand, made quiet
    products = [_single(_f(_flush(x)) * _f(_flush(y))) for x, y in zip(a[:count], b[:count])] + [0] * (4 - count)
    left = _single(_f(products[0]) + _f(products[1]))
    right = _single(_f(products[2]) + _f(products[3]))
    return _single(_f(left) + _f(right))


def vmx128_eval(op, a, b="", imm=0):
    op_name = VMX_OPS.get(str(op).strip().lower())
    if not op_name:
        raise ValueError("op is one of: vmsum3fp, vmsum4fp, vpermwi128, vrlimi128, vpkd3d_d3dcolor, vupkd3d_d3dcolor")
    va = lanes(a, "a")
    if op_name in ("vmsum3fp", "vmsum4fp"):
        if b in (None, ""):
            raise ValueError(f"{op_name} needs b")
        out = [dot(va, lanes(b, "b"), 3 if op_name == "vmsum3fp" else 4)] * 4
    elif op_name == "vpermwi128":
        perm = _int(imm, "imm", 9)
        if not 0 <= perm <= 255:
            raise ValueError("vpermwi128's imm is 0..255: lane x is picked by bits 7-6, ... lane w by bits 1-0")
        out = [va[(perm >> (6 - 2 * i)) & 3] for i in range(4)]
    elif op_name == "vrlimi128":
        if b in (None, ""):
            raise ValueError("vrlimi128 needs b (the vector rotated and inserted into a)")
        if isinstance(imm, (list, tuple)) and len(imm) == 2:
            mask, rotate = _int(imm[0], "mask", 8), _int(imm[1], "rotate", 8)
        else:                                       # one number: mask * 16 + rotate
            packed = _int(imm, "imm", 9)
            mask, rotate = packed >> 4, packed & 0xF
        if not (0 <= mask <= 15 and 0 <= rotate <= 3):
            raise ValueError("vrlimi128's imm is [mask, rotate]: mask 0..15 (x = 8 ... w = 1), rotate 0..3 words")
        vb = lanes(b, "b")
        rotated = [vb[(i + rotate) & 3] for i in range(4)]
        out = [rotated[i] if mask & (8 >> i) else va[i] for i in range(4)]
    elif op_name == "vpkd3d_d3dcolor":
        bytes_ = []
        for word in va:                             # lanes x, y, z, w hold R, G, B, A as 3.0 + n/2^23
            if not _f(_flush(word)) >= 3.0:         # below 3.0, or NaN: 0
                word = 0x40400000
            elif _f(word) > _f(0x404000FF):
                word = 0x404000FF
            bytes_.append(word & 0xFF)
        red, green, blue, alpha = bytes_
        packed = (alpha << 24) | (red << 16) | (green << 8) | blue
        return {"op": op_name, "packed": f"0x{packed:08x}", "order": "0xAARRGGBB from lanes x=R y=G z=B w=A",
                "model": "software model of Xenia/ReXGlue semantics, not hardware; the instruction then writes "
                         "this word into vD by its pack and shift immediates"}
    else:                                           # vupkd3d_d3dcolor: the color is word 3 (w) of a
        color = va[3]
        out = [0x3F800000 | ((color >> shift) & 0xFF) for shift in (16, 8, 0, 24)]
    return {"op": op_name, "hex": [f"0x{w:08x}" for w in out], "f32": [f"{_f(w):.9g}" for w in out],
            "model": "software model of Xenia/ReXGlue semantics, not hardware (oracle_exec on an Xbox 360 gives "
                     "real bits)"}


def to_json(result):
    """One short line for a tool's answer."""
    return json.dumps(result, separators=(", ", ": "))
