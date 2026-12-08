"""Decoding helpers for decompiling console and PC games, offered to agent apps as two MCP tools.

value_decode  float     a number <-> f16 / f32 / f64 / x87 80-bit bits, with class and exact value
              packed    Direct3D 9 / Xbox 360 vertex and color words (D3DCOLOR, UBYTE4N, SHORT2N, DEC3N, HALF2...)
              hash      common string hashes (CRC-32, FNV, djb2, sdbm, Jenkins, Java), and which one made a value
              demangle  MSVC C++ names (Original Xbox, Xbox 360 and PC games), built in; Itanium _Z names (PS3
                        GCC/SNC) through the system's c++filt when it is there
xbox_exe      header    .xbe header (base, entry and kernel thunk with the XOR key found, title, sections) or the
                        .xex (XEX2) header (flags, optional headers); read-only, header only, nothing decrypted
              xor       raw entry / kernel thunk values decoded with each known key
              kernel    Original Xbox xboxkrnl.exe export ordinal <-> name
              addr      XBE virtual address <-> file offset through the section table

Standard library only. Results are small JSON-ready dicts, because small local models call these too.
"""
import difflib
import math
import os
import re
import shutil
import struct
import subprocess
import time
import zlib
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Context, Decimal, Inexact
from fractions import Fraction
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
TOOLS = [
    {"name": "value_decode",
     "description": "Decode game values. float: number <-> f16/f32/f64/x80 bits. packed: D3D vertex/color "
                    "words (d3dcolor, short2n, dec3n, half2...). hash: string hashes; target finds the "
                    "algorithm. demangle: MSVC ?names, _Z via c++filt.",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["float", "packed", "hash", "demangle"]},
         "value": {"type": "string"},
         "bits": {"type": "string", "description": "hex"},
         "format": {"type": "string", "description": "f16 f32 f64 x80, or packed format"},
         "endian": {"type": "string", "enum": ["big", "little"]},
         "lowercase": {"type": "boolean"}, "slashes": {"type": "boolean"}, "target": {"type": "string"}},
         "required": ["mode"]},
     "targets": ("xbox", "x360", "ps3")},
    {"name": "xbox_exe",
     "description": "Xbox executables, header only, read-only. header: .xbe (entry and kernel thunk XOR key, "
                    "title, sections) or .xex (XEX2 optional headers). xor: decode raw entry/thunk. kernel: "
                    "xboxkrnl ordinal <-> name. addr: XBE address <-> file offset.",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["header", "xor", "kernel", "addr"]},
         "path": {"type": "string"}, "entry": {"type": "string"}, "thunk": {"type": "string"},
         "query": {"type": "string", "description": "ordinal or name"},
         "table": {"type": "string", "description": "optional ordinal TSV"},
         "address": {"type": "string"}, "offset": {"type": "string"}, "full": {"type": "boolean"}},
         "required": ["mode"]},
     "targets": ("xbox", "x360")},
]


def call(name, args):
    """Run one tool. Raises ValueError with a plain message on bad input."""
    args = args or {}
    mode = str(args.get("mode") or "").strip().lower()
    if name == "value_decode":
        handlers = {"float": _float_mode, "packed": _packed_mode, "hash": _hash_mode, "demangle": _demangle_mode}
    elif name == "xbox_exe":
        handlers = {"header": _header_mode, "xor": _xor_mode, "kernel": _kernel_mode, "addr": _addr_mode}
    else:
        raise ValueError(f"unknown tool {name!r}")
    if mode not in handlers:
        raise ValueError(f"{name}: mode is one of " + ", ".join(handlers))
    return handlers[mode](args)


def _number(value, label, bits=64):
    """An integer from a JSON number, or a decimal / 0x hex string."""
    if isinstance(value, bool) or value in (None, ""):
        raise ValueError(f"{label} is needed: decimal, or 0x hex")
    try:
        number = value if isinstance(value, int) else int(str(value).strip().replace("_", ""), 0)
    except ValueError:
        raise ValueError(f"{label} is a number: decimal, or 0x hex") from None
    if not -(1 << bits) < number < (1 << bits):
        raise ValueError(f"{label} doesn't fit in {bits} bits")
    return number


def _hex_digits(text, label):
    """Hex text with optional 0x, spaces, commas or underscores -> the digit string."""
    digits = re.sub(r"[\s,_]", "", str(text or ""))
    if digits[:2].lower() == "0x":
        digits = digits[2:]
    digits = re.sub(r"(?i)0x", "", digits)            # "00 0x80" style lists of bytes
    if not digits or not re.fullmatch(r"[0-9a-fA-F]+", digits):
        raise ValueError(f"{label} is hex digits, such as 0x3f800000")
    return digits.lower()


# =========================================================================== float
class _Fmt:
    """An IEEE 754 binary format, or x87 extended (explicit integer bit)."""

    def __init__(self, name, exp_bits, man_bits, explicit):
        self.name, self.exp_bits, self.man_bits, self.explicit = name, exp_bits, man_bits, explicit
        self.width = 1 + exp_bits + man_bits
        self.bias = (1 << (exp_bits - 1)) - 1
        self.precision = man_bits if explicit else man_bits + 1      # significant bits
        self.digits = {16: 5, 32: 9, 64: 17, 80: 21}[self.width]      # enough decimal digits to round-trip


FORMATS = {f.name: f for f in (_Fmt("f16", 5, 10, False), _Fmt("f32", 8, 23, False), _Fmt("f64", 11, 52, False),
                               _Fmt("x80", 15, 64, True))}
BY_DIGITS = {4: "f16", 8: "f32", 16: "f64", 20: "x80"}
EXACT_DIGITS = 80          # longer exact decimals are cut, with the exact binary form given beside them


def _scale(value, power):
    """value * 2**power, exactly."""
    if power >= 0:
        return Fraction(value.numerator << power, value.denominator)
    return Fraction(value.numerator, value.denominator << -power)


def _round_even(value):
    """Nearest integer to a non-negative Fraction, ties to even."""
    q, r = divmod(value.numerator, value.denominator)
    if 2 * r > value.denominator or (2 * r == value.denominator and q & 1):
        q += 1
    return q


def float_decode(bits, fmt):
    """Fields, class and exact value (Fraction, or None for inf/NaN) of `bits` in format `fmt`."""
    f = FORMATS[fmt]
    sign = bits >> (f.width - 1)
    exp = (bits >> f.man_bits) & ((1 << f.exp_bits) - 1)
    man = bits & ((1 << f.man_bits) - 1)
    top = (1 << f.exp_bits) - 1
    value = None
    if not f.explicit:
        if exp == top:
            cls = "inf" if man == 0 else ("qNaN" if man >> (f.man_bits - 1) else "sNaN")
        elif exp == 0:
            cls = "zero" if man == 0 else "denormal"
            value = _scale(Fraction(man), 1 - f.bias - f.man_bits)
        else:
            cls = "normal"
            value = _scale(Fraction(man | 1 << f.man_bits), exp - f.bias - f.man_bits)
    else:
        # x87 extended keeps the integer bit; encodings without it set where it should be are invalid operands
        # on the 387 and later (Intel SDM vol. 1, 8.2.2 "Unsupported Double Extended-Precision Encodings").
        integer, fraction = man >> 63, man & ((1 << 63) - 1)
        if exp == top:
            if not integer:
                cls = "pseudo-infinity (invalid on 387+)" if fraction == 0 else "pseudo-NaN (invalid on 387+)"
            elif fraction == 0:
                cls = "inf"
            elif fraction >> 62:
                cls = "qNaN"
                if sign and fraction == 1 << 62:
                    cls = "qNaN (x87 'real indefinite', the default NaN)"
            else:
                cls = "sNaN"
        elif exp == 0:
            cls = "zero" if man == 0 else ("pseudo-denormal" if integer else "denormal")
            value = _scale(Fraction(man), 1 - f.bias - 63) if man else Fraction(0)
        else:
            cls = "normal" if integer else "unnormal (invalid on 387+)"
            value = _scale(Fraction(man), exp - f.bias - 63)
    if value is not None and sign:
        value = -value
    return {"sign": sign, "exp": exp, "man": man, "class": cls, "value": value}


def float_encode(value, fmt, negative=None):
    """Nearest bits (round to nearest, ties to even) for a finite Fraction. Returns (bits, status)."""
    f = FORMATS[fmt]
    negative = value < 0 if negative is None else negative
    sign = (1 if negative else 0) << (f.width - 1)
    a = abs(value)
    if a == 0:
        return sign, "exact"
    p, emin = f.precision, 1 - f.bias
    e = a.numerator.bit_length() - a.denominator.bit_length()   # floor(log2(a)) is e or e - 1
    if _scale(Fraction(1), e) > a:
        e -= 1
    e = max(e, emin)
    scaled = _scale(a, p - 1 - e)
    m = _round_even(scaled)
    status = "exact" if m == scaled else ("rounded up" if m > scaled else "rounded down")
    if m == 1 << p:
        m, e = m >> 1, e + 1
    if e > f.bias:
        inf = ((1 << f.exp_bits) - 1) << f.man_bits | ((1 << 63) if f.explicit else 0)
        return sign | inf, "overflow to inf"
    if m == 0:
        return sign, "underflow to zero"
    biased = e + f.bias if m >> (p - 1) else 0
    man = m if f.explicit else m & ((1 << (p - 1)) - 1)
    return sign | biased << f.man_bits | man, status


def _special_bits(kind, negative, fmt):
    """inf, quiet NaN or signaling NaN (smallest payload) bits."""
    f = FORMATS[fmt]
    sign = (1 if negative else 0) << (f.width - 1)
    top = ((1 << f.exp_bits) - 1) << f.man_bits
    integer = (1 << 63) if f.explicit else 0
    quiet = 1 << (f.man_bits - (2 if f.explicit else 1))
    return sign | top | integer | {"inf": 0, "nan": quiet, "snan": 1}[kind]


def _nan_convert(bits, src, dst):
    """A NaN's payload carried to another format (top bits kept, quiet bit as it was), as raw bit moves do."""
    s, d = FORMATS[src], FORMATS[dst]
    sign = bits >> (s.width - 1)
    payload = bits & ((1 << (s.man_bits - (1 if s.explicit else 0))) - 1)
    src_len, dst_len = s.man_bits - (1 if s.explicit else 0), d.man_bits - (1 if d.explicit else 0)
    payload = payload << (dst_len - src_len) if dst_len >= src_len else payload >> (src_len - dst_len)
    if payload == 0:
        payload = 1                                  # truncation would make an infinity; keep it a NaN
    return sign << (d.width - 1) | ((1 << d.exp_bits) - 1) << d.man_bits | ((1 << 63) if d.explicit else 0) | payload


def _decimal_text(d):
    d = d.normalize(Context(prec=max(len(d.as_tuple().digits), 1)))    # the default context would cut at 28
    if d.is_zero():
        return "0"
    return format(d, "f") if -7 < d.adjusted() < 21 else format(d, "e").replace("e+", "e")


def _shortest(value, bits, fmt):
    """The shortest decimal that reads back to the same bits."""
    if value == 0:
        return "-0" if bits >> (FORMATS[fmt].width - 1) else "0"
    for digits in range(1, FORMATS[fmt].digits + 1):
        d = Context(prec=digits, rounding=ROUND_HALF_EVEN).divide(Decimal(value.numerator),
                                                                    Decimal(value.denominator))
        if float_encode(Fraction(d), fmt, value < 0)[0] == bits:
            return _decimal_text(d)
    return _exact(value)


def _exact(value):
    """The exact decimal of a binary fraction, cut to EXACT_DIGITS significant digits with '...' if longer."""
    ctx = Context(prec=EXACT_DIGITS, traps=[])
    d = ctx.divide(Decimal(value.numerator), Decimal(value.denominator))
    if not ctx.flags[Inexact]:
        return _decimal_text(d)
    cut = Context(prec=40, rounding=ROUND_DOWN).divide(Decimal(value.numerator), Decimal(value.denominator))
    text = format(cut, "e")
    mantissa, _, exponent = text.partition("e")
    return f"{mantissa}...e{int(exponent)} (exact value is longer)"


def _binary_form(value):
    """m * 2^e with m odd: always short, always exact."""
    if value == 0:
        return "0"
    m, e = abs(value.numerator), 0
    den = value.denominator
    e = -(den.bit_length() - 1)                       # binary fractions: the denominator is a power of two
    while m and not m & 1:
        m, e = m >> 1, e + 1
    return f"{'-' if value < 0 else ''}0x{m:x} * 2^{e}"


def _bits_text(bits, fmt):
    return f"0x{bits:0{FORMATS[fmt].width // 4}x}"


def _bytes_text(bits, fmt, little):
    data = bits.to_bytes(FORMATS[fmt].width // 8, "little" if little else "big")
    return " ".join(f"{b:02x}" for b in data)


def _parse_float_value(text):
    """(kind, negative, Fraction|None) from a decimal, C99 hex float, inf or nan."""
    raw = str(text).strip().lower().replace("_", "")
    if not raw or len(raw) > 400:
        raise ValueError("value is a number such as 1.5, -2e-3, 0x1.8p3, inf or nan")
    negative = raw.startswith("-")
    body = raw.lstrip("+-")
    if body in ("inf", "infinity"):
        return "inf", negative, None
    if body in ("nan", "qnan"):
        return "nan", negative, None
    if body == "snan":
        return "snan", negative, None
    m = re.fullmatch(r"0x([0-9a-f]*)(?:\.([0-9a-f]*))?p([+-]?\d+)", body)
    if m:
        whole, frac, power = m.group(1), m.group(2) or "", int(m.group(3))
        if not whole + frac or abs(power) > 20000:
            raise ValueError("hex float like 0x1.8p3, with the exponent within 20000")
        value = _scale(Fraction(int(whole + frac or "0", 16)), power - 4 * len(frac))
        return "finite", negative, -value if negative else value
    m = re.fullmatch(r"(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?", body)
    if not m or not (m.group(1) or m.group(2)):
        raise ValueError("value is a number such as 1.5, -2e-3, 0x1.8p3, inf or nan (for raw bits use bits)")
    if m.group(3) and abs(int(m.group(3))) > 5000:
        raise ValueError("decimal exponent must be within 5000 (beyond that every format gives 0 or inf)")
    value = Fraction(body)
    return "finite", negative, -value if negative else value


def _format_report(bits, fmt):
    d = float_decode(bits, fmt)
    out = {"bits": _bits_text(bits, fmt), "class": d["class"]}
    if d["value"] is not None:
        out["value"] = _shortest(d["value"], bits, fmt)
        exact = _exact(d["value"])
        if exact != out["value"]:
            out["exact"] = exact
    elif "NaN" in d["class"]:
        out["value"] = ("-" if d["sign"] else "") + "nan"
    else:
        out["value"] = ("-" if d["sign"] else "") + "inf"
    return out, d


def _x360_half(bits):
    """XNAMath (Xbox 360) float16: exponent 31 is an ordinary exponent (no inf/NaN), so 0x7fff = 131008.
    Source: Chuck Walbourn, "Known Issues: DirectXMath 3.03" (walbourn.github.io/known-issues-directxmath-3-03):
    XMConvertHalfToFloat/FloatToHalf used "the Xbox 360 variant of float16 rather than the IEEE 754 standard"."""
    sign, man = bits >> 15, bits & 0x3FF
    value = _scale(Fraction(man | 0x400), 31 - 15 - 10)
    return _decimal_text(Decimal(-value.numerator if sign else value.numerator) / Decimal(value.denominator))


def _float_mode(args):
    fmt_arg = str(args.get("format") or "").strip().lower()
    if fmt_arg and fmt_arg not in FORMATS:
        raise ValueError("format is f16, f32, f64 or x80 (x87 80-bit extended)")
    has_bits = args.get("bits") not in (None, "")
    has_value = args.get("value") not in (None, "")
    if has_bits == has_value:
        raise ValueError("float mode takes either value (a number) or bits (hex)")
    little = str(args.get("endian") or "").lower() == "little"
    if has_bits:
        digits = _hex_digits(args["bits"], "bits")
        fmt = fmt_arg or BY_DIGITS.get(len(digits))
        if not fmt:
            raise ValueError("give format (f16 f32 f64 x80), or 4, 8, 16 or 20 hex digits")
        f = FORMATS[fmt]
        if len(digits) > f.width // 4:
            raise ValueError(f"{fmt} has {f.width // 4} hex digits; got {len(digits)}")
        if little:
            digits = digits.rjust(f.width // 4, "0")
            digits = "".join(reversed([digits[i:i + 2] for i in range(0, len(digits), 2)]))
        bits = int(digits, 16)
        report, d = _format_report(bits, fmt)
        exp_note = f"0x{d['exp']:x}"
        if d["exp"] not in (0, (1 << f.exp_bits) - 1):
            exp_note += f" (2^{d['exp'] - f.bias})"
        out = {"format": fmt, **report, "sign": d["sign"], "exponent": exp_note,
               "mantissa": f"0x{d['man']:x}", "bytes_big": _bytes_text(bits, fmt, False),
               "bytes_little": _bytes_text(bits, fmt, True)}
        if d["value"] is not None and d["value"] != 0:
            out["exact_binary"] = _binary_form(d["value"])
        if fmt == "f16" and d["exp"] == 31:
            out["x360_half"] = _x360_half(bits) + " (Xbox 360 XNAMath half: no inf/NaN, max 131008)"
        if bits in (0xFFC00000, 0xFFF8000000000000) and fmt in ("f32", "f64"):
            out["note"] = "x86 SSE default NaN"
        elif bits in (0x7FC00000, 0x7FF8000000000000) and fmt in ("f32", "f64"):
            out["note"] = "PowerPC default NaN"
        others = {}
        for other in FORMATS:
            if other == fmt:
                continue
            if d["value"] is not None:
                ob, status = float_encode(d["value"], other, bool(d["sign"]))
            elif "NaN" in d["class"]:
                ob, status = _nan_convert(bits, fmt, other), "NaN payload moved (an FPU conversion sets the quiet bit)"
            else:
                ob, status = _special_bits("inf", bool(d["sign"]), other), "exact"
            others[other] = f"{_bits_text(ob, other)} ({status})"
        out["as"] = others
        return out
    kind, negative, value = _parse_float_value(args["value"])
    out = {"input": str(args["value"]).strip()}
    for fmt in ([fmt_arg] if fmt_arg else FORMATS):
        if kind != "finite":
            bits, status = _special_bits(kind, negative, fmt), "exact"
        else:
            bits, status = float_encode(value, fmt, negative)
        report, _ = _format_report(bits, fmt)
        report["status"] = status
        report["bytes_little"] = _bytes_text(bits, fmt, True)
        out[fmt] = report
    if kind == "finite" and (not fmt_arg or fmt_arg == "f16") and 65504 < abs(value) <= 131008:
        bits, status = float_encode(_scale(abs(value), -1), "f16", negative)   # one exponent step down ...
        exp = ((bits >> 10) & 0x1F) + 1                                         # ... then put it back as 31
        if exp == 31:
            out["x360_half"] = f"0x{(bits & 0x83FF) | 31 << 10:04x} (Xbox 360 XNAMath half, no inf)"
    return out


# =========================================================================== packed (D3D vertex formats)
# Divisors and layouts: Microsoft Learn, "D3DDECLTYPE enumeration" (learn.microsoft.com/en-us/windows/win32/
# direct3d9/d3ddecltype): UBYTE4N /255, SHORT2N and SHORT4N /32767.0, USHORT2N /65535.0, DEC3N /511.0, UDEC3
# unnormalized 10:10:10, D3DCOLOR expanded to RGBA. Signed normalized rule: Microsoft Learn, "Data Conversion
# Rules" (direct3d10/d3d10-graphics-programming-guide-resources-data-conversion): the most negative value and the
# next one both map to -1.0, otherwise c / (2^(n-1) - 1). Xbox 360: Xenia's src/xenia/gpu/xenos.h names the
# Microsoft-style mode (kZeroClampMinusOne, "two -1 representations ... clamped") and an OpenGL-style no-zero
# mode ((2c + 1) / (2^n - 1)), quoting AMD's R400 notes that no-zero is unsupported for Xenos except on the vertex
# fetch path. D3D9's text gives only c / 32767.0 (no clamp is stated), so -32768 there reads as -1.0000305.
PACKED = {   # name: (bits per component, components, kind)
    "ubyte4": (8, 4, "uint"), "ubyte4n": (8, 4, "unorm"), "byte4": (8, 4, "sint"), "byte4n": (8, 4, "snorm"),
    "short2": (16, 2, "sint"), "short2n": (16, 2, "snorm"), "ushort2n": (16, 2, "unorm"),
    "short4": (16, 4, "sint"), "short4n": (16, 4, "snorm"), "ushort4n": (16, 4, "unorm"),
    "half2": (16, 2, "half"), "half4": (16, 4, "half"),
    "udec3": (10, 3, "uint"), "dec3n": (10, 3, "snorm"), "d3dcolor": (8, 4, "color"),
}


def _g(x):
    return float(f"{x:.9g}")


def _packed_mode(args):
    fmt = str(args.get("format") or "").strip().lower()
    if fmt not in PACKED:
        raise ValueError("packed format is one of: " + ", ".join(PACKED))
    width, count, kind = PACKED[fmt]
    words_needed = 2 if width * count > 32 else 1
    big = str(args.get("endian") or "").lower() == "big"
    if args.get("value") not in (None, ""):
        return _pack(fmt, width, count, kind, words_needed, big, args["value"])
    if args.get("bits") in (None, ""):
        raise ValueError("packed mode needs bits (32-bit word(s) in hex) or value (numbers to pack)")
    parts = [p for p in re.split(r"[\s,;]+", str(args["bits"]).strip()) if p]
    words = [int(_hex_digits(p, "bits"), 16) for p in parts]
    if len(words) != words_needed or any(w >> 32 for w in words):
        raise ValueError(f"{fmt} needs {words_needed} 32-bit word{'s' if words_needed > 1 else ''}")
    out = {"format": fmt, "words": [f"0x{w:08x}" for w in words]}
    if kind == "color":
        w = words[0]
        rgba = [(w >> 16) & 255, (w >> 8) & 255, w & 255, w >> 24]
        out.update(r=rgba[0], g=rgba[1], b=rgba[2], a=rgba[3], float=[_g(c / 255) for c in rgba],
                   layout="0xAARRGGBB", vupkd3d_d3dcolor=[f"0x{0x3F800000 | c:08x}" for c in rgba])
        return out
    raw = []
    if width == 10:
        w = words[0]
        raw = [(w >> s) & 0x3FF for s in (0, 10, 20)]
        out["w_bits"] = w >> 30
        out["layout"] = "x = bits 0-9, y = 10-19, z = 20-29, w = 30-31 (D3D: w reads as 1)"
    else:
        per = 32 // width
        for i in range(count):
            w, slot = words[i // per], i % per
            shift = 32 - width * (slot + 1) if big else width * slot
            raw.append((w >> shift) & ((1 << width) - 1))
        out["layout"] = ("x first in big-endian memory (high bits)" if big else
                         f"x = low {width} bits of the word (D3D layout)")
    names = "xyzw"[:count]
    if kind in ("snorm", "sint"):
        raw = [c - (1 << width) if c >> (width - 1) else c for c in raw]
    out["raw"] = dict(zip(names, raw))
    if kind == "unorm":
        out["float"] = [_g(c / ((1 << width) - 1)) for c in raw]
    elif kind == "snorm":
        top = (1 << (width - 1)) - 1
        out["float"] = [_g(max(c / top, -1.0)) for c in raw]
        out["rule"] = f"c/{top}, most negative clamped to -1 (D3D10+ and Xbox 360 default)"
        if any(c == -(top + 1) for c in raw):
            out["if_d3d9_formula"] = [_g(c / top) for c in raw]
        out["if_no_zero_mode"] = [_g((2 * c + 1) / ((1 << width) - 1)) for c in raw]
    elif kind == "half":
        floats, note = [], False
        for c in raw:
            d = float_decode(c, "f16")
            floats.append(_exact(d["value"]) if d["value"] is not None else      # halves are short exactly
                          ("-" if d["sign"] else "") + ("inf" if d["class"] == "inf" else "nan"))
            note = note or d["exp"] == 31
        out["float"] = floats
        if note:
            out["x360_half"] = [_x360_half(c) if (c >> 10) & 31 == 31 else f for c, f in zip(raw, floats)]
    return out


def _pack(fmt, width, count, kind, words_needed, big, text):
    try:
        values = [float(v) for v in re.split(r"[\s,;]+", str(text).strip()) if v]
    except ValueError:
        raise ValueError("value is comma-separated numbers, such as 1, 0.5, 0, 1") from None
    if len(values) != count:
        raise ValueError(f"{fmt} packs {count} numbers")
    comps = []
    for v in values:
        if math.isnan(v) and kind in ("unorm", "snorm", "color"):
            v = 0.0                                   # D3D10 rules: NaN converts to 0
        if kind in ("unorm", "color"):                # clamp, scale, add 0.5, drop the fraction (D3D10 rules)
            comps.append(int(min(max(v, 0.0), 1.0) * ((1 << width) - 1) + 0.5))
        elif kind == "snorm":
            c = min(max(v, -1.0), 1.0) * ((1 << (width - 1)) - 1)
            comps.append(int(c + 0.5) if c >= 0 else -int(-c + 0.5))
        elif kind == "half":
            if math.isnan(v):
                comps.append(_special_bits("nan", False, "f16"))
            elif math.isinf(v):
                comps.append(_special_bits("inf", v < 0, "f16"))
            else:
                comps.append(float_encode(Fraction(v), "f16", math.copysign(1, v) < 0)[0])
        else:
            if v != int(v) or not -(1 << (width - 1)) <= v < (1 << width):
                raise ValueError(f"{fmt} packs whole numbers that fit in {width} bits")
            comps.append(int(v))
    mask = (1 << width) - 1
    comps = [c & mask for c in comps]
    if kind == "color":
        r, g, b, a = comps
        return {"format": fmt, "words": [f"0x{a << 24 | r << 16 | g << 8 | b:08x}"], "layout": "0xAARRGGBB",
                "rule": "round(c*255), clamped to 0..1"}
    words = [0] * words_needed
    if width == 10:
        words[0] = comps[0] | comps[1] << 10 | comps[2] << 20
    else:
        per = 32 // width
        for i, c in enumerate(comps):
            slot = i % per
            words[i // per] |= c << (32 - width * (slot + 1) if big else width * slot)
    out = {"format": fmt, "words": [f"0x{w:08x}" for w in words]}
    if kind == "half":
        out["rule"] = "round to nearest even (IEEE half)"
    elif kind in ("unorm", "snorm"):
        out["rule"] = "D3D10 float-to-normalized: clamp, scale, round half away from zero"
    return out


# =========================================================================== hash
def _crc32_msb_table():
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else c << 1
        table.append(c & 0xFFFFFFFF)
    return table


_CRC_MSB = _crc32_msb_table()


def _crc32_msb(data):
    """CRC-32 with poly 0x04C11DB7, not reflected, init 0xFFFFFFFF (MPEG-2; BZIP2 also inverts the result)."""
    crc = 0xFFFFFFFF
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC_MSB[(crc >> 24) ^ b]
    return crc


def string_hashes(data, text):
    """Every supported hash of `data` (bytes); Java's hashCode works on UTF-16 code units of `text`.
    Parameters: CRC catalogue (reveng.sourceforge.io/crc-catalogue/17plus.htm); FNV: Landon Curt Noll's
    reference (isthe.com/chongo/tech/comp/fnv, test_fnv.c); djb2 and sdbm: Ozan Yigit's "Hash Functions" page
    (cse.yorku.ca/~oz/hash.html); one_at_a_time: Bob Jenkins, as quoted on Wikipedia's "Jenkins hash function";
    Java: java.lang.String.hashCode documentation (s[0]*31^(n-1) + ... + s[n-1], 32-bit int)."""
    m32, m64 = 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF
    crc = zlib.crc32(data) & m32
    msb = _crc32_msb(data)
    fnv1_32 = fnv1a_32 = 0x811C9DC5
    fnv1_64 = fnv1a_64 = 0xCBF29CE484222325
    djb2 = djb2x = 5381
    sdbm = joaat = 0
    for b in data:
        fnv1_32 = ((fnv1_32 * 0x01000193) & m32) ^ b
        fnv1a_32 = ((fnv1a_32 ^ b) * 0x01000193) & m32
        fnv1_64 = ((fnv1_64 * 0x100000001B3) & m64) ^ b
        fnv1a_64 = ((fnv1a_64 ^ b) * 0x100000001B3) & m64
        djb2 = (djb2 * 33 + b) & m32
        djb2x = ((djb2x * 33) ^ b) & m32
        sdbm = (b + (sdbm << 6) + (sdbm << 16) - sdbm) & m32          # = sdbm * 65599 + b
        joaat = (joaat + b) & m32
        joaat = (joaat + (joaat << 10)) & m32
        joaat ^= joaat >> 6
    joaat = (joaat + (joaat << 3)) & m32
    joaat ^= joaat >> 11
    joaat = (joaat + (joaat << 15)) & m32
    java = 0
    units = text.encode("utf-16-be")
    for i in range(0, len(units), 2):
        java = (java * 31 + (units[i] << 8 | units[i + 1])) & m32
    return {"crc32": crc, "crc32_jamcrc": crc ^ m32, "crc32_bzip2": msb ^ m32, "crc32_mpeg2": msb,
            "fnv1_32": fnv1_32, "fnv1a_32": fnv1a_32, "fnv1_64": fnv1_64, "fnv1a_64": fnv1a_64,
            "djb2": djb2, "djb2_xor": djb2x, "sdbm": sdbm, "jenkins_oaat": joaat, "java": java}


def _hash_mode(args):
    text = args.get("value")
    if text is None:
        raise ValueError("hash mode needs value: the text to hash")
    text = str(text)
    if len(text) > 1 << 20:
        raise ValueError("value is at most 1 MiB of text")
    if args.get("slashes"):
        text = text.replace("\\", "/")
    if args.get("lowercase"):
        text = text.lower()
    hashes = string_hashes(text.encode("utf-8"), text)
    out = {"text": text if len(text) <= 200 else text[:200] + "...", "bytes": len(text.encode("utf-8"))}
    for name, h in hashes.items():
        out[name] = f"0x{h:016x}" if name.endswith("_64") else f"0x{h:08x}"
    j = hashes["java"]
    out["java"] += f" ({j - (1 << 32) if j >> 31 else j})"
    if args.get("target") not in (None, ""):
        target = _number(args["target"], "target", 64)
        if target < 0:
            target &= 0xFFFFFFFF if target >= -(1 << 31) else 0xFFFFFFFFFFFFFFFF
        swapped = int.from_bytes(target.to_bytes(8 if target >> 32 else 4, "little"), "big")
        matches = []
        for name, h in hashes.items():
            if h == target:
                matches.append(name)
            elif h == swapped:
                matches.append(name + " (byte-swapped)")
            elif name.endswith("_64") and target >> 32 == 0 and h & 0xFFFFFFFF == target:
                matches.append(name + " (low 32 bits)")
        out["matches"] = matches or ["none of these algorithms (try lowercase / slashes, or other text)"]
    out["note"] = "text hashed as UTF-8 bytes (java: UTF-16 code units)"
    return out


# =========================================================================== demangle (MSVC)
# The MSVC scheme, written from its public descriptions and checked name by name against llvm-undname output
# on this module's own test program (tests/test_decomp_formats.py has the pairs). Output follows llvm-undname's
# layout ("char const *", "int (__cdecl *)(int)").
CONST, VOLATILE, RESTRICT, UNALIGNED = 1, 2, 4, 8
PRIVATE, PROTECTED, PUBLIC, GLOBAL, STATIC, VIRTUAL = 1, 2, 4, 8, 16, 32
EXTERNC, NOPARAMS, STATIC_ADJ, VIRTUAL_ADJ, VIRTUAL_ADJ_EX = 64, 128, 256, 512, 1024
NO_CC = 1                      # output flag: a function pointer prints its calling convention inside the ( )

PRIMITIVES = {"X": "void", "D": "char", "C": "signed char", "E": "unsigned char", "F": "short",
              "G": "unsigned short", "H": "int", "I": "unsigned int", "J": "long", "K": "unsigned long",
              "M": "float", "N": "double", "O": "long double"}
UNDERSCORE_PRIMITIVES = {"N": "bool", "J": "__int64", "K": "unsigned __int64", "W": "wchar_t", "Q": "char8_t",
                         "S": "char16_t", "U": "char32_t", "D": "__int8", "E": "unsigned __int8", "F": "__int16",
                         "G": "unsigned __int16", "H": "__int32", "I": "unsigned __int32", "L": "__int128",
                         "M": "unsigned __int128"}
CALLING = {"A": "__cdecl", "B": "__cdecl", "C": "__pascal", "D": "__pascal", "E": "__thiscall", "F": "__thiscall",
           "G": "__stdcall", "H": "__stdcall", "I": "__fastcall", "J": "__fastcall", "M": "__clrcall",
           "N": "__clrcall", "O": "__eabi", "P": "__eabi", "Q": "__vectorcall", "S": "__swiftcall",
           "W": "__swiftasynccall"}
FUNC_CLASS = {"A": PRIVATE, "B": PRIVATE, "C": PRIVATE | STATIC, "D": PRIVATE | STATIC, "E": PRIVATE | VIRTUAL,
              "F": PRIVATE | VIRTUAL, "G": PRIVATE | STATIC_ADJ, "H": PRIVATE | STATIC_ADJ, "I": PROTECTED,
              "J": PROTECTED, "K": PROTECTED | STATIC, "L": PROTECTED | STATIC, "M": PROTECTED | VIRTUAL,
              "N": PROTECTED | VIRTUAL, "O": PROTECTED | VIRTUAL | STATIC_ADJ,
              "P": PROTECTED | VIRTUAL | STATIC_ADJ, "Q": PUBLIC, "R": PUBLIC, "S": PUBLIC | STATIC,
              "T": PUBLIC | STATIC, "U": PUBLIC | VIRTUAL, "V": PUBLIC | VIRTUAL,
              "W": PUBLIC | VIRTUAL | STATIC_ADJ, "X": PUBLIC | VIRTUAL | STATIC_ADJ, "Y": GLOBAL, "Z": GLOBAL,
              "9": EXTERNC | NOPARAMS}
VTORDISP_CLASS = {"0": PRIVATE, "1": PRIVATE, "2": PROTECTED, "3": PROTECTED, "4": PUBLIC, "5": PUBLIC}
OPERATORS = {"2": "operator new", "3": "operator delete", "4": "operator=", "5": "operator>>", "6": "operator<<",
             "7": "operator!", "8": "operator==", "9": "operator!=", "A": "operator[]", "C": "operator->",
             "D": "operator*", "E": "operator++", "F": "operator--", "G": "operator-", "H": "operator+",
             "I": "operator&", "J": "operator->*", "K": "operator/", "L": "operator%", "M": "operator<",
             "N": "operator<=", "O": "operator>", "P": "operator>=", "Q": "operator,", "R": "operator()",
             "S": "operator~", "T": "operator^", "U": "operator|", "V": "operator&&", "W": "operator||",
             "X": "operator*=", "Y": "operator+=", "Z": "operator-="}
UNDER_OPERATORS = {"0": "operator/=", "1": "operator%=", "2": "operator>>=", "3": "operator<<=", "4": "operator&=",
                   "5": "operator|=", "6": "operator^=", "9": "`vcall'", "A": "`typeof'",
                   "B": "`local static guard'", "D": "`vbase dtor'", "E": "`vector deleting dtor'",
                   "F": "`default ctor closure'", "G": "`scalar deleting dtor'", "H": "`vector ctor iterator'",
                   "I": "`vector dtor iterator'", "J": "`vector vbase ctor iterator'",
                   "K": "`virtual displacement map'", "L": "`eh vector ctor iterator'",
                   "M": "`eh vector dtor iterator'", "N": "`eh vector vbase ctor iterator'",
                   "O": "`copy ctor closure'", "S": "`local vftable'", "T": "`local vftable ctor closure'",
                   "U": "operator new[]", "V": "operator delete[]", "X": "`placement delete closure'",
                   "Y": "`placement delete[] closure'"}
DUNDER_OPERATORS = {"A": "`managed vector ctor iterator'", "B": "`managed vector dtor iterator'",
                    "C": "`EH vector copy ctor iterator'", "D": "`EH vector vbase copy ctor iterator'",
                    "G": "`vector copy ctor iterator'", "H": "`vector vbase copy constructor iterator'",
                    "I": "`managed vector vbase copy constructor iterator'", "L": "operator co_await",
                    "M": "operator<=>"}
CHAR_DIGITS = ",/\\:. \n\t'-"


class _Fail(Exception):
    pass


class _Out:
    def __init__(self):
        self.s = ""

    def add(self, text):
        self.s += text
        return self

    def space(self):                    # a space after a word or '>', none after '*', '&', '(' or a space
        if self.s and (self.s[-1].isalnum() or self.s[-1] in ">_"):
            self.s += " "


def _quals(o, quals, space_before):
    for bit, word in ((CONST, "const"), (VOLATILE, "volatile"), (RESTRICT, "__restrict")):
        if quals & bit:
            o.add((" " if space_before else "") + word)
            space_before = True


class _Node:
    quals = 0

    def text(self, flags=0):
        o = _Out()
        self.out(o, flags)
        return o.s

    def out(self, o, flags=0):          # types print as pre + post; names override this
        self.pre(o, flags)
        self.post(o, flags)

    def pre(self, o, flags=0):
        pass

    def post(self, o, flags=0):
        pass


class _Prim(_Node):
    def __init__(self, name):
        self.name = name

    def pre(self, o, flags=0):
        o.add(self.name)
        _quals(o, self.quals, True)


class _Tag(_Node):
    def __init__(self, kind, name):
        self.kind, self.name = kind, name

    def pre(self, o, flags=0):
        o.add(self.kind + " ")
        self.name.out(o, flags)
        _quals(o, self.quals, True)


class _Custom(_Node):
    def __init__(self, ident):
        self.ident = ident

    def pre(self, o, flags=0):
        self.ident.out(o, flags)


class _Pointer(_Node):
    def __init__(self, affinity, quals, pointee, parent=None):
        self.affinity, self.quals, self.pointee, self.parent, self.unaligned = affinity, quals, pointee, parent, False

    def pre(self, o, flags=0):
        if isinstance(self.pointee, _FuncSig):
            self.pointee.pre(o, NO_CC)
        else:
            self.pointee.pre(o, flags)
        o.space()
        if self.unaligned:
            o.add("__unaligned ")
        if isinstance(self.pointee, _Array):
            o.add("(")
        elif isinstance(self.pointee, _FuncSig):
            o.add("(" + self.pointee.cc + " ")
        if self.parent:
            self.parent.out(o, flags)
            o.add("::")
        o.add(self.affinity)
        _quals(o, self.quals, False)

    def post(self, o, flags=0):
        if isinstance(self.pointee, (_Array, _FuncSig)):
            o.add(")")
        self.pointee.post(o, flags)


class _Array(_Node):
    def __init__(self, dims, element):
        self.dims, self.element = dims, element

    def pre(self, o, flags=0):
        self.element.pre(o, flags)
        _quals(o, self.quals, True)

    def post(self, o, flags=0):
        o.add("[" + "][".join(str(d) if d else "" for d in self.dims) + "]")
        self.element.post(o, flags)


class _FuncSig(_Node):
    def __init__(self):
        self.fclass, self.cc, self.ret, self.params, self.variadic = GLOBAL, "", None, [], False
        self.ref, self.noexcept, self.unaligned, self.thunk = "", False, False, None

    def pre(self, o, flags=0):
        if self.thunk is not None:
            o.add("[thunk]: ")
        for bit, word in ((PUBLIC, "public: "), (PROTECTED, "protected: "), (PRIVATE, "private: ")):
            if self.fclass & bit:
                o.add(word)
        if not self.fclass & GLOBAL and self.fclass & STATIC:
            o.add("static ")
        if self.fclass & VIRTUAL:
            o.add("virtual ")
        if self.fclass & EXTERNC:
            o.add('extern "C" ')
        if self.ret is not None:
            self.ret.pre(o, flags)
            o.add(" ")
        if not flags & NO_CC:
            o.add(self.cc)

    def post(self, o, flags=0):
        if self.thunk is not None:
            if self.fclass & STATIC_ADJ:
                o.add(f"`adjustor{{{self.thunk[-1]}}}'")
            elif self.fclass & VIRTUAL_ADJ_EX:
                o.add("`vtordispex{" + ", ".join(str(n) for n in self.thunk) + "}'")
            elif self.fclass & VIRTUAL_ADJ:
                o.add("`vtordisp{" + ", ".join(str(n) for n in self.thunk) + "}'")
        if not self.fclass & NOPARAMS:
            o.add("(")
            o.add(", ".join(p.text(flags) for p in self.params) if self.params else ("" if self.variadic else "void"))
            if self.variadic:
                o.add(("" if o.s.endswith("(") else ", ") + "...")
            o.add(")")
        for bit, word in ((CONST, " const"), (VOLATILE, " volatile"), (RESTRICT, " __restrict")):
            if self.quals & bit:
                o.add(word)
        if self.unaligned:
            o.add(" __unaligned")
        if self.noexcept:
            o.add(" noexcept")
        o.add(self.ref)
        if self.ret is not None:
            self.ret.post(o, flags)


class _Literal(_Node):
    def __init__(self, text):
        self.value = text

    def out(self, o, flags=0):
        o.add(self.value)


class _Ident(_Node):
    """A name piece: plain name, operator, structor or conversion operator, with template arguments."""

    def __init__(self, name, kind="name"):
        self.name, self.kind, self.targs, self.cls, self.target = name, kind, None, None, None

    def _targs(self, o, flags):
        if self.targs is not None:
            o.add("<" + ", ".join(a.text(flags) for a in self.targs) + ">")

    def out(self, o, flags=0):
        if self.kind in ("ctor", "dtor"):
            o.add("~" if self.kind == "dtor" else "")
            if self.cls is not None:
                self.cls.out(o, flags)
            self._targs(o, flags)
        elif self.kind == "conversion":
            o.add("operator")
            self._targs(o, flags)
            o.add(" ")
            if self.target is not None:
                self.target.out(o, flags)
        else:
            o.add(self.name)
            self._targs(o, flags)


class _QName(_Node):
    def __init__(self, parts):
        self.parts = parts

    def out(self, o, flags=0):
        for i, part in enumerate(self.parts):
            if i:
                o.add("::")
            part.out(o, flags)


class _FuncSym(_Node):
    def __init__(self, sig, name):
        self.sig, self.name = sig, name

    def out(self, o, flags=0):
        self.sig.pre(o, flags)
        o.space()
        self.name.out(o, flags)
        self.sig.post(o, flags)


class _VarSym(_Node):
    def __init__(self, storage, vtype, name):
        self.storage, self.vtype, self.name = storage, vtype, name

    def out(self, o, flags=0):
        access = {"0": "private", "1": "protected", "2": "public"}.get(self.storage)
        if access:
            o.add(access + ": static ")
        if self.vtype is not None:
            self.vtype.pre(o, flags)
            o.space()
        self.name.out(o, flags)
        if self.vtype is not None:
            self.vtype.post(o, flags)


class _MsvcDemangler:
    """Recursive descent over one MSVC-mangled name. Back-reference tables follow the scheme: up to ten names,
    up to ten multi-letter parameter types, and a fresh pair of tables inside each template name."""

    def __init__(self, text):
        self.s, self.i = text, 0
        self.names, self.params = [], []
        self.leaf = None                 # the symbol's qualified name, kept for a partial answer

    # ---- reading
    def peek(self, n=1):
        return self.s[self.i:self.i + n]

    def take(self, prefix):
        if self.s.startswith(prefix, self.i):
            self.i += len(prefix)
            return True
        return False

    def char(self):
        if self.i >= len(self.s):
            raise _Fail("ends early")
        c = self.s[self.i]
        self.i += 1
        return c

    def need(self, prefix):
        if not self.take(prefix):
            raise _Fail(f"expected {prefix!r} at {self.i}")

    def number(self):
        """MSVC numbers: '0'..'9' are 1..10; else hex digits A..P ending in '@'; '?' makes it negative."""
        negative = self.take("?")
        c = self.char()
        if c.isdigit():
            return -(int(c) + 1) if negative else int(c) + 1
        value, n = 0, 0
        while "A" <= c <= "P":
            value, n = value * 16 + ord(c) - 65, n + 1
            c = self.char()
        if c != "@":
            raise _Fail("bad number")
        return -value if negative else value

    def signed32(self):
        n = self.number() & 0xFFFFFFFF
        return n - (1 << 32) if n >> 31 else n

    # ---- back references
    def remember(self, text):
        if len(self.names) < 10 and text not in self.names:
            self.names.append(text)

    def backref(self):
        n = int(self.char())
        if n >= len(self.names):
            raise _Fail("name back-reference out of range")
        return _Ident(self.names[n])

    # ---- symbols
    def parse(self):
        if self.take("."):
            t = self.type_("result")
            return _VarSym("", t, _Ident("`RTTI Type Descriptor Name'"))
        if self.s.startswith("??@", self.i):
            raise _Fail("MD5-hashed name: MSVC replaced a name too long to keep, so it can't be recovered")
        self.need("?")
        special = self.special()
        if special is not None:
            return special
        name = self.symbol_name()
        sym = self.encoding(name)
        return sym

    def symbol_name(self):
        ident = self.unqualified("leaf")
        qname = self.scope_chain(ident)
        if ident.kind in ("ctor", "dtor"):
            if len(qname.parts) < 2:
                raise _Fail("structor without a class")
            ident.cls = qname.parts[-2]
        if self.leaf is None:
            self.leaf = qname
        return qname

    def unqualified(self, where):
        c = self.peek()
        if c.isdigit():
            return self.backref()
        if self.take("?$"):
            return self.template(where)
        if c == "?":
            self.i += 1
            return self.operator()
        return self.simple(memorize=where == "leaf" or where == "type")

    def simple(self, memorize=True):
        end = self.s.find("@", self.i)
        if end <= self.i:
            raise _Fail("empty name")
        name = self.s[self.i:end]
        self.i = end + 1
        if memorize:
            self.remember(name)
        return _Ident(name)

    def template(self, where):
        saved = self.names, self.params
        self.names, self.params = [], []
        try:
            ident = self.unqualified("leaf")
            ident.targs = self.template_args()
        finally:
            self.names, self.params = saved
        if where in ("scope", "type"):
            if ident.kind in ("ctor", "dtor", "conversion"):
                raise _Fail("structor in a scope")
            self.remember(ident.text())
        return ident

    def template_args(self):
        args = []
        while not self.take("@"):
            if self.i >= len(self.s):
                raise _Fail("template arguments end early")
            if self.take("$S") or self.take("$$V") or self.take("$$$V") or self.take("$$Z"):
                continue
            if self.take("$M"):
                self.type_("drop")
            if self.take("$$Y"):
                args.append(self.type_name())
            elif self.take("$$B"):
                args.append(self.type_("drop"))
            elif self.take("$$C"):
                args.append(self.type_("mangle"))
            elif self.take("$0"):
                args.append(_Literal(str(self.number())))
            elif self.take("$1"):
                sym = self.parse() if self.peek() == "?" else None
                args.append(_Literal("&" + sym.text() if sym is not None else "0"))
            elif self.take("$E?"):
                self.i -= 1
                args.append(_Literal(self.parse().text()))
            elif self.peek(2) in ("$H", "$I", "$J", "$F", "$G"):
                raise _Fail("member-pointer template argument")
            else:
                args.append(self.type_("drop"))
        return args

    def operator(self):
        if self.take("__"):
            c = self.char()
            if c == "K":
                return _Ident('operator ""' + self.simple().name)
            if c not in DUNDER_OPERATORS:
                raise _Fail(f"unknown special name ?__{c}")
            return _Ident(DUNDER_OPERATORS[c], "op")
        if self.take("_"):
            c = self.char()
            if c not in UNDER_OPERATORS:
                raise _Fail(f"unknown special name ?_{c}")
            return _Ident(UNDER_OPERATORS[c], "op")
        c = self.char()
        if c == "0":
            return _Ident("", "ctor")
        if c == "1":
            return _Ident("", "dtor")
        if c == "B":
            return _Ident("", "conversion")
        if c not in OPERATORS:
            raise _Fail(f"unknown operator ?{c}")
        return _Ident(OPERATORS[c], "op")

    def scope_chain(self, ident):
        parts = [ident]
        while not self.take("@"):
            if self.i >= len(self.s):
                raise _Fail("name ends early")
            parts.insert(0, self.scope_piece())
        return _QName(parts)

    def scope_piece(self):
        c = self.peek()
        if c.isdigit():
            return self.backref()
        if self.take("?$"):
            return self.template("scope")
        if self.take("?A"):
            end = self.s.find("@", self.i)
            if end < 0:
                raise _Fail("anonymous namespace ends early")
            self.remember(self.s[self.i:end])          # what MSVC's back-references count (llvm-undname too)
            self.i = end + 1
            return _Ident("`anonymous namespace'")
        m = re.compile(r"\?(\d|[A-P]+@)\?").match(self.s, self.i)
        if m:                                          # `scope'::`N': a name local to a function
            self.i += 1
            n = self.number()
            self.need("?")
            inner = _MsvcDemangler(self.s)
            inner.i = self.i
            sym = inner.parse()
            self.i = inner.i
            return _Ident(f"`{sym.text()}'::`{n}'")
        return self.simple()

    def type_name(self):
        c = self.peek()
        if c.isdigit():
            ident = self.backref()
        elif self.take("?$"):
            ident = self.template("type")
        else:
            ident = self.simple()
        return self.scope_chain(ident)

    # ---- encodings after the name
    def encoding(self, name):
        c = self.peek()
        if c in "01234" and c:
            self.i += 1
            vtype = self.type_("drop")
            if isinstance(vtype, _Pointer):
                vtype.quals |= self.ext_quals()
                child, _member = self.cv()
                if vtype.parent is not None:
                    self.type_name()
                vtype.pointee.quals |= child
            else:
                vtype.quals = self.cv()[0]
            return _VarSym(c, vtype, name)
        sig = self.function_encoding()
        last = name.parts[-1]
        if last.kind == "conversion":
            last.target = sig.ret
        return _FuncSym(sig, name)

    def function_encoding(self):
        extern_c = self.take("$$J0")
        c = self.char()
        if c == "$":
            ex = self.take("R")
            c = self.char()
            if c not in VTORDISP_CLASS:
                raise _Fail("unknown vtordisp thunk class")
            fclass = VTORDISP_CLASS[c] | VIRTUAL | VIRTUAL_ADJ | (VIRTUAL_ADJ_EX if ex else 0)
        elif c in FUNC_CLASS:
            fclass = FUNC_CLASS[c]
        else:
            raise _Fail(f"unknown function class {c!r}")
        if extern_c:
            fclass |= EXTERNC
        thunk = None
        if fclass & STATIC_ADJ:
            thunk = [self.number() & 0xFFFFFFFF]
        elif fclass & VIRTUAL_ADJ:
            thunk = [self.signed32() for _ in range(4 if fclass & VIRTUAL_ADJ_EX else 2)]
            thunk[-1] &= 0xFFFFFFFF
        if fclass & NOPARAMS:
            sig = _FuncSig()
        else:
            sig = self.function_type(not fclass & (GLOBAL | STATIC))
        sig.fclass, sig.thunk = fclass, thunk
        return sig

    def ext_quals(self):
        quals = 0
        self.take("E")                                 # __ptr64: llvm-undname leaves it out, and so do we
        if self.take("I"):
            quals |= RESTRICT
        if self.take("F"):
            quals |= UNALIGNED
        return quals

    def cv(self):
        c = self.char()
        table = {"A": (0, False), "B": (CONST, False), "C": (VOLATILE, False), "D": (CONST | VOLATILE, False),
                 "Q": (0, True), "R": (CONST, True), "S": (VOLATILE, True), "T": (CONST | VOLATILE, True)}
        if c not in table:
            raise _Fail(f"bad qualifier {c!r}")
        return table[c]

    def function_type(self, this_quals):
        sig = _FuncSig()
        if this_quals:
            ext = self.ext_quals()
            sig.unaligned = bool(ext & UNALIGNED)
            if self.take("G"):
                sig.ref = " &"
            elif self.take("H"):
                sig.ref = " &&"
            sig.quals = (ext & RESTRICT) | self.cv()[0]
        c = self.char()
        if c not in CALLING:
            raise _Fail(f"unknown calling convention {c!r}")
        sig.cc = CALLING[c]
        if not self.take("@"):
            sig.ret = self.type_("result")
        sig.params, sig.variadic = self.param_list()
        if self.take("_E"):
            sig.noexcept = True
        elif not self.take("Z"):
            raise _Fail("missing end of function type")
        return sig

    def param_list(self):
        if self.take("X"):
            return [], False
        params = []
        while True:
            c = self.peek()
            if not c:
                raise _Fail("parameter list ends early")
            if c == "@":
                self.i += 1
                return params, False
            if c == "Z":
                self.i += 1
                return params, True
            if c.isdigit():
                self.i += 1
                if int(c) >= len(self.params):
                    raise _Fail("parameter back-reference out of range")
                params.append(self.params[int(c)])
                continue
            start = self.i
            t = self.type_("drop")
            params.append(t)
            if self.i - start > 1 and len(self.params) < 10:
                self.params.append(t)

    # ---- types
    def type_(self, mode):
        quals = 0
        if mode == "mangle":
            quals = self.cv()[0]
        elif mode == "result" and self.take("?"):
            quals = self.cv()[0]
        c = self.peek()
        if not c:
            raise _Fail("type expected")
        if c in "TUVW":
            t = self.tag()
        elif self.s.startswith("$$Q", self.i) or self.s.startswith("$$R", self.i) or c in "APQRSB":
            t = self.pointer()
        elif c == "Y":
            t = self.array()
        elif self.take("$$A8@@"):
            t = self.function_type(True)
        elif self.take("$$A6"):
            t = self.function_type(False)
        elif c == "?":
            self.i += 1
            ident = self.backref() if self.peek().isdigit() else (self.template("type") if self.take("?$")
                                                                   else self.simple())
            self.need("@")
            t = _Custom(ident)
        else:
            t = self.primitive()
        t.quals |= quals
        return t

    def primitive(self):
        if self.take("$$T"):
            return _Prim("std::nullptr_t")
        c = self.char()
        if c in PRIMITIVES:
            return _Prim(PRIMITIVES[c])
        if c == "_":
            c = self.char()
            if c in UNDERSCORE_PRIMITIVES:
                return _Prim(UNDERSCORE_PRIMITIVES[c])
        raise _Fail(f"unknown type code {c!r}")

    def tag(self):
        c = self.char()
        if c == "W":
            if self.char() not in "01234567":
                raise _Fail("bad enum")
        kind = {"T": "union", "U": "struct", "V": "class", "W": "enum"}[c]
        return _Tag(kind, self.type_name())

    def pointer(self):
        if self.take("$$Q"):
            affinity, quals = "&&", 0
        elif self.take("$$R"):
            affinity, quals = "&&", VOLATILE
        else:
            affinity, quals = {"A": ("&", 0), "B": ("&", VOLATILE), "P": ("*", 0), "Q": ("*", CONST),
                               "R": ("*", VOLATILE), "S": ("*", CONST | VOLATILE)}[self.char()]
        if self.take("6"):
            return _Pointer(affinity, quals, self.function_type(False))
        ext = self.ext_quals()
        if self.take("8"):
            parent = self.type_name()
            p = _Pointer(affinity, quals | (ext & RESTRICT), self.function_type(True), parent)
        else:
            child, member = self.cv()
            if member:
                parent = self.type_name()
                pointee = self.type_("drop")
                pointee.quals = child
                p = _Pointer(affinity, quals | (ext & RESTRICT), pointee, parent)
            else:
                pointee = self.type_("drop")
                pointee.quals |= child
                p = _Pointer(affinity, quals | (ext & RESTRICT), pointee)
        p.unaligned = bool(ext & UNALIGNED)
        return p

    def array(self):
        self.need("Y")
        rank = self.number()
        if rank <= 0:
            raise _Fail("bad array rank")
        dims = [self.number() for _ in range(rank)]
        quals = self.cv()[0] if self.take("$$C") else 0
        a = _Array(dims, self.type_("drop"))
        a.quals = quals
        return a

    # ---- special names (vftables, RTTI, string literals ...)
    def special(self):
        tables = (("?_7", "`vftable'"), ("?_8", "`vbtable'"), ("?_S", "`local vftable'"),
                  ("?_R4", "`RTTI Complete Object Locator'"))
        for prefix, label in tables:
            if self.take(prefix):
                qname = self.scope_chain(_Ident(label))
                if self.char() not in "67":
                    raise _Fail("bad table symbol")
                quals = self.cv()[0]
                o = _Out()
                _quals(o, quals, False)
                text = (o.s + " " if o.s else "") + qname.text()
                if not self.take("@"):
                    text += "{for `" + self.type_name().text() + "'}"
                return _Literal(text)
        if self.take("?_R0"):
            t = self.type_("result")
            self.need("@8")
            return _Literal(t.text() + " `RTTI Type Descriptor'")
        if self.take("?_R1"):
            nums = [self.number() & 0xFFFFFFFF, self.signed32(), self.number() & 0xFFFFFFFF,
                    self.number() & 0xFFFFFFFF]
            qname = self.scope_chain(_Ident("`RTTI Base Class Descriptor at (" + ", ".join(map(str, nums)) + ")'"))
            self.need("8")
            return _Literal(qname.text())
        for prefix, label in (("?_R2", "`RTTI Base Class Array'"), ("?_R3", "`RTTI Class Hierarchy Descriptor'")):
            if self.take(prefix):
                qname = self.scope_chain(_Ident(label))
                self.need("8")
                return _Literal(qname.text())
        if self.take("?_C"):
            return _Literal(self.string_literal())
        if self.take("?_B") or self.take("?__J"):
            label = "`local static guard'" if self.s[self.i - 1] == "B" else "`local static thread guard'"
            ident = _Ident(label)
            qname = self.scope_chain(ident)
            if not (self.take("4IA") or self.take("5")):
                raise _Fail("bad static guard")
            if self.i < len(self.s):
                ident.name += "{" + str(self.number()) + "}"
            return _Literal(qname.text())
        if self.take("?_9"):
            ident = _Ident("`vcall'")
            qname = self.scope_chain(ident)
            self.need("$B")
            ident.name += "{" + str(self.number()) + ", {flat}}"
            self.need("A")
            c = self.char()
            return _Literal(f"[thunk]: {CALLING.get(c, '?')} {qname.text()}")
        for prefix, label in (("?__E", "`dynamic initializer for "), ("?__F", "`dynamic atexit destructor for ")):
            if self.take(prefix):
                if self.take("?"):
                    inner = _MsvcDemangler(self.s)
                    inner.i = self.i
                    var = inner.symbol_name()
                    vsym = inner.encoding(var)
                    self.i = inner.i
                    self.need("@")
                    self.take("@")
                    sig = self.function_encoding()
                    return _FuncSym(sig, _QName([_Ident(label + "`" + vsym.text() + "''")]))
                qname = self.symbol_name()
                sym = self.encoding(qname)
                if not isinstance(sym, _FuncSym):
                    raise _Fail("bad dynamic initializer")
                sym.name = _QName([_Ident(label + "'" + qname.text() + "''")])
                return sym
        return None

    def string_literal(self):
        self.need("@_")
        wide = self.char()
        if wide not in "01":
            raise _Fail("bad string literal")
        size = self.number()
        end = self.s.find("@", self.i)
        if end < 0:
            raise _Fail("bad string literal")
        self.i = end + 1                               # skip the CRC
        data = bytearray()
        while not self.take("@"):
            data.append(self.char_literal())
        if wide == "1":
            chars = [data[i] << 8 | data[i + 1] for i in range(0, len(data) - 1, 2)]
            prefix, unit = "L", 2
        else:
            chars, prefix, unit = list(data), "", 1
        truncated = size > len(data)
        if not truncated and chars and chars[-1] == 0:
            chars = chars[:-1]
        text = "".join(_escape(c) for c in chars)
        del unit
        return f'{prefix}"{text}"' + ("..." if truncated else "")

    def char_literal(self):
        c = self.char()
        if c != "?":
            return ord(c)
        c = self.char()
        if c == "$":
            hi, lo = self.char(), self.char()
            if not ("A" <= hi <= "P" and "A" <= lo <= "P"):
                raise _Fail("bad character")
            return (ord(hi) - 65) << 4 | (ord(lo) - 65)
        if c.isdigit():
            return ord(CHAR_DIGITS[int(c)])
        if "a" <= c <= "z":
            return 0xE1 + ord(c) - ord("a")
        if "A" <= c <= "Z":
            return 0xC1 + ord(c) - ord("A")
        raise _Fail("bad character")


def _escape(c):
    table = {0: "\\0", 39: "\\'", 34: '\\"', 92: "\\\\", 7: "\\a", 8: "\\b", 12: "\\f", 10: "\\n", 13: "\\r",
             9: "\\t", 11: "\\v"}
    if c in table:
        return table[c]
    if 0x1F < c < 0x7F:
        return chr(c)
    return f"\\x{c:X}"


def msvc_demangle(symbol):
    """(text or None, details) for one MSVC name."""
    d = _MsvcDemangler(symbol)
    try:
        sym = d.parse()
        text = sym.text()
    except (_Fail, IndexError, KeyError, ValueError, RecursionError) as e:
        partial = d.leaf.text() if d.leaf is not None else None
        why = str(e) if isinstance(e, _Fail) else "unexpected code"
        return None, {"partial": partial, "undecoded": symbol[d.i:][:80], "why": why}
    info = {}
    if isinstance(sym, _FuncSym):
        sig = sym.sig
        info = {"kind": "function", "name": sym.name.text(), "calling_convention": sig.cc or None,
                "returns": sig.ret.text() if sig.ret is not None else None,
                "params": [p.text() for p in sig.params] + (["..."] if sig.variadic else [])}
        for bit, word in ((PUBLIC, "public"), (PROTECTED, "protected"), (PRIVATE, "private")):
            if sig.fclass & bit:
                info["access"] = word
        if sig.fclass & VIRTUAL:
            info["virtual"] = True
        if sig.fclass & STATIC and not sig.fclass & GLOBAL:
            info["static"] = True
    elif isinstance(sym, _VarSym):
        info = {"kind": "variable", "name": sym.name.text(), "type": sym.vtype.text() if sym.vtype else None}
    if d.i < len(symbol) and symbol[d.i:] != "@":
        info["trailing"] = symbol[d.i:]
    return text, info


def _c_decoration(s):
    """Plain C names and the decorations 32-bit MSVC adds to them, and a few compiler constant names."""
    m = re.fullmatch(r"__real@([0-9a-fA-F]{8}|[0-9a-fA-F]{16})", s)
    if m:
        bits = int(m.group(1), 16)
        fmt = "f32" if len(m.group(1)) == 8 else "f64"
        report, _ = _format_report(bits, fmt)
        return f"{fmt} constant {report['value']}", "compiler constant"
    m = re.fullmatch(r"__xmm@([0-9a-fA-F]{32})", s)
    if m:
        value = int(m.group(1), 16)
        lanes = [(value >> (32 * i)) & 0xFFFFFFFF for i in range(4)]
        return "16-byte constant, f32 lanes x,y,z,w = " + ", ".join(
            _format_report(w, "f32")[0]["value"] for w in lanes), "compiler constant"
    m = re.fullmatch(r"_([A-Za-z_$][\w$]*)@(\d+)", s)
    if m:
        return f"{m.group(1)} (__stdcall, {m.group(2)} bytes of arguments)", "C name, x86 __stdcall decoration"
    m = re.fullmatch(r"@([A-Za-z_$][\w$]*)@(\d+)", s)
    if m:
        return f"{m.group(1)} (__fastcall, {m.group(2)} bytes of arguments)", "C name, x86 __fastcall decoration"
    m = re.fullmatch(r"([A-Za-z_$][\w$]*)@@(\d+)", s)
    if m:
        return f"{m.group(1)} (__vectorcall, {m.group(2)} bytes of arguments)", "C name, __vectorcall decoration"
    if re.fullmatch(r"_[A-Za-z$][\w$]*", s):
        return s[1:], "C name; on 32-bit x86 a leading _ is the __cdecl decoration (no _ on x64 or PowerPC)"
    return None, None


def _itanium(symbol):
    """Itanium C++ ABI names (GCC, Clang, the PS3's SNC) through the system's c++filt."""
    program = shutil.which("c++filt") or shutil.which("llvm-cxxfilt")
    name = symbol[1:] if symbol.startswith("__Z") else symbol
    out = {"scheme": "itanium", "input": symbol}
    if not program:
        out.update(demangled=None, note="c++filt isn't on PATH on this computer (it comes with GNU binutils or "
                                        "LLVM), so _Z names can't be decoded here")
        return out
    if len(name) > 4096 or not re.fullmatch(r"[A-Za-z0-9_.$]+", name):
        raise ValueError("an Itanium name is letters, digits, _ . and $ only")
    try:
        done = subprocess.run([program, name], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        out.update(demangled=None, note=f"c++filt failed: {e}")
        return out
    text = done.stdout.strip()
    if done.returncode or not text or text == name:
        out.update(demangled=None, note="c++filt couldn't decode it")
    else:
        out.update(demangled=text, via=os.path.basename(program))
    return out


def _demangle_mode(args):
    symbol = str(args.get("value") or "").strip()
    if not symbol:
        raise ValueError("demangle mode needs value: the mangled symbol")
    if len(symbol) > 4096:
        raise ValueError("value is at most 4096 characters")
    prefix = ""
    if symbol.startswith("__imp_"):
        symbol, prefix = symbol[6:], "import pointer (__imp_) to "
    if symbol.startswith(("_Z", "__Z")):
        out = _itanium(symbol)
        if prefix and out.get("demangled"):
            out["demangled"] = prefix + out["demangled"]
        return out
    if symbol.startswith(("?", ".?")):
        text, info = msvc_demangle(symbol)
        out = {"scheme": "msvc", "input": symbol}
        if text is None:
            out.update(demangled=None, complete=False, **info)
            out["note"] = "partly decoded: " + info["why"]
            return out
        out.update(demangled=prefix + text, complete=True, **info)
        return out
    text, note = _c_decoration(symbol)
    if text is None:
        return {"scheme": "none", "input": symbol, "demangled": prefix + symbol,
                "note": "not a mangled C++ name (MSVC names start with ?, Itanium ones with _Z)"}
    return {"scheme": "c", "input": symbol, "demangled": prefix + text, "note": note}


# =========================================================================== xbox_exe
# XBE header layout: Xbox Dev Wiki, "Xbe" (xboxdevwiki.net/Xbe), image header offsets 0x000-0x180.
# Certificate and section header field order: Cxbx-Reloaded src/common/xbe/Xbe.h and pyxbe (mborgerson/pyxbe,
# xbe/__init__.py) agree: certificate = size, time, title ID, title name (40 UTF-16 chars), ...; section =
# flags, virtual address, virtual size, raw address, raw size, name address, ... , 20-byte digest (0x38 bytes).
# XOR keys. Retail and debug, four sources agree: Xbox Dev Wiki "Xbe", Cxbx-Reloaded Xbe.h (XOR_EP_RETAIL ...),
# pyxbe (ENTRY_RETAIL ...), and the Rust xbe crate (docs.rs/crate/xbe 0.1.1, ENTRY_XOR_RETAIL ...).
# Chihiro: Cxbx-Reloaded Xbe.h only (XOR_EP_CHIHIRO, XOR_KT_CHIHIRO). Beta: Xbox Dev Wiki only.
XOR_KEYS = {    # name: (entry point key, kernel thunk key)
    "retail": (0xA8FC57AB, 0x5B6D40B6),
    "debug": (0x94859D4B, 0xEFB1F152),
    "chihiro": (0x40B5C16E, 0x2290059D),
    "beta": (0xE682F45B, 0x46437DCD),
}
XOR_CHECKED = {"retail": "4 sources", "debug": "4 sources", "chihiro": "1 source (Cxbx-Reloaded)",
               "beta": "1 source (Xbox Dev Wiki)"}
MAX_HEADER = 16 << 20      # a real XBE or XEX header is far smaller; anything bigger is not a header
PLAUSIBLE = (0x00010000, 0x08000000)   # XBE images load at 0x10000, and the largest Xbox (devkit) has 128 MiB


def _read_header(path):
    """The file's header bytes (only what the header says it holds), with checks."""
    if not path:
        raise ValueError("path is needed: the .xbe or .xex file")
    p = Path(str(path)).expanduser()
    if not p.is_file():
        raise ValueError(f"no such file: {p}")
    size = p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(0x200)
        if head[:4] == b"XBEH":
            if len(head) < 0x178:
                raise ValueError("XBE file too short for its image header")
            want = struct.unpack_from("<I", head, 0x108)[0]
        elif head[:4] == b"XEX2":
            if len(head) < 0x18:
                raise ValueError("XEX file too short for its header")
            want = struct.unpack_from(">I", head, 0x8)[0]
        elif head[:3] == b"XEX":
            raise ValueError(f"an older XEX format ({head[:4].decode('latin-1')!r}); only XEX2 is decoded")
        else:
            raise ValueError("not an XBE (no XBEH marker) or XEX2 file (no XEX2 marker)")
        if want > MAX_HEADER:
            raise ValueError(f"the header says it is {want} bytes, over 16 MiB: not a sane header")
        if want > size:
            raise ValueError(f"the header says it is {want} bytes but the file has only {size}")
        f.seek(0)
        return p, f.read(max(want, len(head))), size


def _u32(buf, offset, label, big=False):
    if offset < 0 or offset + 4 > len(buf):
        raise ValueError(f"{label} is outside the header (offset 0x{offset:x})")
    return struct.unpack_from(">I" if big else "<I", buf, offset)[0]


def _cstr(buf, offset, limit=260):
    if not 0 <= offset < len(buf):
        return None
    end = buf.find(b"\0", offset, offset + limit)
    return buf[offset:end if end >= 0 else offset + limit].decode("latin-1")


def _xbe_sections(buf, base):
    count = _u32(buf, 0x11C, "number of sections")
    table = _u32(buf, 0x120, "section headers address") - base
    if count > 1000:
        raise ValueError(f"{count} sections: not a sane XBE")
    sections = []
    for i in range(count):
        off = table + i * 0x38
        flags, va, vsize, raw, rsize, name_addr = (_u32(buf, off + 4 * k, f"section {i}") for k in range(6))
        sections.append({"name": _cstr(buf, name_addr - base, 64) or f"#{i}", "va": va, "vsize": vsize,
                         "raw": raw, "rsize": rsize, "flags": flags})
    return sections


def _section_of(sections, va):
    for s in sections:
        if s["va"] <= va < s["va"] + max(s["vsize"], s["rsize"]):
            return s
    return None


def _pick_key(entry_raw, thunk_raw, base, image_size, sections):
    """Each key's decoded entry and thunk; a key fits when both land inside sections of the image."""
    results = {}
    for name, (ep_key, kt_key) in XOR_KEYS.items():
        entry, thunk = entry_raw ^ ep_key, thunk_raw ^ kt_key
        in_image = all(base <= a < base + image_size for a in (entry, thunk))
        in_sections = all(_section_of(sections, a) for a in (entry, thunk)) if sections else in_image
        results[name] = (entry, thunk, in_image and in_sections)
    return results


def _kernel_table(path=None):
    """{ordinal: name} from the built-in Original Xbox table, or a user TSV (ordinal<TAB>name)."""
    source = Path(path) if path else DATA / "xboxkrnl_ordinals.tsv"
    try:
        if source.stat().st_size > 4 << 20:
            raise ValueError("the table file is over 4 MiB")
        text = source.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise ValueError(f"can't read the ordinal table {source}: {e.strerror or e}") from None
    table = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if not line.strip() or line.lstrip().startswith("#") or len(parts) < 2:
            continue
        try:
            table[int(parts[0].strip(), 0)] = parts[1].strip()
        except ValueError:
            continue
    if not table:
        raise ValueError(f"no ordinal<TAB>name lines in {source}")
    return table


def _xbe_header(p, buf, size, full):
    base = _u32(buf, 0x104, "base address")
    image_size = _u32(buf, 0x10C, "size of image")
    sections = _xbe_sections(buf, base)
    entry_raw, thunk_raw = _u32(buf, 0x128, "entry point"), _u32(buf, 0x158, "kernel thunk address")
    keys = _pick_key(entry_raw, thunk_raw, base, image_size, sections)
    fitting = [k for k, v in keys.items() if v[2]]
    out = {"format": "xbe", "file_size": size, "base": f"0x{base:08x}",
           "size_of_headers": f"0x{_u32(buf, 0x108, 'size of headers'):x}", "size_of_image": f"0x{image_size:x}",
           "entry_raw": f"0x{entry_raw:08x}", "thunk_raw": f"0x{thunk_raw:08x}"}
    if fitting:
        key = fitting[0]
        entry, thunk, _ = keys[key]
        out.update(key=key, entry=f"0x{entry:08x}", kernel_thunk=f"0x{thunk:08x}")
        if len(fitting) > 1:
            out["other_keys_fitting"] = fitting[1:]
    else:
        out["key"] = "none fits (entry and thunk land outside the sections with every known key)"
    stamp = _u32(buf, 0x114, "time")
    out["time"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(stamp))
    cert = _u32(buf, 0x118, "certificate address") - base
    title_id = _u32(buf, cert + 8, "title ID")
    name_bytes = buf[cert + 0xC:cert + 0xC + 80]
    if len(name_bytes) < 80:
        raise ValueError("certificate is outside the header")
    title = name_bytes.decode("utf-16-le", errors="replace").split("\0", 1)[0]
    pub = bytes([title_id >> 24, (title_id >> 16) & 0xFF])
    out["title_id"] = f"0x{title_id:08x}" + (f" ({pub.decode()}-{title_id & 0xFFFF:03d})"
                                             if all(0x20 < b < 0x7F for b in pub) else "")
    out["title"] = title
    region = _u32(buf, cert + 0xA0, "game region")
    out["region"] = ", ".join(w for bit, w in ((1, "North America"), (2, "Japan"), (4, "rest of world"),
                                                (0x80000000, "manufacturing")) if region & bit) or f"0x{region:x}"
    out["version"] = f"0x{_u32(buf, cert + 0xAC, 'certificate version'):x}"
    debug_name = _cstr(buf, _u32(buf, 0x150, "debug file name address") - base)
    if debug_name:
        out["debug_file_name"] = debug_name
    libs = []
    lib_count, lib_addr = _u32(buf, 0x160, "library count"), _u32(buf, 0x164, "library versions address") - base
    for i in range(min(lib_count, 200)):
        off = lib_addr + 16 * i
        if off + 16 > len(buf):
            break
        name = buf[off:off + 8].split(b"\0", 1)[0].decode("latin-1")
        major, minor, build = struct.unpack_from("<HHH", buf, off + 8)
        libs.append(f"{name} {major}.{minor}.{build}")
    if libs:
        out["libraries"] = libs
    out["sections"] = [{"name": s["name"], "va": f"0x{s['va']:08x}", "vsize": f"0x{s['vsize']:x}",
                        "file_offset": f"0x{s['raw']:x}", "file_size": f"0x{s['rsize']:x}",
                        "flags": ",".join(w for bit, w in ((1, "write"), (2, "preload"), (4, "exec"))
                                          if s["flags"] & bit)} for s in sections]
    if fitting:                                       # the kernel imports: the thunk table, read from the file
        thunk = keys[fitting[0]][1]
        s = _section_of(sections, thunk)
        if s and thunk - s["va"] < s["rsize"]:
            with open(p, "rb") as f:
                f.seek(s["raw"] + thunk - s["va"])
                data = f.read(4 * 400)
            table = _kernel_table()
            imports = []
            for (value,) in struct.iter_unpack("<I", data[:len(data) // 4 * 4]):
                if value == 0:
                    break
                ordinal = value & 0x7FFFFFFF
                imports.append(f"{ordinal} {table.get(ordinal, '?')}")
            out["kernel_import_count"] = len(imports)
            out["kernel_imports"] = imports if full else imports[:16] + (["... (full: true for all)"]
                                                                         if len(imports) > 16 else [])
    return out


XEX_KEYS = {0x000002FF: "resource info", 0x000003FF: "file format info", 0x000005FF: "delta patch descriptor",
            0x00000405: "base reference", 0x000080FF: "bounding path", 0x00008105: "device ID",
            0x00010001: "original base address", 0x00010100: "entry point", 0x00010201: "image base address",
            0x000103FF: "import libraries", 0x00018002: "checksum and timestamp",
            0x00018102: "enabled for callcap", 0x00018200: "enabled for fastcap",
            0x000183FF: "original PE name", 0x000200FF: "static libraries", 0x00020104: "TLS info",
            0x00020200: "default stack size", 0x00020301: "default file system cache size",
            0x00020401: "default heap size", 0x00028002: "page heap size and flags", 0x00030000: "system flags",
            0x00040006: "execution info", 0x00040201: "title workspace size", 0x00040310: "game ratings",
            0x00040404: "LAN key", 0x000405FF: "Xbox 360 logo", 0x000406FF: "multidisc media IDs",
            0x000407FF: "alternate title IDs", 0x00040801: "additional title memory",
            0x00E10402: "exports by name"}
XEX_FLAGS = ((1, "title"), (2, "exports to title"), (4, "system debugger"), (8, "DLL"), (0x10, "module patch"),
             (0x20, "full patch"), (0x40, "delta patch"), (0x80, "user mode"))


def _xex_version(v):
    """major.minor.build.qfe, major in the top 4 bits (emoose's idaxex declares QFE:8 Build:16 Minor:4 Major:4
    from the low bit up; Xenia declares the same fields in the opposite order, so this layout is one reading)."""
    return f"{v >> 28}.{(v >> 24) & 0xF}.{(v >> 8) & 0xFFFF}.{v & 0xFF}"


def _xex_header(buf, size, full):
    # Layout and keys: Xenia src/xenia/kernel/util/xex2_info.h (xex2_header, xex2_header_keys,
    # xex2_opt_execution_info, xex2_opt_tls_info, xex2_opt_import_libraries, xex2_security_info) and the Free60
    # wiki "XEX" page (key & 0xFF: 0x00/0x01 = value held inline, 0xFF = data starts with its size, else
    # size in dwords). Nothing is decrypted or decompressed; keys and signatures are not printed.
    flags = _u32(buf, 4, "module flags", True)
    security = _u32(buf, 0x10, "security info offset", True)
    count = _u32(buf, 0x14, "optional header count", True)
    if count > 512:
        raise ValueError(f"{count} optional headers: not a sane XEX2 header")
    out = {"format": "xex2", "file_size": size,
           "module_flags": f"0x{flags:x} (" + (", ".join(w for b, w in XEX_FLAGS if flags & b) or "none") + ")",
           "header_size": f"0x{_u32(buf, 8, 'header size', True):x}", "security_info_offset": f"0x{security:x}"}
    headers = []
    for i in range(count):
        key = _u32(buf, 0x18 + 8 * i, f"optional header {i}", True)
        value = _u32(buf, 0x1C + 8 * i, f"optional header {i}", True)
        name = XEX_KEYS.get(key, "unknown")
        item = {"key": f"0x{key:08x}", "name": name}
        inline = key & 0xFF in (0, 1)
        try:
            if inline:
                item["value"] = f"0x{value:x}"
            else:
                item["offset"] = f"0x{value:x}"
            if key == 0x000183FF or key == 0x000080FF:
                item["text"] = _cstr(buf, value + 4, 260)
            elif key == 0x000103FF:
                str_size, libs = _u32(buf, value + 4, "import strings", True), _u32(buf, value + 8, "imports", True)
                raw = buf[value + 12:value + 12 + str_size]
                names = [n.decode("latin-1") for n in raw.split(b"\0") if n][:libs]
                item["libraries"] = names
            elif key == 0x00040006:
                media, version, base_version, title = (_u32(buf, value + 4 * k, "execution info", True)
                                                       for k in range(4))
                if value + 0x18 > len(buf):
                    raise ValueError("execution info is outside the header")
                platform, exe_type, disc, discs = buf[value + 0x10:value + 0x14]
                item.update(title_id=f"0x{title:08x}", media_id=f"0x{media:08x}", version=_xex_version(version),
                            base_version=_xex_version(base_version), disc=f"{disc}/{discs}",
                            platform=platform, executable_type=exe_type)
            elif key == 0x00020104:
                slots, raw_addr, data_size, raw_size = (_u32(buf, value + 4 * k, "TLS info", True) for k in range(4))
                item.update(slot_count=slots, raw_data_address=f"0x{raw_addr:x}", data_size=data_size,
                            raw_data_size=raw_size)
            elif key == 0x000003FF:
                if value + 8 > len(buf):
                    raise ValueError("file format info is outside the header")
                enc, comp = struct.unpack_from(">HH", buf, value + 4)
                item.update(encryption={0: "none", 1: "encrypted"}.get(enc, str(enc)),
                            compression={0: "none", 1: "basic", 2: "LZX (normal)", 3: "delta"}.get(comp, str(comp)))
            elif key in (0x000200FF, 0x000002FF) and full:
                length = _u32(buf, value, item["name"], True)
                entries = []
                for off in range(value + 4, min(value + length, len(buf)) - 15, 16):
                    label = buf[off:off + 8].split(b"\0", 1)[0].decode("latin-1")
                    if key == 0x000200FF:
                        major, minor, build = struct.unpack_from(">HHH", buf, off + 8)
                        entries.append(f"{label} {major}.{minor}.{build}.{buf[off + 15]}")
                    else:
                        addr, rsize = struct.unpack_from(">II", buf, off + 8)
                        entries.append(f"{label} at 0x{addr:08x} size 0x{rsize:x}")
                item["entries"] = entries
            elif key == 0x00040404:
                item.pop("offset", None)
                item["note"] = "present (key not shown)"
        except ValueError as e:
            item["error"] = str(e)
        headers.append(item)
    out["optional_headers"] = headers
    try:
        out["security"] = {"image_size": f"0x{_u32(buf, security + 4, 'image size', True):x}",
                           "load_address": f"0x{_u32(buf, security + 0x110, 'load address', True):08x}",
                           "region": f"0x{_u32(buf, security + 0x178, 'region', True):08x}",
                           "allowed_media": f"0x{_u32(buf, security + 0x17C, 'allowed media', True):08x}",
                           "page_descriptors": _u32(buf, security + 0x180, "page descriptors", True)}
    except ValueError as e:
        out["security"] = {"error": str(e)}
    return out


def _header_mode(args):
    p, buf, size = _read_header(args.get("path"))
    if buf[:4] == b"XBEH":
        return _xbe_header(p, buf, size, bool(args.get("full")))
    return _xex_header(buf, size, bool(args.get("full")))


def _xor_mode(args):
    if args.get("entry") in (None, "") and args.get("thunk") in (None, ""):
        raise ValueError("xor mode needs entry and/or thunk: the raw values from the XBE header")
    entry = _number(args["entry"], "entry", 32) & 0xFFFFFFFF if args.get("entry") not in (None, "") else None
    thunk = _number(args["thunk"], "thunk", 32) & 0xFFFFFFFF if args.get("thunk") not in (None, "") else None
    lo, hi = PLAUSIBLE
    rows, fits = {}, []
    for name, (ep_key, kt_key) in XOR_KEYS.items():
        row, ok = {}, True
        if entry is not None:
            row["entry"] = f"0x{entry ^ ep_key:08x}"
            ok &= lo <= entry ^ ep_key < hi
        if thunk is not None:
            row["thunk"] = f"0x{thunk ^ kt_key:08x}"
            ok &= lo <= thunk ^ kt_key < hi
        row["plausible"] = ok
        row["key_checked_by"] = XOR_CHECKED[name]
        rows[name] = row
        if ok:
            fits.append(name)
    return {"keys": rows, "plausible": fits or ["none"],
            "range": f"plausible = 0x{lo:08x}..0x{hi - 1:08x} (header mode checks against the real sections)"}


def _kernel_mode(args):
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("kernel mode needs query: an ordinal (or 0x800000nn thunk value) or a name")
    table = _kernel_table(args.get("table") or None)
    source = "user table" if args.get("table") else "Original Xbox xboxkrnl.exe (built-in)"
    try:
        number = int(query, 0)
    except ValueError:
        number = None
    if number is not None:
        if number & 0x80000000:
            number &= 0x7FFFFFFF                      # a thunk table entry: 0x80000000 | ordinal
        name = table.get(number)
        out = {"ordinal": number, "name": name, "table": source}
        if name is None:
            out["note"] = "no such ordinal in the table"
        return out
    lower = query.lower()
    by_name = {v.lower(): k for k, v in table.items()}
    if lower in by_name:
        return {"ordinal": by_name[lower], "hex": f"0x{by_name[lower]:x}", "name": table[by_name[lower]],
                "thunk_value": f"0x{0x80000000 | by_name[lower]:08x}", "table": source}
    partial = [f"{k} {v}" for k, v in sorted(table.items()) if lower in v.lower()][:20]
    close = difflib.get_close_matches(lower, list(by_name), n=5, cutoff=0.6)
    return {"name": None, "table": source, "containing": partial,
            "close_matches": [f"{by_name[c]} {table[by_name[c]]}" for c in close]}


def _addr_mode(args):
    p, buf, size = _read_header(args.get("path"))
    if buf[:4] != b"XBEH":
        raise ValueError("addr mode reads XBE files only (XEX contents are compressed or encrypted)")
    base = _u32(buf, 0x104, "base address")
    headers_size = _u32(buf, 0x108, "size of headers")
    sections = _xbe_sections(buf, base)
    if args.get("address") not in (None, ""):
        va = _number(args["address"], "address", 32) & 0xFFFFFFFF
        if base <= va < base + headers_size:
            return {"address": f"0x{va:08x}", "file_offset": f"0x{va - base:x}", "in": "XBE headers"}
        s = _section_of(sections, va)
        if s is None:
            return {"address": f"0x{va:08x}", "file_offset": None, "note": "not inside any section"}
        delta = va - s["va"]
        if delta >= s["rsize"]:
            return {"address": f"0x{va:08x}", "file_offset": None, "section": s["name"],
                    "note": "past the section's file data (zero-filled when loaded)"}
        return {"address": f"0x{va:08x}", "file_offset": f"0x{s['raw'] + delta:x}", "section": s["name"],
                "section_offset": f"0x{delta:x}"}
    if args.get("offset") not in (None, ""):
        off = _number(args["offset"], "offset", 32)
        if 0 <= off < headers_size:
            return {"file_offset": f"0x{off:x}", "address": f"0x{base + off:08x}", "in": "XBE headers"}
        for s in sections:
            if s["raw"] <= off < s["raw"] + s["rsize"]:
                return {"file_offset": f"0x{off:x}", "address": f"0x{s['va'] + off - s['raw']:08x}",
                        "section": s["name"]}
        return {"file_offset": f"0x{off:x}", "address": None, "note": "not inside any section's file data"}
    raise ValueError("addr mode needs address (virtual) or offset (in the file)")
