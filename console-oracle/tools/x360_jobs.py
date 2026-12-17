#!/usr/bin/env python3
"""Makes the Xbox 360's job set: batch files for `garlic-queue oracle batch FILE --on x360` (garlic_queue/oracle_batch.py),
with the answer each case should give worked out here from the architecture.

The jobs are the questions only a 360 settles:
  01-mode           is the program running in 32-bit mode, as 360 games do? Run first: 02 and 03 mean nothing otherwise
  02-cr0            CR0 of every integer record form: from the low word in 32-bit mode
  03-carry          XER CA, OV and SO of the add and subtract family: the carry out of bit 32
  04-rounding       the scalar FPU in all four FPSCR rounding modes, with every FPSCR flag
  05-denormals      denormal inputs and results: kept by the scalar FPU, flushed by the vector unit; FPSCR NI
  06-vmx128         the VMX128 arithmetic, compares, packs, shifts and permutes (no public specification)
  07-d3d            vpkd3d128 and vupkd3d128, every type, mode and shift
  08-memory         dcbz's size, partial vector loads and stores, float loads and stores of odd values
  09-estimates      the estimate instructions' own tables (they may differ from the PS3's)
  90-risky-java     the vector unit with NJ off and denormals: may raise an exception that stops the program
  91-risky-unaligned  unaligned integer loads and stores: the same
Cases carry "expect" where the architecture defines the answer. Where nobody knows it, they carry "models": what our
recompiler computes ("sdk") beside the other readings, and the summary says which one the console agrees with.

  python3 -I x360_jobs.py make OUT_DIR              the 360's files
  python3 -I x360_jobs.py make OUT_DIR --target ps3  the cases a PS3 can run, with 64-bit-mode answers: this checks the
                                                    answers worked out here against a real PowerPC
  python3 -I x360_jobs.py add-ps3 JOB RESULTS...    puts a PS3's recorded answers into a 360 job as the model "ps3"
[console-oracles 2026-12-15]
"""
from __future__ import annotations

import argparse
import json
import math
import random
import struct
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "oracle"))
import ops_table as T  # noqa: E402

M32, M64, M128 = (1 << 32) - 1, (1 << 64) - 1, (1 << 128) - 1
SO, OV, CA = 0x80000000, 0x40000000, 0x20000000
NJ = 0x00010000
SAT = 1


def s32(x): return (x & M32) - ((x & 0x80000000) << 1)
def s64(x): return (x & M64) - ((x & (1 << 63)) << 1)


# ------------------------------------------------------------------------------------------------ integer unit

def mask64(mb, me):
    """Power ISA MASK(mb, me), bit 0 = most significant; wraps when mb > me."""
    bits = range(mb, me + 1) if mb <= me else list(range(mb, 64)) + list(range(0, me + 1))
    return sum(1 << (63 - b) for b in bits)


def integer(op, imm, a, b, xer, mode):
    """(rD, defined rD bits, xer, cr, defined cr bits) for an integer op of the table. mode is 32 or 64."""
    width, full = mode, (1 << mode) - 1
    rec, name = op.endswith("."), op.rstrip(".")
    oe = name.endswith("o")
    name = name[:-1] if oe else name
    ca_in = 1 if xer & CA else 0
    sums = {"add": (a, b, 0), "addc": (a, b, 0), "adde": (a, b, ca_in), "subf": (~a & M64, b, 1),
            "subfc": (~a & M64, b, 1), "subfe": (~a & M64, b, ca_in), "neg": (~a & M64, 0, 1),
            "addze": (a, 0, ca_in), "addme": (a, M64, ca_in), "subfze": (~a & M64, 0, ca_in),
            "subfme": (~a & M64, M64, ca_in)}
    if imm and name in ("addic", "subfic"):
        sums = {"addic": (a, imm[0] & M64, 0), "subfic": (~a & M64, imm[0] & M64, 1)}
    ca = ov = None
    rd_mask, cr_defined = M64, True
    lo = a & M32
    if name in sums:
        x, y, c = sums[name]
        rd = (x + y + c) & M64
        if name not in ("add", "subf", "neg"):
            ca = ((x & full) + (y & full) + c) >> width
        ov = ((~(x ^ y) & (x ^ rd)) >> (width - 1)) & 1
    elif name == "mullw":
        p = s32(a) * s32(b)
        rd, ov = p & M64, int(not -2**31 <= p < 2**31)
    elif name == "mulld":
        p = s64(a) * s64(b)
        rd, ov = p & M64, int(not -2**63 <= p < 2**63)
    elif name in ("divw", "divwu", "divd", "divdu"):
        bits = 32 if "w" in name else 64
        x, y = a & ((1 << bits) - 1), b & ((1 << bits) - 1)
        if not name.endswith("u"):
            x, y = (s32(x), s32(y)) if bits == 32 else (s64(x), s64(y))
        ov = int(y == 0 or (y == -1 and x == -(1 << (bits - 1))))
        if ov:
            rd, rd_mask, cr_defined = 0, 0, False
        else:
            q = abs(x) // abs(y)
            rd = (-q if (x < 0) != (y < 0) else q) & ((1 << bits) - 1)
            rd_mask = (1 << bits) - 1
            cr_defined = mode == 32 or bits == 64
    elif name in ("mulhw", "mulhwu", "mulhd", "mulhdu"):
        bits = 32 if "w" in name else 64
        x, y = a & ((1 << bits) - 1), b & ((1 << bits) - 1)
        if not name.endswith("u"):
            x, y = (s32(x), s32(y)) if bits == 32 else (s64(x), s64(y))
        rd = rd_mask = (1 << bits) - 1
        rd &= (x * y) >> bits
        cr_defined = mode == 32 or bits == 64
    elif name == "cntlzw":
        rd = 32 - lo.bit_length()
    elif name == "cntlzd":
        rd = 64 - a.bit_length()
    elif name == "extsb":
        rd = (a & 0xFF) - ((a & 0x80) << 1) & M64
    elif name == "extsh":
        rd = (a & 0xFFFF) - ((a & 0x8000) << 1) & M64
    elif name == "extsw":
        rd = s32(a) & M64
    elif name == "slw":
        rd = lo << (b & 63) & M32 if not b & 32 else 0
    elif name == "srw":
        rd = lo >> (b & 63) if not b & 32 else 0
    elif name in ("sraw", "srawi"):
        n = imm[0] if name == "srawi" else b & 63
        rd = s32(a) >> min(n, 31) & M64
        ca = int(s32(a) < 0 and (lo & ((1 << min(n, 32)) - 1)) != 0)
    elif name == "sld":
        rd = a << (b & 127) & M64 if not b & 64 else 0
    elif name == "srd":
        rd = a >> (b & 127) if not b & 64 else 0
    elif name == "srad":
        n = b & 127
        rd = s64(a) >> min(n, 63) & M64
        ca = int(s64(a) < 0 and (a & ((1 << min(n, 64)) - 1)) != 0)
    elif name in ("and", "or", "xor"):
        rd = {"and": a & b, "or": a | b, "xor": a ^ b}[name]
    elif name in ("rlwinm", "rlwnm"):
        sh, mb, me = imm if name == "rlwinm" else (b & 31, *imm)
        twice = lo << 32 | lo
        rd = ((twice << sh | twice >> (64 - sh)) & M64) & mask64(mb + 32, me + 32)
    else:
        raise KeyError(op)
    if ca is not None:
        xer = xer & ~CA | (CA if ca else 0)
    if oe:
        xer = xer & ~OV | (OV | SO if ov else 0)
    cr = 0
    if rec:
        v = s32(rd) if mode == 32 else s64(rd)
        cr = (0x80000000 if v < 0 else 0x40000000 if v > 0 else 0x20000000) | (0x10000000 if xer & SO else 0)
    return rd, rd_mask, xer, cr, M32 if cr_defined or not rec else 0x1FFFFFFF


# ------------------------------------------------------------------------------------------------ floating point

FMT = {64: (53, -1022, 1023), 32: (24, -126, 127)}
F = {"FX": 1 << 31, "VX": 1 << 29, "OX": 1 << 28, "UX": 1 << 27, "ZX": 1 << 26, "XX": 1 << 25, "VXSNAN": 1 << 24,
     "VXISI": 1 << 23, "VXIDI": 1 << 22, "VXZDZ": 1 << 21, "VXIMZ": 1 << 20, "VXVC": 1 << 19, "FR": 1 << 18, "FI": 1 << 17,
     "VXSQRT": 1 << 9, "VXCVI": 1 << 8}
FPRF = 0x1F000
QNAN64, QNAN32 = 0x7FF8000000000000, 0x7FC00000


def unpack(bits, w):
    """("nan"|"inf"|"num", sign, value) of a float32 or float64 bit pattern."""
    p, emin, _ = FMT[w]
    sign, man = bits >> (w - 1), bits & ((1 << (p - 1)) - 1)
    e = bits >> (p - 1) & ((1 << (w - p)) - 1)
    if e == (1 << (w - p)) - 1:
        return ("nan" if man else "inf"), sign, None
    v = Fraction(man | (1 << (p - 1)) if e else man) * Fraction(2) ** ((e or 1) - 1 + emin - (p - 1))
    return "num", sign, -v if sign else v


def floor_log2(v):
    e = v.numerator.bit_length() - v.denominator.bit_length()
    return e if Fraction(2) ** e <= v else e - 1


def rounded(v, w, rn):
    """An exact nonzero value rounded to float32 or float64: (magnitude as Fraction or "inf", inexact, rounded up,
    tiny before rounding, overflow)."""
    p, emin, emax = FMT[w]
    a, neg = abs(v), v < 0
    e = floor_log2(a)
    unit = Fraction(2) ** (max(e, emin) - (p - 1))
    n, rest = divmod(a / unit, 1)
    up = {0: rest > Fraction(1, 2) or (rest == Fraction(1, 2) and n & 1), 1: False, 2: rest > 0 and not neg,
          3: rest > 0 and neg}[rn]
    mag = (n + bool(up)) * unit
    if mag >= Fraction(2) ** (emax + 1):
        to_inf = rn == 0 or (rn == 2 and not neg) or (rn == 3 and neg)
        return ("inf" if to_inf else (2 - Fraction(2) ** (1 - p)) * Fraction(2) ** emax), True, False, False, True
    return mag, rest != 0, bool(up), e < emin, False


def pack(sign, mag, w):
    """The bit pattern of an exactly representable magnitude (or "inf")."""
    p, emin, emax = FMT[w]
    top = sign << (w - 1)
    if mag == "inf":
        return top | ((1 << (w - p)) - 1) << (p - 1)
    if mag == 0:
        return top
    e = floor_log2(mag)
    if e < emin:
        return top | int(mag / Fraction(2) ** (emin - (p - 1)))
    return top | (e - emin + 1) << (p - 1) | int(mag / Fraction(2) ** (e - (p - 1))) - (1 << (p - 1))


def fprf(bits, single):
    """FPRF for a result held as a double (single: denormal is judged in single precision)."""
    kind, sign, v = unpack(bits, 64)
    if kind == "nan":
        return 0x11000
    if kind == "inf":
        return 0x09000 if sign else 0x05000
    if v == 0:
        return 0x12000 if sign else 0x02000
    tiny = abs(v) < Fraction(2) ** (-126 if single else -1022)
    return (0x10000 if tiny else 0) | (0x08000 if sign else 0x04000)


def sqrt_exact(v):
    """sqrt(v) as a Fraction that rounds exactly as the true root does (a sticky bit far below any rounding)."""
    k = 300
    n = v.numerator * v.denominator << 2 * k
    r = math.isqrt(n)
    return Fraction(2 * r + (r * r != n), v.denominator << k + 1)


def widen(w):
    """A float32's bits as the float64 the register holds."""
    kind, sign, v = unpack(w, 32)
    if kind == "num":
        return pack(sign, abs(v), 64)
    return sign << 63 | 0x7FF << 52 | (w & 0x7FFFFF) << 29


def scalar(op, a, b, c, fpscr):
    """(fD, defined fD bits, FPSCR, defined FPSCR bits) for a scalar arithmetic op; inputs and fD are float64 bits."""
    single = op.endswith("s") and op != "fabs" or op == "frsp"
    name = op[:-1] if op.endswith("s") else op
    w, rn, flags, mask = 32 if single else 64, fpscr & 3, 0, M32
    moves = {"fmr": b, "fneg": b ^ 1 << 63, "fabs": b & ~(1 << 63), "fnabs": b | 1 << 63}
    if op in moves:
        return moves[op], M64, fpscr, M32
    if op == "fsel":
        ka, sa, va = unpack(a, 64)
        return (c if (ka == "num" and va >= 0) or (ka == "inf" and not sa) else b), M64, fpscr, M32
    used = {"fadd": (a, b), "fsub": (a, b), "fmul": (a, c), "fdiv": (a, b)}.get(name, (a, b, c))
    if name in ("fsqrt", "frsp", "fctiw", "fctiwz", "fctid", "fctidz"):
        used = (b,)
    if name == "fcfid":
        used = ()

    def finish(bits, extra, has_fprf=True):
        fl = flags | extra
        if fl & (F["VXSNAN"] | F["VXISI"] | F["VXIDI"] | F["VXZDZ"] | F["VXIMZ"] | F["VXSQRT"] | F["VXCVI"]):
            fl |= F["VX"]
        if fl & ~(F["FR"] | F["FI"] | F["VX"]) & ~fpscr:
            fl |= F["FX"]               # only when a flag goes from 0 to 1
        kept = fpscr & ~(F["FR"] | F["FI"] | (FPRF if has_fprf else 0))
        return bits, M64, kept | fl | (fprf(bits, single) if has_fprf else 0), mask

    nans = [x for x in used if unpack(x, 64)[0] == "nan"]
    if any(not x >> 51 & 1 for x in nans):
        flags |= F["VXSNAN"]
    if name.startswith("fcti"):
        if name.endswith("z"):
            rn = 1
        bits = 32 if name.startswith("fctiw") else 64
        low, top = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
        kind, sign, v = unpack(b, 64)
        inexact = up = False
        if kind == "nan":
            n = low
            flags |= F["VXCVI"]
        else:
            if kind == "num":
                n, rest = divmod(abs(v), 1)
                up = {0: rest > Fraction(1, 2) or (rest == Fraction(1, 2) and n & 1), 1: False,
                      2: rest > 0 and not sign, 3: rest > 0 and bool(sign)}[rn]
                inexact, n = rest != 0, (-1 if sign else 1) * (int(n) + bool(up))
            if kind == "inf" or not low <= n <= top:
                n = low if sign else top
                flags |= F["VXCVI"]
                inexact = up = False
        if inexact:
            flags |= F["XX"] | F["FI"] | (F["FR"] if up else 0)
        mask = M32 & ~FPRF
        bits64, _, out, _ = finish(n & ((1 << bits) - 1), 0, False)
        return bits64, (1 << bits) - 1, out, mask
    if nans:
        first = nans[0] | 1 << 51
        if single:
            first &= ~((1 << 29) - 1)
        if name in ("fmadd", "fmsub", "fnmadd", "fnmsub"):
            ka, kc = unpack(a, 64), unpack(c, 64)
            if {ka[0], kc[0]} == {"inf", "num"} and 0 in (ka[2], kc[2]):
                flags |= F["VXIMZ"]
        return finish(first, 0)
    neg_result = name.startswith("fn")
    A, B, C = (unpack(x, 64) for x in (a, b, c))
    bad = 0
    value = sign = None         # an exact value, or sign with inf in `value`
    if name == "fcfid":
        n = s64(b)
        sign, value = int(n < 0), Fraction(n)
    elif name == "frsp":
        sign, value = B[1], "inf" if B[0] == "inf" else B[2]
    elif name == "fsqrt":
        if B[1] and (B[0] == "inf" or B[2] != 0):
            bad = F["VXSQRT"]
        else:
            sign = B[1]
            value = "inf" if B[0] == "inf" else sqrt_exact(B[2]) if B[2] else Fraction(0)
    elif name == "fdiv":
        sign = A[1] ^ B[1]
        if A[0] == "inf" and B[0] == "inf":
            bad = F["VXIDI"]
        elif A[0] == "inf":
            value = "inf"
        elif B[0] == "inf":
            value = Fraction(0)
        elif B[2] == 0:
            if A[2] == 0:
                bad = F["VXZDZ"]
            else:
                value = "inf"
                flags |= F["ZX"]
        else:
            value = A[2] / B[2]
    else:
        product = name not in ("fadd", "fsub")
        if product:
            ps = A[1] ^ C[1]
            if "inf" in (A[0], C[0]):
                if 0 in (A[2], C[2]):
                    bad = F["VXIMZ"]
                first = ("inf", ps, None)
            else:
                first = ("num", ps, A[2] * C[2])
        else:
            first = A
        if bad:
            pass
        elif name == "fmul":
            sign, value = first[1], "inf" if first[0] == "inf" else first[2]
        else:
            bs = B[1] ^ (name in ("fsub", "fmsub", "fnmsub"))
            bv = None if B[0] == "inf" else -B[2] if bs != B[1] else B[2]
            if first[0] == "inf" and B[0] == "inf":
                if first[1] != bs:
                    bad = F["VXISI"]
                sign, value = first[1], "inf"
            elif first[0] == "inf" or B[0] == "inf":
                sign, value = (first[1] if first[0] == "inf" else bs), "inf"
            else:
                value = first[2] + bv
                if value:
                    sign = int(value < 0)
                elif first[2] == 0 and bv == 0 and first[1] == bs:
                    sign = bs
                else:
                    sign = int(rn == 3)
    if bad:
        return finish(QNAN64, bad)
    if value == "inf" or value == 0:
        return finish(pack(sign ^ neg_result, value, 64), 0)
    mag, inexact, up, tiny, over = rounded(-abs(value) if sign else abs(value), w, rn)
    if over:
        flags |= F["OX"] | F["XX"] | F["FI"]
        mask &= ~F["FR"]                # the architecture leaves FR undefined on an overflow
    elif inexact:
        flags |= F["XX"] | F["FI"] | (F["FR"] if up else 0) | (F["UX"] if tiny else 0)
    return finish(pack(sign ^ neg_result, mag, 64), 0)


def fcmp(ordered, a, b, fpscr):
    """(CR1 as LT GT EQ UN, FPSCR) of fcmpu or fcmpo."""
    (ka, sa, va), (kb, sb, vb) = unpack(a, 64), unpack(b, 64)
    flags = 0
    if "nan" in (ka, kb):
        c = 1
        if any(k == "nan" and not x >> 51 & 1 for k, x in ((ka, a), (kb, b))):
            flags |= F["VXSNAN"] | F["VX"]
        if ordered:
            flags |= F["VXVC"] | F["VX"]
    else:
        big = lambda k, sign, v: Fraction(2) ** 2000 * (-1 if sign else 1) if k == "inf" else v
        x, y = big(ka, sa, va), big(kb, sb, vb)
        c = 8 if x < y else 4 if x > y else 2
    if flags & ~F["VX"] & ~fpscr:
        flags |= F["FX"]
    return c, fpscr & ~0xF000 | flags | c << 12


# ------------------------------------------------------------------------------------------------ vector unit

def lanes(v): return [v >> (96 - 32 * i) & M32 for i in range(4)]


def join(ws):
    v = 0
    for x in ws:
        v = v << 32 | (x & M32)
    return v


def flush(x):
    """A denormal read (or written) as a zero of its sign, as the vector unit does with VSCR NJ set."""
    return x & 0x80000000 if not x & 0x7F800000 else x


def v_round(v, zero_sign=0):
    if v == 0:
        return zero_sign << 31
    mag, _, _, tiny, _ = rounded(v, 32, 0)
    return int(v < 0) << 31 if tiny else pack(int(v < 0), mag, 32)


def v_nan(*ws):
    for x in ws:
        if x & 0x7FFFFFFF > 0x7F800000:
            return x | 0x400000
    return None


def v_fma(a, c, b, negate_b=False, negate=False):
    """a*c + b rounded once, on lane bits, with the vector unit's rules (NJ set). NaN: vA's, else vB's, else vC's."""
    n = v_nan(a, b, c)
    if n is not None:
        return n
    a, b, c = flush(a), flush(b), flush(c)
    if negate_b:
        b ^= 0x80000000
    (ka, sa, va), (kb, sb, vb), (kc, sc, vc) = unpack(a, 32), unpack(b, 32), unpack(c, 32)
    ps = sa ^ sc
    if "inf" in (ka, kc):
        if 0 in (va, vc) or (kb == "inf" and sb != ps):
            return QNAN32
        r = ps << 31 | 0x7F800000
    elif kb == "inf":
        r = b
    else:
        r = v_round(va * vc + vb, ps & sb if va * vc == 0 and vb == 0 else 0)
    return r ^ 0x80000000 if negate else r


def v_add(a, b): return v_fma(a, 0x3F800000, b) if v_nan(a, b) is None else v_nan(a, b)


def v_mul(a, b):
    n = v_nan(a, b)
    if n is not None:
        return n
    s = (a ^ b) & 0x80000000
    return v_fma(a, b, s)           # adding a zero of the product's sign changes nothing


def v_minmax(a, b, want_max):
    n = v_nan(a, b)
    if n is not None:
        return n
    key = lambda x: ((unpack(flush(x), 32)[2] if x & 0x7FFFFFFF != 0x7F800000 else Fraction(10) ** 60
                      * (-1 if x >> 31 else 1)), -(x >> 31))
    return (flush(a) if key(a) >= key(b) else flush(b)) if want_max else (flush(a) if key(a) <= key(b) else flush(b))


def v_compare(kind, a, b):
    if kind == "bfp":
        return (0 if v_compare("ge", b, a) else 0x80000000) | (0 if v_compare("ge", a, b ^ 0x80000000) else 0x40000000)
    if v_nan(a, b) is not None:
        return 0
    val = lambda x: Fraction(10) ** 60 * (-1 if x >> 31 else 1) if x & 0x7FFFFFFF == 0x7F800000 \
        else unpack(flush(x), 32)[2]
    x, y = val(a), val(b)
    return M32 if {"eq": x == y, "ge": x >= y, "gt": x > y}[kind] else 0


def v_to_int(x, shift, signed):
    """(word, saturated) of vctsxs / vctuxs: x * 2^shift, toward zero."""
    low, top = (-2**31, 2**31 - 1) if signed else (0, M32)
    if v_nan(x) is not None:
        return 0, False             # a NaN gives 0 and doesn't set SAT: a PS3 answered so (2026-12-15)
    if x & 0x7FFFFFFF == 0x7F800000:
        return (low if x >> 31 else top) & M32, True
    v = unpack(flush(x), 32)[2] * 2 ** shift
    n = int(abs(v)) * (-1 if v < 0 else 1)
    return min(max(n, low), top) & M32, not low <= n <= top


def v_from_int(x, shift, signed): return v_round(Fraction(s32(x) if signed else x, 2 ** shift))


def v_round_int(x, how):
    if v_nan(x) is not None:
        return x | 0x400000
    x = flush(x)
    if x & 0x7FFFFFFF == 0x7F800000:
        return x
    v = unpack(x, 32)[2]
    n = {"n": round(v), "z": math.trunc(v), "p": math.ceil(v), "m": math.floor(v)}[how]
    return pack(x >> 31, Fraction(abs(n)), 32)


def two_step(a, c, b, negate_b=False, negate=False):
    """a*c rounded, then + b rounded: what the recompiler does with separate multiply and add instructions."""
    r = v_add(v_mul(a, c), b ^ (0x80000000 if negate_b else 0))
    return r ^ 0x80000000 if negate else r


def vpack(a, b, bits, signed_in, signed_out, saturate):
    """Pack vA:vB's elements of `bits` to half that; returns (vD, saturated)."""
    half, sat, out = bits // 2, False, 0
    low, top = (-(1 << half - 1), (1 << half - 1) - 1) if signed_out else (0, (1 << half) - 1)
    for v in (a, b):
        for i in range(128 // bits):
            x = v >> (128 - bits * (i + 1)) & ((1 << bits) - 1)
            if saturate:
                if signed_in and x >> (bits - 1):
                    x -= 1 << bits
                y = min(max(x, low), top)
                sat |= y != x
                x = y
            out = out << half | x & ((1 << half) - 1)
    return out, sat


def halves(v): return [v >> 112 - 16 * i & 0xFFFF for i in range(8)]


# ---- what the recompiler (our SDK's builders/vector.cpp, 2026-12-15) computes for the D3D pack and unpack. Its host
# vectors are the guest's 128 bits as a little-endian number, so host word k is bits 32k and up.
def word(v, k): return v >> 32 * k & M32
def f_of(x): return struct.unpack(">f", struct.pack(">I", x))[0]


def put(v, k, x, bits=32): return v & ~(((1 << bits) - 1) << bits * k) | (x & ((1 << bits) - 1)) << bits * k


def half_pack(x):
    """The SDK's float32 -> 360 half: truncated, NaN and anything over 65504 to 0x7FFF."""
    e, mag = x >> 23 & 0xFF, x & 0x7FFFFFFF
    man = x >> 13 & 0x3FF
    if mag > 0x477FE000:
        h = 0x7FFF
    elif e > 0x70:
        h = (e - 0x70 << 10) + man
    else:
        h = 0 if 0x71 - e > 31 else 0x400 + man >> 0x71 - e
    return h & 0xFFFF | x >> 16 & 0x8000


def biased(x, top, wrap=False):
    """The integer X of a "3.0 + X" float, clamped. wrap: the subtraction overflows 32 bits first (negative floats)."""
    return min(max(s32(x - 0x40400000) if wrap else s32(x) - 0x40400000, -top), top)


def sdk_pack(vd, vb, kind, mode, shift, wrap=False):
    w = [word(vb, k) for k in range(4)]
    if kind == 0:
        t = 0
        for k, at in enumerate((3, 0, 1, 2)):
            x = f_of(w[k])
            bits = 0x40400000 if not x >= 3.0 else 0x404000FF if x > f_of(0x404000FF) else w[k]
            t |= (bits & 0xFF) << 8 * at
        if mode == 3 and shift == 3:
            return put(vd, 0, 0)
        vd = put(vd, shift, t)
        return put(vd, shift + 1, 0) if mode >= 2 and shift < 3 else vd
    if kind == 1:
        return put(vd, shift, (biased(w[3], 32767, wrap) & 0xFFFF) << 16
                   | biased(w[2], 32767, wrap) & 0xFFFF)
    if kind == 2:
        def clamp(x, lo, hi):
            f = f_of(x)
            return lo if f < f_of(lo) else hi if f > f_of(hi) else x
        t = sum((clamp(w[3 - i], 0x403FFE01, 0x404001FF) & 0x3FF) << 10 * i for i in range(3))
        return put(vd, shift, t | (clamp(w[0], 0x40400000, 0x40400003) & 3) << 30)
    if kind == 3:
        return put(vd, shift, half_pack(w[3]) << 16 | half_pack(w[2]))
    if shift > 2:
        return None                     # the SDK's line writes outside the register: no answer
    if kind in (4, 5):
        for i in range(4):
            x = half_pack(w[3 - i]) if kind == 5 else biased(w[3 - i], 32767, wrap)
            vd = put(vd, 3 - i + 2 * shift, x, 16)
        return vd
    if any(not abs(f_of(x)) < 2**31 for x in w):
        return None                     # a C++ cast out of range: no defined answer
    n = [int(f_of(x)) for x in w]
    t = n[0] & 0xFFFFF | (n[1] & 0xFFFFF) << 20 | (n[2] & 0xFFFFF) << 40 | (n[3] & 0xF) << 60
    return put(vd, shift >> 1, t, 64)


def half_unpack(h, keep_denormals=False):
    if not h & 0x7C00:
        if keep_denormals and h & 0x3FF:
            return pack(h >> 15, Fraction(h & 0x3FF, 1 << 24), 32)
        return (h & 0x8000) << 16
    return (h & 0x8000) << 16 | (h & 0x7C00) + 0x1C000 << 13 | (h & 0x3FF) << 13


def unpack_d3d(vb, kind, reading):
    """vupkd3d128 read three ways: "sdk" (what the recompiler does), "min-is-nan" (the most negative integer gives a
    NaN in every lane, as for x of type 2 in the SDK) and "half-denormals" (small halves are kept)."""
    low, hs = vb & M32, [vb >> 16 * k & 0xFFFF for k in range(4)]     # halfword k from the right
    signed = lambda x, bits: (x & (1 << bits) - 1) - ((x >> bits - 1 & 1) << bits)

    def lane(x, bits, nan):
        n = signed(x, bits)
        return QNAN32 if nan and n == -(1 << bits - 1) else 0x40400000 + n & M32
    nan = reading == "min-is-nan"
    if kind == 0:
        b = [low >> 8 * k & 0xFF for k in range(4)]
        return join(0x3F800000 | x for x in (b[2], b[1], b[0], b[3]))
    if kind == 1:
        return join((lane(hs[1], 16, nan), lane(hs[0], 16, nan), 0, 0x3F800000))
    if kind == 2:
        return join((lane(low, 10, True), lane(low >> 10, 10, nan), lane(low >> 20, 10, nan), 0x3F800000 | low >> 30))
    if kind == 3:
        keep = reading == "half-denormals"
        return join((half_unpack(hs[1], keep), half_unpack(hs[0], keep), 0, 0x3F800000))
    if kind == 4:
        return join(lane(hs[3 - i], 16, nan) for i in range(4))
    if kind == 5:
        return join(half_unpack(hs[3 - i], reading == "half-denormals") for i in range(4))
    q = vb & M64                        # type 6: the SDK's lines for it can't be right (32-bit shifts by 44)
    if reading == "sdk":
        return None
    return join((lane(q, 20, nan), lane(q >> 20, 20, nan), lane(q >> 40, 20, nan), 0x3F800000 | q >> 60))


# ------------------------------------------------------------------------------------------------ the cases

WIDTH = {"vd": 32, "va": 32, "vb": 32, "vc": 32, "mem": 512, "cr": 8, "fpscr": 8, "vscr": 8, "memflags": 1}


def hx(fields): return {k: f"0x{v:0{WIDTH.get(k, 16)}x}" for k, v in fields.items()}


class Job:
    """One batch file. Cases for ops the target console doesn't have are left out."""

    def __init__(self, name, about, target):
        self.name, self.about, self.rows = name, about, []
        self.keys = {o.key for o in T.table(target)}

    def add(self, op, operands, expect=None, mask=None, models=None, tag="", imm=(), risky=False):
        if op + "".join(f":{i}" for i in imm) not in self.keys:
            return
        row = {"op": op, "operands": hx(operands)}
        if imm:
            row["imm"] = list(imm)
        if tag:
            row["tag"] = tag
        if expect:
            row["expect"] = hx(expect)
        if mask:
            row["mask"] = hx(mask)
        models = {k: hx(v) for k, v in (models or {}).items() if v is not None}
        if models:
            row["models"] = models
        if risky:
            row["risky"] = True
        self.rows.append(row)

    def write(self, folder):
        text = "".join(f"# {line}\n" for line in self.about.splitlines())
        (folder / f"{self.name}.jsonl").write_text(text + "".join(json.dumps(r) + "\n" for r in self.rows),
                                                   encoding="utf-8")


INTS = (0, 1, 2, 31, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0x100000000, 0x100000001, 0x17FFFFFFF, 0x180000000,
        0xFFFFFFFF00000000, 0xFFFFFFFF80000000, 0x7FFFFFFFFFFFFFFF, 0x8000000000000000, M64)
CARRY = {"addc", "adde", "subfc", "subfe", "addic", "subfic", "addze", "addme", "subfze", "subfme"}
SUMS = CARRY | {"add", "subf", "neg"}


def base(op):
    name = op.rstrip(".")
    return name[:-1] if name.endswith("o") else name


def int_case(job, o, a, b, xer, mode, tag=""):
    rd, rd_mask, xo, cr, cr_mask = integer(o.name, o.imm, a, b, xer, mode)
    expect, mask = {"rd": rd, "xer": xo}, {}
    if o.name.endswith("."):
        expect["cr"] = cr
        if cr_mask != M32:
            mask["cr"] = cr_mask
    if rd_mask != M64:
        mask["rd"] = rd_mask
        expect["rd"] &= rd_mask
        if not rd_mask:
            del expect["rd"], mask["rd"]
    job.add(o.name, {"ra": a, "rb": b, "xer": xer}, expect, mask, imm=o.imm, tag=tag)


def job_mode(target, mode):
    j = Job("01-mode", "Is the program in 32-bit mode, as Xbox 360 games are? In 64-bit mode every one of these differs.",
            target)
    table = {o.key: o for o in T.table(target)}
    for key, a, b in (("addc.", M32, 1), ("add.", 0x80000000, 0x80000000), ("and.", 0xFFFFFFFF00000000, M64),
                      ("or.", 0x80000000, 0), ("subfc.", 0x100000000, 0), ("neg.", 0x80000000, 0),
                      ("extsw.", 0x80000000, 0), ("addic.:1", M32, 0), ("addic.:-1", 0x100000000, 0),
                      ("addo.", 0x7FFFFFFF, 1)):
        if key in table:
            int_case(j, table[key], a, b, 0, mode, "32-bit mode check" if mode == 32 else "64-bit mode check")
    return j


def job_cr0(target, mode):
    j = Job("02-cr0", "CR0 of the integer record forms (from the low word in 32-bit mode), with the whole result.", target)
    rng = random.Random(360)
    for o in T.table(target):
        if not o.cls & T.GPR or o.cls & T.MEM or not o.name.endswith(".") or base(o.name) in CARRY:
            continue
        one = base(o.name) in ("neg", "cntlzw", "cntlzd", "extsb", "extsh", "extsw", "srawi", "rlwinm")
        firsts = INTS if not o.imm else INTS[4:13]
        pairs = [(a, 0) for a in firsts] if one else \
            [(a, b) for a in firsts for b in (INTS if not o.imm else (0, 1, 31, 32))]
        pairs += [(rng.getrandbits(64), rng.getrandbits(64)) for _ in range(8)]
        for k, (a, b) in enumerate(pairs):
            int_case(j, o, a, b, (0, SO, CA, SO | OV | CA)[k % 4] if k % 3 == 0 else 0, mode)
    return j


def job_carry(target, mode):
    j = Job("03-carry", "XER CA, OV and SO of the add and subtract family (the carry out of bit 32 in 32-bit mode).",
            target)
    rng = random.Random(361)
    for o in T.table(target):
        if not o.cls & T.GPR or o.cls & T.MEM or base(o.name) not in CARRY:
            continue
        one = base(o.name) in ("addic", "subfic", "addze", "addme", "subfze", "subfme")
        pairs = [(a, 0) for a in INTS] if one else [(a, b) for a in INTS for b in INTS]
        pairs += [(rng.getrandbits(64), rng.getrandbits(64)) for _ in range(16)]
        uses_ca = base(o.name) in ("adde", "subfe", "addze", "addme", "subfze", "subfme")
        for a, b in pairs:
            for xer in ((0, CA) if uses_ca else (0,)):
                int_case(j, o, a, b, xer, mode)
        for xer in (SO, SO | OV, SO | OV | CA):
            int_case(j, o, INTS[6], INTS[1], xer, mode, "SO stays, OV only changes in the o. forms")
    return j


def dbl(x): return struct.unpack(">Q", struct.pack(">d", x))[0]
def sgl(x): return struct.unpack(">I", struct.pack(">f", x))[0]


# Values whose sums, products and quotients land on, just over and just under a rounding boundary, per format.
def fp_pool(single):
    p = 24 if single else 53
    tiny, big = (2.0 ** -126, 2.0 ** 127) if single else (2.0 ** -1022, 2.0 ** 1023)
    vals = [0.0, -0.0, 1.0, -1.0, 1.5, 3.0, 1 + 2.0 ** (1 - p), 1 - 2.0 ** -p, 2.0 ** -p, 2.0 ** (-p - 1),
            3 * 2.0 ** (-p - 1), -(2.0 ** -p), big, -big, big * (2 - 2.0 ** (1 - p)), tiny, -tiny,
            tiny * 2.0 ** (1 - p), -3 * tiny * 2.0 ** (1 - p), tiny * (1 - 2.0 ** (1 - p)), 7.0, 1e10, math.inf, -math.inf]
    vals.append(struct.unpack(">f", struct.pack(">f", 0.1))[0] if single else 0.1)
    return [dbl(v) for v in vals]


def fp_case(job, op, a, b, c, fpscr, tag=""):
    fd, fd_mask, out, mask = scalar(op, a, b, c, fpscr)
    job.add(op, {"fa": a, "fb": b, "fc": c, "fpscr": fpscr}, {"fd": fd, "fpscr": out & mask},
            {k: v for k, v, full in (("fd", fd_mask, M64), ("fpscr", mask, M32)) if v != full}, tag=tag)


def job_rounding(target, mode):
    j = Job("04-rounding", "The scalar FPU in the four rounding modes (FPSCR RN 0 nearest, 1 zero, 2 up, 3 down), with "
            "FPSCR's flags, FR, FI and FPRF.", target)
    rng = random.Random(362)
    for sfx in ("", "s"):
        pool = fp_pool(bool(sfx))
        for name in ("fadd", "fsub", "fmul", "fdiv"):
            pairs = [(x, y) for x in pool for y in pool]
            for x, y in rng.sample(pairs, 70):
                for rn in range(4):
                    fp_case(j, name + sfx, x, y if name != "fmul" else 0, y if name == "fmul" else 0, rn)
        for name in ("fmadd", "fmsub", "fnmadd", "fnmsub"):
            for _ in range(50):
                x, y, z = (rng.choice(pool) for _ in range(3))
                for rn in range(4):
                    fp_case(j, name + sfx, x, y, z, rn)
        for x in pool + [dbl(2.0), dbl(5.0)]:
            for rn in range(4):
                fp_case(j, "fsqrt" + sfx, 0, x, 0, rn)
    # Flags already set stay set, FX only comes with a new one, and FR, FI and FPRF are replaced.
    before = [0xFFF80F00 & ~0xF8 & ~0x400 | 0x1F000, 0x82000000 | 0x60000, 0x02000000, 0xA1000000, 0x04000000 | 0x11000]
    three = [(1.0, 3.0), (1e308, 1e-10), (0.0, 0.0), (1.0, 0.0), (2.0, 4.0), (1e-300, 1e200), (math.inf, math.inf)]
    for old in before:
        for rn in range(4):
            for x, y in three:
                for name in ("fadd", "fdiv", "fdivs", "fmul"):
                    fp_case(j, name, dbl(x), dbl(y), dbl(y), old | rn, "flags already set")
            for x in (0.1, 2.5, 1e300, -1.0):
                for name in ("frsp", "fctiw", "fsqrt"):
                    fp_case(j, name, 0, dbl(x), 0, old | rn, "flags already set")
    odd = [dbl(x) for x in (0.0, -0.0, 1.0, -1.0, 1.5, math.inf, -math.inf)] + \
        [1, 0x8000000000000001, 0x7FF8000000001234, 0xFFF8000000000001, 0x7FF0000000000001, 0xFFF4000000000000]
    for x in odd:
        for op in ("fmr", "fneg", "fabs", "fnabs"):
            fp_case(j, op, 0, x, 0, 0)
        fp_case(j, "fsel", x, dbl(3.0), dbl(4.0), 0)
        fp_case(j, "fsel", dbl(1.0), dbl(3.0), x, 0)
        fp_case(j, "frsp", 0, x, 0, 0)
        for y in odd:
            for op in ("fcmpu", "fcmpo"):
                for old in (0, 0x1F000, 0x80080000 | F["VX"] | F["VXSNAN"]):
                    c, out = fcmp(op == "fcmpo", x, y, old)
                    j.add(op, {"fa": x, "fb": y, "fpscr": old}, {"cr": c << 24, "fpscr": out})
            for op in ("fadd", "fsub", "fdiv", "fadds"):
                fp_case(j, op, x, y, 0, 0, "special values")
            for op in ("fmul", "fmuls"):
                fp_case(j, op, x, 0, y, 0, "special values")
            for op in ("fmadd", "fnmsub", "fmadds"):
                fp_case(j, op, x, dbl(-1.0), y, 0, "special values")
                fp_case(j, op, x, y, dbl(0.0), 0, "special values")
    near = [1 + 2.0 ** -24, 1 + 3 * 2.0 ** -24, 1 + 2.0 ** -23, 1 + 2.0 ** -24 + 2.0 ** -50, -1 - 2.0 ** -24,
            3.4028235677973366e38, 3.4028235e38, -3.5e38, 1e300, 2.0 ** -126, 2.0 ** -126 * (1 - 2.0 ** -25), 2.0 ** -149,
            2.0 ** -150, 3 * 2.0 ** -151, 2.0 ** -151, -1e-60, 0.1, math.inf, -0.0]
    ints = [0.5, 1.5, 2.5, -0.5, -1.5, 0.49999999999999994, 2147483647.0, 2147483647.5, 2147483648.0, -2147483648.0,
            -2147483648.5, -2147483649.0, 1e300, 2.0 ** 62, 2.0 ** 63, -(2.0 ** 63), math.inf, -math.inf, 1e-300, -0.0]
    for rn in range(4):
        for x in near:
            fp_case(j, "frsp", 0, dbl(x), 0, rn)
        for x in ints:
            for name in ("fctiw", "fctiwz", "fctid", "fctidz"):
                fp_case(j, name, 0, dbl(x), 0, rn)
        for n in (0, 1, M64, 2**53 + 1, 2**53 + 3, 2**54 + 2, M64 - 2**53, 2**63 - 1, 2**63, 0x7FFFFFFFFFFFFC00):
            fp_case(j, "fcfid", 0, n, 0, rn)
    return j


VEDGE = (0x00000000, 0x80000000, 0x00000001, 0x80000001, 0x007FFFFF, 0x807FFFFF, 0x00800000, 0x80800000, 0x00800001,
         0x3F800000, 0xBF800000, 0x3F000000, 0x7F7FFFFF, 0x7F800000, 0xFF800000, 0x7FC12345, 0x7F812345, 0xFFC00001)


def quads(rng, n, pool=VEDGE):
    return [join(rng.choice(pool) for _ in range(4)) for _ in range(n)]


def lanewise(f, *vs): return join(f(*xs) for xs in zip(*(lanes(v) for v in vs)))


def job_denormals(target, mode):
    j = Job("05-denormals", "Denormals: the scalar FPU keeps them (FPSCR NI 0), the vector unit with NJ set reads and "
            "writes them as signed zeros. With FPSCR NI 1 the two models are: the bit does nothing, or it flushes.", target)
    rng = random.Random(363)
    small64 = [1, 0x000FFFFFFFFFFFFF, 0x0010000000000000, 0x800FFFFFFFFFFFFF, 0x8000000000000001, dbl(2.0 ** -1021), dbl(1.5)]
    small32 = [widen(x) for x in (1, 0x7FFFFF, 0x800000, 0x807FFFFF, 0x80000001, 0x00FFFFFF, 0x3FC00000)]
    for sfx, small in (("", small64), ("s", small32)):
        for name in ("fadd", "fsub", "fmul", "fdiv", "fmadd"):
            for x in small:
                for y in small + [dbl(0.5), dbl(3.0)]:
                    b, c = (y, 0) if name in ("fadd", "fsub", "fdiv") else (0, y) if name == "fmul" else (small[2], y)
                    fp_case(j, name + sfx, x, b, c, 0)
                    kept = scalar(name + sfx, x, b, c, 4)[0]

                    def zero(v):
                        kind, sign, val = unpack(v, 64)
                        return sign << 63 if kind == "num" and abs(val) < Fraction(2) ** (-126 if sfx else -1022) else v
                    flushed = zero(scalar(name + sfx, zero(x), zero(b), zero(c), 4)[0])
                    out_only = zero(kept)
                    if kept != flushed or kept != out_only:
                        j.add(name + sfx, {"fa": x, "fb": b, "fc": c, "fpscr": 4}, tag="FPSCR NI 1",
                              models={"NI does nothing": {"fd": kept}, "NI flushes results": {"fd": out_only},
                                      "NI flushes inputs and results": {"fd": flushed}})
    for _ in range(60):
        a, b, c = quads(rng, 3)
        for op, vd in (("vaddfp", lanewise(v_add, a, b)), ("vsubfp", lanewise(lambda x, y: v_add(x, y ^ 0x80000000)
                        if v_nan(x, y) is None else v_nan(x, y), a, b)),
                       ("vmaxfp", lanewise(lambda x, y: v_minmax(x, y, True), a, b)),
                       ("vminfp", lanewise(lambda x, y: v_minmax(x, y, False), a, b)),
                       ("vmaddfp", lanewise(v_fma, a, c, b)),
                       ("vnmsubfp", lanewise(lambda x, y, z: v_fma(x, y, z, True, True) if v_nan(x, y, z) is None
                        else v_nan(x, z, y), a, c, b))):
            j.add(op, {"va": a, "vb": b, "vc": c}, {"vd": vd})
        for op, kind in (("vcmpeqfp.", "eq"), ("vcmpgefp.", "ge"), ("vcmpgtfp.", "gt"), ("vcmpbfp.", "bfp")):
            vd = lanewise(lambda x, y: v_compare(kind, x, y), a, b)
            cr = 0x20 if not vd else 0x80 if vd == M128 and kind != "bfp" else 0
            j.add(op, {"va": a, "vb": b}, {"vd": vd, "cr": cr})
        for op, how in (("vrfin", "n"), ("vrfiz", "z"), ("vrfip", "p"), ("vrfim", "m")):
            j.add(op, {"vb": b}, {"vd": lanewise(lambda x: v_round_int(x, how), b)})
    return j


def job_vmx128(target, mode):
    j = Job("06-vmx128", "VMX128. It has no public specification: \"expect\" is AltiVec's rule for the same operation. "
            "The multiply-adds and dot products carry one model per possible rounding.", target)
    rng = random.Random(364)
    nums = lambda: join(sgl(math.copysign(rng.uniform(1, 2) * 2.0 ** rng.randint(-12, 12), rng.random() - 0.5))
                        for _ in range(4))
    for k in range(160):
        edge = k >= 100
        d, a, b = quads(rng, 3) if edge else (nums(), nums(), nums())
        regs = {"vd": d, "va": a, "vb": b}
        tag = "edge values" if edge else ""
        for op, args in (("vmaddfp128", (a, b, d)), ("vmaddcfp128", (a, d, b)), ("vnmsubfp128", (a, b, d))):
            neg = op == "vnmsubfp128"

            def once(x, y, z): return v_fma(x, y, z, neg, neg) if v_nan(x, y, z) is None else v_nan(x, z, y)
            def twice(x, y, z): return two_step(x, y, z, neg, neg) if v_nan(x, y, z) is None else v_nan(x, z, y)
            j.add(op, regs, models={"one rounding": {"vd": lanewise(once, *args)},
                                    "two roundings": {"vd": lanewise(twice, *args)}}, tag=tag)
        mul = lanewise(v_mul, a, b)
        j.add("vmulfp128", regs, tag=tag, models={
            "signed zeros kept": {"vd": mul}, "product + 0.0": {"vd": lanewise(lambda x, y: v_fma(x, y, 0), a, b)}})
        for op, n in (("vmsum3fp128", 3), ("vmsum4fp128", 4)):
            x, y = lanes(a)[:n], lanes(b)[:n]
            if any(v_nan(q) is not None or q & 0x7F800000 == 0x7F800000 for q in x + y):
                j.add(op, regs, tag="infinity or NaN")
                continue
            exact = sum(unpack(flush(p), 32)[2] * unpack(flush(q), 32)[2] for p, q in zip(x, y))
            p = [v_mul(s, t) for s, t in zip(x, y)] + [0] * (4 - n)
            left = p[0]
            for q in p[1:n]:
                left = v_add(left, q)
            zero = int(all((s ^ t) >> 31 for s, t in zip(x, y)))
            j.add(op, regs, tag=tag, models={
                "one rounding": {"vd": join([v_round(exact, zero)] * 4)}, "left to right": {"vd": join([left] * 4)},
                "sdk": {"vd": join([v_add(v_add(p[3], p[2]), v_add(p[1], p[0]))] * 4)}})
        for op, vd in (("vaddfp128", lanewise(v_add, a, b)),
                       ("vsubfp128", lanewise(lambda x, y: v_add(x, y ^ 0x80000000) if v_nan(x, y) is None
                                              else v_nan(x, y), a, b)),
                       ("vmaxfp128", lanewise(lambda x, y: v_minmax(x, y, True), a, b)),
                       ("vminfp128", lanewise(lambda x, y: v_minmax(x, y, False), a, b))):
            j.add(op, regs, {"vd": vd}, tag=tag)
        if k % 2 == 0:
            for op, kind in (("vcmpeqfp128.", "eq"), ("vcmpgefp128.", "ge"), ("vcmpgtfp128.", "gt"), ("vcmpbfp128.", "bfp")):
                vd = lanewise(lambda x, y: v_compare(kind, x, y), a, b)
                j.add(op, regs, {"vd": vd, "cr": 0x20 if not vd else 0x80 if vd == M128 and kind != "bfp" else 0}, tag=tag)
                for name in (op[:-1], op[:-4]):
                    j.add(name, regs, {"vd": vd}, tag=tag)
            for op, how in (("vrfin128", "n"), ("vrfiz128", "z"), ("vrfip128", "p"), ("vrfim128", "m")):
                j.add(op, regs, {"vd": lanewise(lambda x: v_round_int(x, how), b)}, tag=tag)
    for k in range(24):
        a, b, c, d = (rng.getrandbits(128) for _ in range(4))
        if k % 3 == 0:          # halves and words near the saturation limits
            a, b = (join(rng.choice((0, 127, 128, 255, 256, 0x7FFF, 0x8000, 0xFFFF, 0x10000, 0x7FFF7FFF, 0xFF80FF7F,
                                     0x80008000, M32)) for _ in range(4)) for _ in range(2))
        regs = {"vd": d, "va": a, "vb": b, "vc": c}
        sh = b & 31
        for op, args in (("vpkshss", (16, True, True, True)), ("vpkshus", (16, True, False, True)),
                         ("vpkswss", (32, True, True, True)), ("vpkswus", (32, True, False, True)),
                         ("vpkuhum", (16, False, False, False)), ("vpkuhus", (16, False, False, True)),
                         ("vpkuwum", (32, False, False, False)), ("vpkuwus", (32, False, False, True))):
            vd, sat = vpack(a, b, *args)
            for name in (op, op + "128"):
                j.add(name, regs, {"vd": vd, "vscr": NJ | sat})
        by = b >> 3 & 15
        rows = {"vand": a & b, "vandc": a & ~b & M128, "vor": a | b, "vxor": a ^ b, "vnor": ~(a | b) & M128,
                "vslo": a << 8 * by & M128, "vsro": a >> 8 * by,
                "vrlw": lanewise(lambda x, y: x << (y & 31) | x >> 32 - (y & 31), a, b),
                "vslw": lanewise(lambda x, y: x << (y & 31), a, b), "vsrw": lanewise(lambda x, y: x >> (y & 31), a, b),
                "vsraw": lanewise(lambda x, y: s32(x) >> (y & 31), a, b),
                "vmrghw": join((lanes(a)[0], lanes(b)[0], lanes(a)[1], lanes(b)[1])),
                "vmrglw": join((lanes(a)[2], lanes(b)[2], lanes(a)[3], lanes(b)[3]))}
        for op, vd in rows.items():
            for name in (op, op + "128"):
                j.add(name, regs, {"vd": vd})
        j.add("vsel128", regs, {"vd": a & ~d | b & d})
        ab = (a << 128 | b).to_bytes(32, "big")
        perm = int.from_bytes(bytes(ab[x & 31] for x in c.to_bytes(16, "big")), "big")
        j.add("vperm128", regs, {"vd": perm})
        for up, at in (("vupkhsb", 0), ("vupklsb", 8)):
            bs = b.to_bytes(16, "big")[at:at + 8]
            vd = int.from_bytes(b"".join((x - ((x & 128) << 1) & 0xFFFF).to_bytes(2, "big") for x in bs), "big")
            for name in (up, up + "128"):
                j.add(name, regs, {"vd": vd})
        e = join(x if rng.random() < 0.5 else y for x, y in zip(lanes(a), lanes(b)))
        eq = lanewise(lambda x, y: M32 if x == y else 0, a, e)
        bit = b & 7                 # vsl and vsr are only defined when every byte of vB has the same count
        same = int.from_bytes(bytes((x & 0xF8) | bit for x in b.to_bytes(16, "big")), "big")
        j.add("vsl", {"va": a, "vb": same}, {"vd": a << bit & M128})
        j.add("vsr", {"va": a, "vb": same}, {"vd": a >> bit})
        j.add("vsel", regs, {"vd": a & ~c & M128 | b & c})
        j.add("vperm", regs, {"vd": perm})
        for up, at in (("vupkhsh", 0), ("vupklsh", 4)):
            j.add(up, regs, {"vd": join((h ^ 0x8000) - 0x8000 for h in halves(b)[at:at + 4])})
        for op, f, low, top in (("vadduwm", lambda x, y: x + y, None, 0), ("vsubuwm", lambda x, y: x - y, None, 0),
                                ("vadduws", lambda x, y: x + y, 0, M32), ("vsubuws", lambda x, y: x - y, 0, M32),
                                ("vaddsws", lambda x, y: s32(x) + s32(y), -2**31, 2**31 - 1),
                                ("vsubsws", lambda x, y: s32(x) - s32(y), -2**31, 2**31 - 1)):
            raw = [f(x, y) for x, y in zip(lanes(a), lanes(b))]
            got = raw if low is None else [min(max(x, low), top) for x in raw]
            j.add(op, regs, {"vd": join(got), "vscr": NJ | (low is not None and got != raw)})
        for op, f in (("vmaxsw", max), ("vminsw", min)):
            j.add(op, regs, {"vd": lanewise(lambda x, y: f(s32(x), s32(y)), a, b)})
        for op, f in (("vcmpequw", lambda x, y: x == y), ("vcmpgtsw", lambda x, y: s32(x) > s32(y)),
                      ("vcmpgtuw", lambda x, y: x > y)):
            for other in (b, e, a, (1 << 127 | 1 << 95 | 1 << 63 | 1 << 31) ^ a):
                vd = lanewise(lambda x, y: M32 if f(x, y) else 0, a, other)
                j.add(op, {"va": a, "vb": other}, {"vd": vd})
                j.add(op + "128", {"va": a, "vb": other}, {"vd": vd})
                j.add(op + ".", {"va": a, "vb": other}, {"vd": vd, "cr": 0x80 if vd == M128 else 0x20 if not vd else 0})
        j.add("vcmpequw128.", {"vd": d, "va": a, "vb": e}, {"vd": eq, "cr": 0x80 if eq == M128 else 0x20 if not eq else 0})
    nan_free = [x for x in VEDGE if x & 0x7FFFFFFF <= 0x7F800000]
    for i in range(32):
        for vb in (join(sgl(x) for x in (1.75, -2.5, 3.9e9, -3.9e9)), quads(rng, 1, nan_free)[0],
                   join(sgl(x / 2.0 ** i) for x in (2147483520.0, 2147483648.0, -2147483648.0, 4294967040.0)),
                   join((0x7FC00000, 0xFFC00000, 0x7F800001, 0x3F800000))):
            for pair, signed in ((("vctsxs", "vcfpsxws128"), True), (("vctuxs", "vcfpuxws128"), False)):
                got = [v_to_int(x, i, signed) for x in lanes(vb)]
                for op in pair:
                    j.add(op, {"vb": vb}, {"vd": join(w for w, _ in got), "vscr": NJ | any(s for _, s in got)}, imm=(i,))
        for vb in (join((1, M32, 0x7FFFFFFF, 0x80000000)), join((0x01000001, 0x01000003, 0x7FFFFFC0, 0xFFFFFF80))):
            for pair, signed in ((("vcfsx", "vcsxwfp128"), True), (("vcfux", "vcuxwfp128"), False)):
                for op in pair:
                    j.add(op, {"vb": vb}, {"vd": lanewise(lambda x: v_from_int(x, i, signed), vb)}, imm=(i,))
        simm = i - 32 if i & 16 else i
        for op in ("vspltisw", "vspltisw128"):
            j.add(op, {}, {"vd": join([simm] * 4)}, imm=(i,))
    a, b, d = (int.from_bytes(bytes(range(s, s + 16)), "big") for s in (0x10, 0x40, 0x80))
    for i in range(4):
        for op in ("vspltw", "vspltw128"):
            j.add(op, {"vb": b}, {"vd": join([lanes(b)[i]] * 4)}, imm=(i,))
    for i in range(16):
        for op in ("vsldoi", "vsldoi128"):
            j.add(op, {"va": a, "vb": b}, {"vd": (a << 128 | b) >> 128 - 8 * i & M128}, imm=(i,))
        for z in range(4):
            r = lanes(b)[z:] + lanes(b)[:z]
            j.add("vrlimi128", {"vd": d, "vb": b}, {"vd": join(r[k] if i >> 3 - k & 1 else lanes(d)[k] for k in range(4))},
                  imm=(i, z))
    for p in range(256):
        j.add("vpermwi128", {"vb": b}, {"vd": join(lanes(b)[p >> 6 - 2 * k & 3] for k in range(4))}, imm=(p,))
    return j


def job_d3d(target, mode):
    j = Job("07-d3d", "The D3D pack and unpack instructions. \"sdk\" is what our recompiler computes today; the other "
            "models are other readings. Where the 360 agrees with none, results.jsonl has its answer.", target)
    rng = random.Random(365)
    three = lambda *xs: join(0x40400000 + x & M32 for x in xs)
    unpack_in = [0, M128, 0x00010203_04050607_08090A0B_0C0D0E0F, join((0, 0, 0x80000001, 0x7FFF8000)),
                 join((0, 0, 0x7C00FC00, 0x03FF8001)), join((0, 0, 0x80000800, 0x20080200)),
                 join((0, 0, 0x3C00BC00, 0x7BFF0400)), join((0, 0, 0x98000080, 0x00080000))]
    for t in range(7):
        for low in range(4):
            for vb in unpack_in + [rng.getrandbits(128) for _ in range(4)]:
                names = ["sdk"] + (["min-is-nan"] if t in (1, 2, 4, 6) else ["half-denormals"] if t in (3, 5) else [])
                models = {n: {"vd": unpack_d3d(vb, t, n)} for n in names if unpack_d3d(vb, t, n) is not None}
                if t == 6:
                    models["3.0 + X lanes"] = {"vd": unpack_d3d(vb, t, "plain")}
                j.add("vupkd3d128", {"vb": vb}, models=models, imm=(t << 2 | low,), tag=f"type {t}")
        colors = join(x | 0x3F800000 for x in (0x10, 0x20, 0x30, 0x40))
        ins = [three(1, 2, 3, 1), three(-1, -2, -3, 0), three(511, -511, 512, 3), three(32767, -32767, 32768, -32768),
               three(0x7FFFF, -0x7FFFF, 0x80000, 15), three(255, 256, -1, 128), colors,
               join(sgl(x) for x in (1.0, -2.0, 0.5, 65504.0)), join(sgl(x) for x in (65505.0, 1e9, 6.1e-5, 6e-8)),
               join(sgl(x) for x in (1.0009766, 1.00048828125, 1.00146484375, 5.9e-5)),
               join((0x7F800000, 0xFF800000, 0x7FC00000, 0x80000000))]
        d = 0x80818283_84858687_88898A8B_8C8D8E8F
        for low in range(4):
            for z in range(4):
                for vb in ins:
                    got = sdk_pack(d, vb, t, low, z)
                    # What the SDK's C++ leaves open: a signed subtraction that overflows. Our compiler doesn't wrap it.
                    models = {} if got is None else \
                        {"sdk": {"vd": got}, "32-bit wrap": {"vd": sdk_pack(d, vb, t, low, z, wrap=True)}}
                    j.add("vpkd3d128", {"vd": d, "vb": vb}, imm=(t << 2 | low, z), tag=f"type {t} mode {low} shift {z}",
                          models=models)
    return j


def job_memory(target, mode):
    j = Job("08-memory", "Loads, stores and dcbz on the console's 256-byte scratch buffer (rb is the offset).", target)
    rng = random.Random(366)
    pattern = bytes(range(256))
    v = 0xA0A1A2A3A4A5A6A7A8A9AAABACADAEAF
    vs = v.to_bytes(16, "big")
    num = lambda bs: int.from_bytes(bs, "big")

    def case(op, rb, mem, expect, after=None, mask=None, models=None, **regs):
        want = {**expect, "mem": num(after if after is not None else mem)} if models is None else None
        j.add(op, {"rb": rb, "mem": num(mem), **regs}, want, mask, models)

    for rb in (0, 1, 31, 32, 64, 100, 127, 128, 200, 255):
        def zeroed(size):
            at = rb & ~(size - 1)
            return {"mem": num(bytes(0 if at <= i < at + size else x for i, x in enumerate(b"\xAA" * 256)))}
        for op in ("dcbz", "dcbz128"):
            case(op, rb, b"\xAA" * 256, {}, models={"32 bytes": zeroed(32), "128 bytes": zeroed(128)})
    for rb in list(range(16)) + [17, 47, 128, 143, 240, 255]:
        block, e = rb & ~15, rb & 15
        line = pattern[block:block + 16]

        def stored(at, data): return pattern[:at] + data + pattern[at + len(data):]
        for x in ("", "128"):
            case("lvsl" + x, rb, pattern, {"vd": num(bytes(range(e, e + 16)))})
            case("lvsr" + x, rb, pattern, {"vd": num(bytes(range(16 - e, 32 - e)))})
            word_at = rb & 12
            lane = 0xFFFFFFFF << 96 - 8 * word_at
            case("lvewx" + x, rb, pattern, {"vd": num(line) & lane}, mask={"vd": lane}, vd=v)
            case("stvewx" + x, rb, pattern, {}, stored(block + word_at, vs[word_at:word_at + 4]), vd=v)
            for hint in ("", "l"):
                name = lambda op: op + hint + x
                case(name("lvx"), rb, pattern, {"vd": num(line)}, vd=v)
                case(name("stvx"), rb, pattern, {}, stored(block, vs), vd=v)
                case(name("lvlx"), rb, pattern, {"vd": num(line[e:] + bytes(e))}, vd=v)
                case(name("lvrx"), rb, pattern, {"vd": num(bytes(16 - e) + line[:e])}, vd=v)
                case(name("stvlx"), rb, pattern, {}, stored(rb, vs[:16 - e]), vd=v)
                case(name("stvrx"), rb, pattern, {}, stored(block, vs[16 - e:]), vd=v)
        for op, size in (("lvebx", 1), ("lvehx", 2)):
            at = rb & 15 & ~(size - 1)
            lane = (1 << 8 * size) - 1 << 8 * (16 - size - at)
            case(op, rb, pattern, {"vd": num(line) & lane}, mask={"vd": lane}, vd=v)
            case("st" + op[1:], rb, pattern, {}, stored(block + at, vs[at:at + size]), vd=v)
    for k in range(8):
        mem = bytes(rng.getrandbits(8) for _ in range(256))
        at = rng.randrange(0, 256, 8)
        r = rng.getrandbits(64)
        rs = r.to_bytes(8, "big")
        for op, size, signed, swap in (("lbzx", 1, 0, 0), ("lhzx", 2, 0, 0), ("lhax", 2, 1, 0), ("lwzx", 4, 0, 0),
                                       ("lwax", 4, 1, 0), ("ldx", 8, 0, 0), ("lhbrx", 2, 0, 1), ("lwbrx", 4, 0, 1)):
            n = int.from_bytes(mem[at:at + size], "little" if swap else "big", signed=bool(signed)) & M64
            case(op, at, mem, {"rd": n}, rd=r)
        for op, size, swap in (("stbx", 1, 0), ("sthx", 2, 0), ("stwx", 4, 0), ("stdx", 8, 0), ("sthbrx", 2, 1),
                               ("stwbrx", 4, 1)):
            data = rs[8 - size:][::-1] if swap else rs[8 - size:]
            case(op, at, mem, {}, mem[:at] + data + mem[at + size:], rd=r)
    for x in (0, 0x80000000, 1, 0x807FFFFF, 0x00400000, 0x7F7FFFFF, 0x7F800000, 0x7F800001, 0xFFC12345, 0x3DCCCCCD):
        mem = x.to_bytes(4, "big") + pattern[4:]
        case("lfsx", 0, mem, {"fd": widen(x)})
        case("stfsx", 8, pattern, {}, pattern[:8] + x.to_bytes(4, "big") + pattern[12:], fd=widen(x))
    for x in (0, 1, dbl(0.1), 0x7FF0000000000001, 0xFFF8000000000001, 0x123456789ABCDEF0):
        case("lfdx", 0, x.to_bytes(8, "big") + pattern[8:], {"fd": x})
        case("stfdx", 16, pattern, {}, pattern[:16] + x.to_bytes(8, "big") + pattern[24:], fd=x)
        case("stfiwx", 16, pattern, {}, pattern[:16] + (x & M32).to_bytes(4, "big") + pattern[20:], fd=x)
    for x in (dbl(0.1), dbl(1 + 2.0 ** -24), dbl(2.0 ** -149), dbl(2.0 ** -130 * 1.3)):
        # A double that isn't a single: the store cuts the extra bits off (Power ISA SINGLE); rounding is the other idea.
        e = (x >> 52 & 0x7FF) - 896
        cut = (x >> 32 & 0xC0000000 | x >> 29 & 0x3FFFFFFF) if e > 0 else \
            (x >> 32 & 0x80000000 | (1 << 23 | x >> 29 & 0x7FFFFF) >> 1 - e)
        near = sgl(struct.unpack(">d", struct.pack(">Q", x))[0])
        case("stfsx", 0, pattern, {}, models={"bits cut off": {"mem": num(cut.to_bytes(4, "big") + pattern[4:])},
                                              "rounded": {"mem": num(near.to_bytes(4, "big") + pattern[4:])}}, fd=x)
    return j


def job_estimates(target, mode):
    j = Job("09-estimates", "The estimate instructions over their whole input tables. The answers are recorded; the model "
            "\"ps3\", when there, is what a PS3 answered for the same input.", target)
    rng = random.Random(367)
    quad = lambda xs: [join((xs + xs[:3])[k:k + 4]) for k in range(0, len(xs), 4)]
    # 4,096 steps through the fraction (the hardware's tables use fewer bits), and for the square root both parities.
    recip = quad([0x3F800000 | k << 11 for k in range(4096)])
    root = quad([0x3F800000 + (k << 12) for k in range(4096)])
    power = quad([sgl(-4 + k / 256) for k in range(2048)] + [sgl(k * 17.3 - 160) for k in range(20)])
    edge = quads(rng, 12)
    for vb in recip + edge:
        for op in ("vrefp", "vrefp128"):
            j.add(op, {"vb": vb})
    for vb in root + edge:
        for op in ("vrsqrtefp", "vrsqrtefp128"):
            j.add(op, {"vb": vb})
    for vb in power + edge:
        for op in ("vexptefp", "vexptefp128"):
            j.add(op, {"vb": vb})
    for vb in recip[::2] + root[1::4] + edge:
        for op in ("vlogefp", "vlogefp128"):
            j.add(op, {"vb": vb})
    for k in range(1024):
        j.add("fres", {"fb": dbl(1 + k / 1024)})
        j.add("frsqrte", {"fb": dbl((1 + k % 512 / 512) * (1 + k // 512))})
    for x in (0.0, -0.0, math.inf, -math.inf, -1.0, 1e-300, 1e300, 2.0 ** -1060, 2.0 ** 127, 2.0 ** 128, 2.0 ** -140):
        j.add("fres", {"fb": dbl(x)})
        j.add("frsqrte", {"fb": dbl(x)})
    return j


def job_java(target, mode):
    j = Job("90-risky-java", "RISKY: the vector unit with VSCR NJ off and denormals. It may raise an exception the "
            "program has no handler for, which stops the 360 until it is turned off and on. Run by hand, last.", target)
    for vb in (join((1, 0x7FFFFF, 0x80000001, 0x3F800000)), join((0x00800000, 0x80800000, 0x007FFFFF, 0))):
        half = join([0x3F000000] * 4)
        for op in ("vaddfp", "vmaddfp", "vaddfp128", "vmulfp128"):
            j.add(op, {"va": vb, "vb": vb if op != "vmulfp128" else half, "vc": half, "vscr": 0}, risky=True, tag="NJ off")
    return j


def job_unaligned(target, mode):
    j = Job("91-risky-unaligned", "RISKY: unaligned integer loads and stores, some across a 128-byte line. An alignment "
            "exception stops the 360 until it is turned off and on. Run by hand, last.", target)
    pattern = bytes(range(256))
    num = lambda bs: int.from_bytes(bs, "big")
    for at in (1, 2, 3, 5, 13, 126, 127):
        for op, size in (("lhzx", 2), ("lwzx", 4), ("ldx", 8), ("lwbrx", 4)):
            data = pattern[at:at + size]
            j.add(op, {"rb": at, "mem": num(pattern), "memflags": 1},
                  {"rd": num(data[::-1] if op == "lwbrx" else data)}, risky=True, tag=f"offset {at}")
        for op, size in (("sthx", 2), ("stwx", 4), ("stdx", 8)):
            data = (0xA0A1A2A3A4A5A6A7).to_bytes(8, "big")[8 - size:]
            j.add(op, {"rd": 0xA0A1A2A3A4A5A6A7, "rb": at, "mem": num(pattern), "memflags": 1},
                  {"mem": num(pattern[:at] + data + pattern[at + size:])}, risky=True, tag=f"offset {at}")
    return j


JOBS = (job_mode, job_cr0, job_carry, job_rounding, job_denormals, job_vmx128, job_d3d, job_memory, job_estimates,
        job_java, job_unaligned)


def make(folder, target="x360"):
    """Writes every job for a console; returns {name: cases}."""
    folder.mkdir(parents=True, exist_ok=True)
    made = {}
    for build in JOBS:
        job = build(target, 32 if target == "x360" else 64)
        if target == "ps3" and "risky" in job.name:
            continue
        if job.rows:
            job.write(folder)
            made[job.name] = len(job.rows)
    return made


def add_ps3(job, results):
    """Adds a PS3's answers (results.jsonl files of a batch run) to a 360 job as the model "ps3", for every case whose
    instruction, or whose AltiVec form, the PS3 ran with the same inputs."""
    key = lambda r: (r["op"].replace("128", ""), tuple(r.get("imm") or ()), json.dumps(r["operands"], sort_keys=True))
    known = {}
    for path in results:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("answer"):
                known[key(row)] = row["answer"]
    out, n = [], 0
    for line in job.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            row = json.loads(line)
            got = known.get(key(row))
            if got:
                field = "vd" if "vd" in got else "fd" if "fd" in got else None
                if field:
                    row.setdefault("models", {})["ps3"] = {field: got[field]}
                    n += 1
            line = json.dumps(row)
        out.append(line)
    job.write_text("\n".join(out) + "\n", encoding="utf-8")
    return n


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    m = sub.add_parser("make")
    m.add_argument("folder", type=Path)
    m.add_argument("--target", choices=("x360", "ps3"), default="x360")
    p = sub.add_parser("add-ps3")
    p.add_argument("job", type=Path)
    p.add_argument("results", type=Path, nargs="+")
    a = ap.parse_args(argv)
    if a.command == "make":
        made = make(a.folder, a.target)
        print("\n".join(f"{name}: {n} cases" for name, n in made.items()) + f"\n{sum(made.values())} cases in {a.folder}")
    else:
        print(f"{add_ps3(a.job, a.results)} cases of {a.job.name} now have the PS3's answer")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
