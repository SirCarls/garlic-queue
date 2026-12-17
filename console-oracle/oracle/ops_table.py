#!/usr/bin/env python3
"""The instruction table shared by the PS3 and Xbox 360 oracles.

Every instruction the consoles can run is listed here once. Each entry becomes a
precompiled two-word snippet (the instruction, then `blr`) inside the console
program, so nothing is generated or patched at run time: the console only ever
runs code that was compiled into it.

Fixed registers (the same in every snippet, and in the request format):

    vector  vD=v1  vA=v2  vB=v3  vC=v4
    float   fD=f1  fA=f2  fB=f3  fC=f4
    integer rD=r5  rA=r6  rB=r7  rC=r8

The operands keep the PowerPC's own order. `fmadd` computes fD = fA*fC + fB,
`vmaddfp` computes vD = vA*vC + vB, and `vmaddfp128` computes vD = vA*vB + vD
(VMX128's multiply-adds read vD). The table's `formula` says it for each.

Encodings: the PowerPC and AltiVec ones from the Power ISA; the VMX128 ones from
Xenia's decoder (xenia-project/xenia, src/xenia/cpu/ppc, BSD) and checked
against libxenon's binutils VMX128 patch (Free60Project/libxenon,
toolchain/binutils-2.28-vmx128.diff). Reference only; nothing is copied.

Usage:
    python3 ops_table.py gen ps3  <out.h>     # PS3 table (PowerPC + AltiVec)
    python3 ops_table.py gen x360 <out.h>     # Xbox 360 table (+ VMX128)
    python3 ops_table.py list [ps3|x360]      # print the table
"""
from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass, field

VD, VA, VB, VC = 1, 2, 3, 4
FD, FA, FB, FC = 1, 2, 3, 4
RD, RA, RB, RC = 5, 6, 7, 8
BLR = 0x4E800020

# Which parts of the state an instruction touches (for readable JSON replies).
VEC, FPU, GPR, CR, XER, VSCR, FPSCR = 1, 2, 4, 8, 16, 32, 64
# MEM: the instruction reads or writes memory. Xbox 360 only. The console forces rA to its own 256-byte scratch
# buffer and clamps rB (the offset) into it, so such an entry can only touch that buffer (see oracle_common.c).
MEM = 128
# Op.mem for MEM entries: the access size in the low 6 bits, plus
MEM_SELF_ALIGN = 0x80  # the hardware itself aligns the address (vector loads and stores, dcbz) or reads nothing
MEM_UNALIGNED_OK = 0x40  # the request may ask for an unaligned offset (integer loads and stores only)


@dataclass(frozen=True)
class Op:
    name: str
    word: int
    imm: tuple[int, ...] = ()
    cls: int = 0
    x360_only: bool = False
    formula: str = ""
    imm_names: tuple[str, ...] = field(default=())
    mem: int = 0

    @property
    def key(self) -> str:
        return self.name + "".join(f":{i}" for i in self.imm)


OPS: list[Op] = []


def add(name, word, cls, formula="", imm=(), imm_names=(), x360=False, mem=0):
    assert 0 <= word <= 0xFFFFFFFF, name
    assert bool(mem) == bool(cls & MEM), name
    assert not (cls & MEM) or x360, f"{name}: memory entries are Xbox 360 only"
    OPS.append(Op(name, word, tuple(imm), cls, x360, formula, tuple(imm_names), mem))


# --------------------------------------------------------------------------
# Floating point (primary opcode 63 = double, 59 = single)
# --------------------------------------------------------------------------
def a_form(prim, xo, frt=0, fra=0, frb=0, frc=0, rc=0):
    return (prim << 26) | (frt << 21) | (fra << 16) | (frb << 11) | (frc << 6) | (xo << 1) | rc


def x_form(prim, xo, rt=0, ra=0, rb=0, rc=0):
    return (prim << 26) | (rt << 21) | (ra << 16) | (rb << 11) | (xo << 1) | rc


F = FPU | FPSCR
for prim, sfx in ((63, ""), (59, "s")):
    add("fadd" + sfx, a_form(prim, 21, FD, FA, FB), F, "fD = fA + fB")
    add("fsub" + sfx, a_form(prim, 20, FD, FA, FB), F, "fD = fA - fB")
    add("fmul" + sfx, a_form(prim, 25, FD, FA, 0, FC), F, "fD = fA * fC")
    add("fdiv" + sfx, a_form(prim, 18, FD, FA, FB), F, "fD = fA / fB")
    add("fsqrt" + sfx, a_form(prim, 22, FD, 0, FB), F, "fD = sqrt(fB)")
    add("fmadd" + sfx, a_form(prim, 29, FD, FA, FB, FC), F, "fD = fA*fC + fB (one rounding)")
    add("fmsub" + sfx, a_form(prim, 28, FD, FA, FB, FC), F, "fD = fA*fC - fB (one rounding)")
    add("fnmadd" + sfx, a_form(prim, 31, FD, FA, FB, FC), F, "fD = -(fA*fC + fB)")
    add("fnmsub" + sfx, a_form(prim, 30, FD, FA, FB, FC), F, "fD = -(fA*fC - fB)")
add("fres", a_form(59, 24, FD, 0, FB), F, "fD ~= 1/fB (single-precision estimate)")
add("frsqrte", a_form(63, 26, FD, 0, FB), F, "fD ~= 1/sqrt(fB) (estimate)")
add("fsel", a_form(63, 23, FD, FA, FB, FC), F, "fD = fA >= 0 ? fC : fB")
for nm, xo, f in (("frsp", 12, "fD = (float)fB"), ("fctiw", 14, "fD = int32(fB), FPSCR rounding"),
                  ("fctiwz", 15, "fD = int32(fB), toward zero"), ("fctid", 814, "fD = int64(fB), FPSCR rounding"),
                  ("fctidz", 815, "fD = int64(fB), toward zero"), ("fcfid", 846, "fD = (double)int64 bits of fB"),
                  ("fneg", 40, "fD = -fB"), ("fmr", 72, "fD = fB"), ("fnabs", 136, "fD = -|fB|"),
                  ("fabs", 264, "fD = |fB|")):
    add(nm, x_form(63, xo, FD, 0, FB), F, f)
add("fcmpu", (63 << 26) | (1 << 23) | (FA << 16) | (FB << 11) | (0 << 1), F | CR, "cr1 = compare fA, fB (unordered)")
add("fcmpo", (63 << 26) | (1 << 23) | (FA << 16) | (FB << 11) | (32 << 1), F | CR, "cr1 = compare fA, fB (ordered)")

# --------------------------------------------------------------------------
# Integer (primary 31), record forms so CR0 is reported too
# --------------------------------------------------------------------------
G = GPR | CR | XER


def xo_form(xo, rd, ra, rb, oe, rc):
    return (31 << 26) | (rd << 21) | (ra << 16) | (rb << 11) | (oe << 10) | (xo << 1) | rc


for nm, xo, two, f in (("add", 266, True, "rD = rA + rB"), ("addc", 10, True, "rD = rA + rB, CA"),
                       ("adde", 138, True, "rD = rA + rB + CA"), ("subf", 40, True, "rD = rB - rA"),
                       ("subfc", 8, True, "rD = rB - rA, CA"), ("subfe", 136, True, "rD = ~rA + rB + CA"),
                       ("neg", 104, False, "rD = -rA"), ("mullw", 235, True, "rD = low32(rA*rB)"),
                       ("mulld", 233, True, "rD = low64(rA*rB)"), ("divw", 491, True, "rD = rA / rB (int32)"),
                       ("divwu", 459, True, "rD = rA / rB (uint32)"), ("divd", 489, True, "rD = rA / rB (int64)"),
                       ("divdu", 457, True, "rD = rA / rB (uint64)")):
    for oe in (0, 1):
        add(nm + ("o." if oe else "."), xo_form(xo, RD, RA, RB if two else 0, oe, 1), G, f)
for nm, xo, f in (("mulhw", 75, "rD = high32(rA*rB)"), ("mulhwu", 11, "rD = high32(rA*rB) unsigned"),
                  ("mulhd", 73, "rD = high64(rA*rB)"), ("mulhdu", 9, "rD = high64(rA*rB) unsigned")):
    add(nm + ".", xo_form(xo, RD, RA, RB, 0, 1), G, f)
# X-form logical: source in the RS field (rA input), result in the RA field (rD)
for nm, xo, two, f in (("cntlzw", 26, False, "rD = leading zeros of low32(rA)"),
                       ("cntlzd", 58, False, "rD = leading zeros of rA"),
                       ("extsb", 954, False, "rD = sign-extend byte"), ("extsh", 922, False, "rD = sign-extend half"),
                       ("extsw", 986, False, "rD = sign-extend word"), ("slw", 24, True, "rD = rA << rB (32-bit)"),
                       ("srw", 536, True, "rD = rA >> rB (32-bit)"), ("sraw", 792, True, "rD = rA >>a rB (32-bit), CA"),
                       ("sld", 27, True, "rD = rA << rB"), ("srd", 539, True, "rD = rA >> rB"),
                       ("srad", 794, True, "rD = rA >>a rB, CA"), ("and", 28, True, "rD = rA & rB"),
                       ("or", 444, True, "rD = rA | rB"), ("xor", 316, True, "rD = rA ^ rB")):
    add(nm + ".", x_form(31, xo, RA, RD, RB if two else 0, 1), G, f)
for sh in range(32):
    add("srawi.", x_form(31, 824, RA, RD, sh, 1), G, "rD = rA >>a SH (32-bit), CA", (sh,), ("sh",))

# --------------------------------------------------------------------------
# AltiVec / VMX (primary 4): the PS3's Cell and the 360's Xenon both have these
# --------------------------------------------------------------------------
V = VEC | VSCR


def vx(xo, vd=VD, va=VA, vb=VB):
    return (4 << 26) | (vd << 21) | (va << 16) | (vb << 11) | xo


def va_form(xo, vc=VC):
    return (4 << 26) | (VD << 21) | (VA << 16) | (VB << 11) | (vc << 6) | xo


for nm, xo, f in (("vaddfp", 10, "vD = vA + vB"), ("vsubfp", 74, "vD = vA - vB"), ("vmaxfp", 1034, "vD = max"),
                  ("vminfp", 1098, "vD = min"), ("vadduwm", 128, ""), ("vadduws", 640, ""), ("vaddsws", 896, ""),
                  ("vsubuwm", 1152, ""), ("vsubuws", 1664, ""), ("vsubsws", 1920, ""), ("vmaxsw", 386, ""),
                  ("vminsw", 898, ""), ("vand", 1028, ""), ("vandc", 1092, ""), ("vor", 1156, ""), ("vxor", 1220, ""),
                  ("vnor", 1284, ""), ("vslw", 388, ""), ("vsrw", 644, ""), ("vsraw", 900, ""), ("vrlw", 132, ""),
                  ("vmrghw", 140, ""), ("vmrglw", 396, ""), ("vpkuwum", 78, ""), ("vpkuwus", 206, ""),
                  ("vpkswss", 462, ""), ("vpkswus", 334, ""), ("vpkuhum", 14, ""), ("vpkshss", 398, ""),
                  ("vsl", 452, ""), ("vsr", 708, ""), ("vslo", 1036, ""), ("vsro", 1100, "")):
    add(nm, vx(xo), V, f)
for nm, xo, f in (("vrefp", 266, "vD ~= 1/vB (estimate)"), ("vrsqrtefp", 330, "vD ~= 1/sqrt(vB) (estimate)"),
                  ("vexptefp", 394, "vD ~= 2^vB (estimate)"), ("vlogefp", 458, "vD ~= log2(vB) (estimate)"),
                  ("vrfin", 522, "round to nearest"), ("vrfiz", 586, "round toward zero"),
                  ("vrfip", 650, "round toward +inf"), ("vrfim", 714, "round toward -inf"),
                  ("vupkhsh", 590, ""), ("vupklsh", 718, ""), ("vupkhsb", 526, ""), ("vupklsb", 654, "")):
    add(nm, vx(xo, va=0), V, f)
for nm, xo, f in (("vcfux", 778, "vD = (float)uint32(vB) / 2^UIMM"), ("vcfsx", 842, "vD = (float)int32(vB) / 2^UIMM"),
                  ("vctuxs", 906, "vD = sat_uint32(vB * 2^UIMM)"), ("vctsxs", 970, "vD = sat_int32(vB * 2^UIMM)")):
    for u in range(32):
        add(nm, vx(xo, va=u), V, f, (u,), ("uimm",))
for u in range(4):
    add("vspltw", vx(652, va=u), V, "vD = splat word UIMM of vB", (u,), ("uimm",))
for s in range(32):
    add("vspltisw", vx(908, va=s, vb=0), V, "vD = splat sign-extended 5-bit SIMM", (s,), ("simm5",))
for nm, xo in (("vcmpeqfp", 198), ("vcmpgefp", 454), ("vcmpgtfp", 710), ("vcmpbfp", 966),
               ("vcmpequw", 134), ("vcmpgtsw", 902), ("vcmpgtuw", 646)):
    add(nm, vx(xo), V, "vD = per-lane mask")
    add(nm + ".", vx(xo) | 0x400, V | CR, "vD = per-lane mask, cr6 = all/none")
add("vmaddfp", va_form(46), V, "vD = vA*vC + vB")
add("vnmsubfp", va_form(47), V, "vD = -(vA*vC - vB)")
add("vperm", va_form(43), V, "vD = bytes of vA:vB chosen by vC")
add("vsel", va_form(42), V, "vD = vC ? vB : vA (bitwise)")
for sh in range(16):
    add("vsldoi", va_form(44, vc=sh), V, "vD = bytes SH..SH+15 of vA:vB", (sh,), ("sh",))

# --------------------------------------------------------------------------
# VMX128 (Xbox 360 only). Low registers only, so the split register fields'
# high bits are all zero and only the base word and the low fields matter.
# --------------------------------------------------------------------------
X = VEC | VSCR


def vx128(base, va=VA, vb=VB):
    return base | (VD << 21) | (va << 16) | (vb << 11)


def vx128_3(base, imm=0):
    return base | (VD << 21) | (imm << 16) | (VB << 11)


VX128_BINARY = (
    ("vaddfp128", 0x14000010, "vD = vA + vB"), ("vsubfp128", 0x14000050, "vD = vA - vB"),
    ("vmulfp128", 0x14000090, "vD = vA * vB"), ("vmaddfp128", 0x140000D0, "vD = vA*vB + vD"),
    ("vmaddcfp128", 0x14000110, "vD = vA*vD + vB"), ("vnmsubfp128", 0x14000150, "vD = -(vA*vB - vD)"),
    ("vmsum3fp128", 0x14000190, "vD = splat(dot3(vA, vB))"), ("vmsum4fp128", 0x140001D0, "vD = splat(dot4(vA, vB))"),
    ("vpkshss128", 0x14000200, ""), ("vand128", 0x14000210, ""), ("vpkshus128", 0x14000240, ""),
    ("vandc128", 0x14000250, ""), ("vpkswss128", 0x14000280, ""), ("vnor128", 0x14000290, ""),
    ("vpkswus128", 0x140002C0, ""), ("vor128", 0x140002D0, ""), ("vpkuhum128", 0x14000300, ""),
    ("vxor128", 0x14000310, ""), ("vpkuhus128", 0x14000340, ""), ("vsel128", 0x14000350, "vD = vD ? vB : vA (bitwise)"),
    ("vpkuwum128", 0x14000380, ""), ("vslo128", 0x14000390, ""), ("vpkuwus128", 0x140003C0, ""),
    ("vsro128", 0x140003D0, ""), ("vrlw128", 0x18000050, ""), ("vslw128", 0x180000D0, ""),
    ("vsraw128", 0x18000150, ""), ("vsrw128", 0x180001D0, ""), ("vmaxfp128", 0x18000280, ""),
    ("vminfp128", 0x180002C0, ""), ("vmrghw128", 0x18000300, ""), ("vmrglw128", 0x18000340, ""),
)
for nm, base, f in VX128_BINARY:
    add(nm, vx128(base), X, f, x360=True)
for nm, base in (("vupkhsb128", 0x18000380), ("vupklsb128", 0x180003C0)):
    add(nm, vx128(base, va=0), X, "unpack (Xenia's name; binutils agrees)", x360=True)
for nm, base in (("vcmpeqfp128", 0x18000000), ("vcmpgefp128", 0x18000080), ("vcmpgtfp128", 0x18000100),
                 ("vcmpbfp128", 0x18000180), ("vcmpequw128", 0x18000200)):
    add(nm, vx128(base), X, "vD = per-lane mask", x360=True)
    add(nm + ".", vx128(base) | 0x40, X | CR, "vD = per-lane mask, cr6 = all/none", x360=True)
add("vperm128", vx128(0x14000000) | (VC << 6), X, "vD = bytes of vA:vB chosen by vC (vC is v0-v7)", x360=True)
for nm, base, f in (("vrefp128", 0x18000630, "vD ~= 1/vB (estimate)"),
                    ("vrsqrtefp128", 0x18000670, "vD ~= 1/sqrt(vB) (estimate)"),
                    ("vexptefp128", 0x180006B0, "vD ~= 2^vB (estimate)"), ("vlogefp128", 0x180006F0, "vD ~= log2(vB) (estimate)"),
                    ("vrfim128", 0x18000330, ""), ("vrfin128", 0x18000370, ""), ("vrfip128", 0x180003B0, ""),
                    ("vrfiz128", 0x180003F0, "")):
    add(nm, vx128_3(base), X, f, x360=True)
for nm, base, f in (("vcfpsxws128", 0x18000230, "vD = sat_int32(vB * 2^IMM)"),
                    ("vcfpuxws128", 0x18000270, "vD = sat_uint32(vB * 2^IMM)"),
                    ("vcsxwfp128", 0x180002B0, "vD = (float)int32(vB) / 2^IMM"),
                    ("vcuxwfp128", 0x180002F0, "vD = (float)uint32(vB) / 2^IMM"),
                    ("vspltisw128", 0x18000770, "vD = splat sign-extended 5-bit IMM")):
    for i in range(32):
        add(nm, vx128_3(0, i) | base, X, f, (i,), ("imm",), x360=True)
for i in range(4):
    add("vspltw128", vx128_3(0x18000730, i), X, "vD = splat word IMM of vB", (i,), ("imm",), x360=True)
for t in range(7):
    for low in range(4):
        add("vupkd3d128", vx128_3(0x180007F0, (t << 2) | low), X,
            "unpack D3D type (IMM>>2): 0 D3DCOLOR, 1 NORMSHORT2, 2 NORMPACKED32, 3 FLOAT16_2, 4 NORMSHORT4, "
            "5 FLOAT16_4, 6 NORMPACKED64", ((t << 2) | low,), ("imm",), x360=True)
for t in range(7):
    for pack in range(4):
        for z in range(4):
            add("vpkd3d128", vx128_3(0x18000610, (t << 2) | pack) | (z << 6), X,
                "pack vB as D3D type IMM>>2, mode IMM&3, shift z, merged into vD", ((t << 2) | pack, z),
                ("imm", "z"), x360=True)
for imm in range(16):
    for z in range(4):
        add("vrlimi128", vx128_3(0x18000710, imm) | (z << 6), X,
            "vD lanes picked by IMM (x=8 .. w=1) from vB rotated left z words", (imm, z), ("imm", "z"), x360=True)
for sh in range(16):
    add("vsldoi128", vx128(0x10000010) | (sh << 6), X, "vD = bytes SH..SH+15 of vA:vB", (sh,), ("sh",), x360=True)
for p in range(256):
    add("vpermwi128", 0x18000210 | (VD << 21) | ((p & 31) << 16) | (VB << 11) | ((p >> 5) << 6), X,
        "vD = words of vB picked by PERM (x = bits 7-6 ... w = bits 1-0)", (p,), ("perm",), x360=True)


# --------------------------------------------------------------------------
# Rotate-and-mask record forms (both consoles). Added at the end so every earlier op keeps its index.
# --------------------------------------------------------------------------
# M-form: rS (the RS field) is the rA input, the result goes to the RA field = rD. A word rotate works on the low
# word doubled into 64 bits, so a wrapping mask (MB > ME) keeps rotated bits in the upper word, and CR0 compares all
# 64 bits. Chosen cases: the aliases rotlwi. (MB 0, ME 31) and clrlwi. (SH 0, ME 31), shifts, and wrapping masks,
# including the ones the recompiled games use (rlwinm. 1,0,30; rotlwi. 0; rlwinm. 0,24,22 and 0,23,5).
# [ps3-oracle 2026-12-08]
def m_form(prim, rs, ra, sh_or_rb, mb, me, rc):
    return (prim << 26) | (rs << 21) | (ra << 16) | (sh_or_rb << 11) | (mb << 6) | (me << 1) | rc


for sh, mb, me in ((0, 0, 31), (1, 0, 31), (8, 0, 31), (16, 0, 31), (24, 0, 31), (31, 0, 31),
                   (0, 1, 31), (0, 16, 31), (0, 24, 31), (1, 0, 30), (4, 0, 27), (28, 4, 31), (16, 16, 31),
                   (8, 0, 23), (31, 31, 31), (0, 0, 0), (0, 24, 22), (0, 23, 5), (8, 31, 0), (16, 16, 15),
                   (4, 28, 3), (31, 1, 0)):
    add("rlwinm.", m_form(21, RA, RD, sh, mb, me, 1), G, "rD = rotl32(rA, SH) & MASK(MB, ME), on the doubled word",
        (sh, mb, me), ("sh", "mb", "me"))
for mb, me in ((0, 31), (0, 30), (24, 22), (16, 15), (8, 23)):
    add("rlwnm.", m_form(23, RA, RD, RB, mb, me, 1), G, "rD = rotl32(rA, rB & 31) & MASK(MB, ME), on the doubled word",
        (mb, me), ("mb", "me"))


# --------------------------------------------------------------------------
# Xbox 360 additions, 2026-12-08 [console-oracles]. Appended so every earlier op keeps its index.
# --------------------------------------------------------------------------
# Carry forms that the table didn't have: CA and CR0 from the full 64-bit result (the 360 runs titles in 64-bit
# mode). Register-only and valid on the PS3 too; kept 360-only so the PS3 app needs no reinstall for them (move them
# to both consoles with the next PS3 table change).
def d_form(prim, rt, ra, si):
    return (prim << 26) | (rt << 21) | (ra << 16) | (si & 0xFFFF)


for nm, prim, f in (("addic", 12, "rD = rA + SIMM, CA"), ("addic.", 13, "rD = rA + SIMM, CA, CR0"),
                    ("subfic", 8, "rD = SIMM - rA, CA")):
    for si in (0, 1, -1, 0x7FFF, -0x8000):
        add(nm, d_form(prim, RD, RA, si), G, f, (si,), ("simm",), x360=True)
for nm, xo, f in (("addze", 202, "rD = rA + CA"), ("addme", 234, "rD = rA + CA - 1"),
                  ("subfze", 200, "rD = ~rA + CA"), ("subfme", 232, "rD = ~rA + CA - 1")):
    for oe in (0, 1):
        add(nm + ("o." if oe else "."), xo_form(xo, RD, RA, 0, oe, 1), G, f, x360=True)

# Memory instructions (Xbox 360 only), run against the console's 256-byte scratch buffer: rA (r6) is always the
# buffer's address (the request's rA is ignored and reported as 0) and rB (r7) is the offset into it, clamped so the
# access stays inside and rounded down to the access size unless the request allows an unaligned offset for an
# integer access. The buffer is 256-byte aligned, so it sits inside one 4 KB page and two 128-byte cache lines, and
# an address's low bits are the offset's: lvsl/lvsr, lvlx/lvrx and dcbz results don't depend on where the program was
# loaded. Loads put the result in rD (r5), fD (f1) or vD (v1); stores write rS = r5, fS = f1 or vS = v1.
# Not included: update forms (they write rA), lmw/stmw and string instructions, lwarx/stwcx. and the other
# reservation, cache-block and sync instructions except dcbz, and ldbrx (a Cell instruction Xenon may not have).
MI = GPR | MEM
MF = FPU | FPSCR | MEM
MV = VEC | MEM
INT_MEM = (("lbzx", 87, 1, MI, "rD = byte at EA"), ("lhzx", 279, 2, MI, "rD = halfword at EA"),
           ("lhax", 343, 2, MI, "rD = sign-extended halfword at EA"), ("lwzx", 23, 4, MI, "rD = word at EA"),
           ("lwax", 341, 4, MI, "rD = sign-extended word at EA"), ("ldx", 21, 8, MI, "rD = doubleword at EA"),
           ("lhbrx", 790, 2, MI, "rD = byte-reversed halfword at EA"),
           ("lwbrx", 534, 4, MI, "rD = byte-reversed word at EA"),
           ("stbx", 215, 1, MI, "byte at EA = rS"), ("sthx", 407, 2, MI, "halfword at EA = rS"),
           ("stwx", 151, 4, MI, "word at EA = rS"), ("stdx", 149, 8, MI, "doubleword at EA = rS"),
           ("sthbrx", 918, 2, MI, "halfword at EA = rS, byte-reversed"),
           ("stwbrx", 662, 4, MI, "word at EA = rS, byte-reversed"))
for nm, xo, size, cls, f in INT_MEM:
    add(nm, x_form(31, xo, RD, RA, RB), cls, f + " (EA = scratch + rB)", x360=True, mem=size | MEM_UNALIGNED_OK)
for nm, xo, size, f in (("lfsx", 535, 4, "fD = (double)single at EA"), ("lfdx", 599, 8, "fD = double at EA"),
                        ("stfsx", 663, 4, "single at EA = (float)fS"), ("stfdx", 727, 8, "double at EA = fS"),
                        ("stfiwx", 983, 4, "word at EA = low word of fS")):
    add(nm, x_form(31, xo, FD, RA, RB), MF, f + " (EA = scratch + rB)", x360=True, mem=size)
for nm, xo, f in (("lvsl", 6, "vD = shift-left permute control for EA & 15 (no memory read)"),
                  ("lvsr", 38, "vD = shift-right permute control for EA & 15 (no memory read)"),
                  ("lvebx", 7, "vD byte EA&15 = byte at EA (other bytes as the hardware leaves them)"),
                  ("lvehx", 39, "vD halfword = halfword at EA & ~1"), ("lvewx", 71, "vD word = word at EA & ~3"),
                  ("lvx", 103, "vD = 16 bytes at EA & ~15"), ("lvxl", 359, "vD = 16 bytes at EA & ~15 (LRU hint)"),
                  ("stvebx", 135, "byte at EA = vS byte EA&15"), ("stvehx", 167, "halfword at EA & ~1 from vS"),
                  ("stvewx", 199, "word at EA & ~3 from vS"), ("stvx", 231, "16 bytes at EA & ~15 = vS"),
                  ("stvxl", 487, "16 bytes at EA & ~15 = vS (LRU hint)"),
                  ("lvlx", 519, "vD = bytes EA..end of its 16-byte block, shifted to the left, zero-filled"),
                  ("lvrx", 551, "vD = bytes from the block start up to EA, shifted to the right, zero-filled"),
                  ("stvlx", 647, "bytes EA..block end = the left bytes of vS"),
                  ("stvrx", 679, "block start..EA-1 = the right bytes of vS"),
                  ("lvlxl", 775, "lvlx with the LRU hint"), ("lvrxl", 807, "lvrx with the LRU hint"),
                  ("stvlxl", 903, "stvlx with the LRU hint"), ("stvrxl", 935, "stvrx with the LRU hint")):
    add(nm, x_form(31, xo, VD, RA, RB), MV, f + " (EA = scratch + rB)", x360=True, mem=16 | MEM_SELF_ALIGN)
# VMX128 loads and stores: the VX128_1 form, extended opcode in bits 21-27 and 0b11 in bits 30-31, vD in bits 6-10
# (its high bits in 28-29 are zero for v1). Words from binutils' VMX128 table (thirdparty/disasm/ppc-dis.c in the
# ReXGlue SDK, VX128_1(4, xop)); checked by dev/agents/console-oracles/check_encodings.sh.
for nm, xop, f in (("lvewx128", 131, "lvewx"),  # PATCHED_OPS_NO_LVSL128
                   ("lvx128", 195, "lvx"), ("stvewx128", 387, "stvewx"), ("stvx128", 451, "stvx"),
                   ("lvxl128", 707, "lvxl"), ("stvxl128", 963, "stvxl"), ("lvlx128", 1027, "lvlx"),
                   ("lvrx128", 1091, "lvrx"), ("stvlx128", 1283, "stvlx"), ("stvrx128", 1347, "stvrx"),
                   ("lvlxl128", 1539, "lvlxl"), ("lvrxl128", 1603, "lvrxl"), ("stvlxl128", 1795, "stvlxl"),
                   ("stvrxl128", 1859, "stvrxl")):
    add(nm, (4 << 26) | (VD << 21) | (RA << 16) | (RB << 11) | xop, MV, f"the VMX128 form of {f} (EA = scratch + rB)",
        x360=True, mem=16 | MEM_SELF_ALIGN)
# dcbz: Xenon's lines are 128 bytes; whether plain dcbz clears 32 or 128 bytes is what this checks. dcbz128 is the
# L=1 form (binutils' dcbzl).
add("dcbz", x_form(31, 1014, 0, RA, RB), MEM, "zero the cache block holding EA (EA = scratch + rB)", x360=True,
    mem=1 | MEM_SELF_ALIGN)
add("dcbz128", x_form(31, 1014, 1, RA, RB), MEM, "zero the 128-byte block holding EA (EA = scratch + rB)", x360=True,
    mem=1 | MEM_SELF_ALIGN)


# --------------------------------------------------------------------------
# Edge values for random inputs (one source for the consoles' sweep generator,
# oracle/sweep.py and tools/oracle_client.py). Changing them changes sweep hashes.
F32_EDGE = (0x00000000, 0x80000000, 0x3F800000, 0xBF800000, 0x7F800000, 0xFF800000, 0x7FC00000, 0x7F800001,
            0x00000001, 0x007FFFFF, 0x00800000, 0x7F7FFFFF, 0x3F000000, 0x40490FDB, 0x4B000000, 0x4F000000,
            0xCF000000, 0x34000000)
F64_EDGE = (0x0000000000000000, 0x8000000000000000, 0x3FF0000000000000, 0xBFF0000000000000, 0x7FF0000000000000,
            0xFFF0000000000000, 0x7FF8000000000000, 0x7FF0000000000001, 0x0000000000000001, 0x000FFFFFFFFFFFFF,
            0x0010000000000000, 0x7FEFFFFFFFFFFFFF, 0x41E0000000000000, 0xC1E0000000000000, 0x43E0000000000000,
            0x3FE0000000000000, 0x4330000000000000)
INT_EDGE = (0, 1, 0xFFFFFFFFFFFFFFFF, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0x100000000, 0x7FFFFFFFFFFFFFFF,
            0x8000000000000000, 0xFFFFFFFF80000000, 31, 32, 63, 64)


def edge_tables_c() -> list[str]:
    out = []
    for name, vals, ty, suf, w in (("oracle_f32_edge", F32_EDGE, "uint32_t", "u", 8),
                                   ("oracle_f64_edge", F64_EDGE, "uint64_t", "ull", 16),
                                   ("oracle_int_edge", INT_EDGE, "uint64_t", "ull", 16)):
        body = ", ".join(f"0x{v:0{w}x}{suf}" for v in vals)
        out.append(f"const {ty} {name}[{len(vals)}] = {{{body}}};")
        out.append(f"#define {name.upper()}_N {len(vals)}u")
    return out


# --------------------------------------------------------------------------
# What the consoles may run. Every entry is checked by opcode before a header is written: register-only entries must
# be arithmetic, logical, FPU or vector instructions (no loads or stores, branches, traps, system calls, cache, sync
# or SPR/MSR instructions), and memory entries must be one of the listed loads, stores or dcbz, with rA = r6 and
# rB = r7, the registers the runner points at its scratch buffer.
# --------------------------------------------------------------------------
REGISTER_PRIMARIES = {4, 5, 6, 8, 12, 13, 21, 23, 31, 59, 63}
INT_XO9_OK = {266, 10, 138, 40, 8, 136, 104, 235, 233, 491, 459, 489, 457, 75, 11, 73, 9, 202, 234, 200, 232}
INT_XO10_OK = {26, 58, 954, 922, 986, 24, 536, 792, 27, 539, 794, 28, 444, 316, 824}
MEM_XO10_OK = {87, 279, 343, 23, 341, 21, 790, 534, 215, 407, 151, 149, 918, 662, 535, 599, 663, 727, 983,
               6, 38, 7, 39, 71, 103, 359, 135, 167, 199, 231, 487, 519, 551, 647, 679, 775, 807, 903, 935, 1014}
VX128_1_XOP_OK = {3, 67, 131, 195, 387, 451, 707, 963, 1027, 1091, 1283, 1347, 1539, 1603, 1795, 1859}


def check_safe(ops: list[Op]) -> None:
    for o in ops:
        w, prim = o.word, o.word >> 26
        ra, rb = (w >> 16) & 31, (w >> 11) & 31
        if o.cls & MEM:
            if prim == 31:
                ok = ((w >> 1) & 0x3FF) in MEM_XO10_OK and not (w & 1)
            else:
                ok = prim == 4 and (w & 0x7F3) in VX128_1_XOP_OK
            if not ok or ra != RA or rb != RB or not o.x360_only:
                raise SystemExit(f"{o.key}: not an allowed memory instruction on r6/r7 (0x{w:08x})")
            continue
        if prim not in REGISTER_PRIMARIES:
            raise SystemExit(f"{o.key}: primary opcode {prim} isn't a register-only group (0x{w:08x})")
        if prim == 31 and ((w >> 1) & 0x1FF) not in INT_XO9_OK and ((w >> 1) & 0x3FF) not in INT_XO10_OK:
            raise SystemExit(f"{o.key}: opcode 31 form 0x{w:08x} isn't on the register-only list")
        if prim == 4 and (w & 0xF) == 3:
            raise SystemExit(f"{o.key}: 0x{w:08x} decodes as a VMX128 load or store")
        if not o.x360_only and prim in (5, 6):
            raise SystemExit(f"{o.key}: VMX128 in the PS3 table")


def table(target: str) -> list[Op]:
    if target not in ("ps3", "x360"):
        raise ValueError("target must be ps3 or x360")
    return [o for o in OPS if target == "x360" or not o.x360_only]


def table_hash(ops: list[Op]) -> str:
    """Identifies the op table and the sweep generator's tables: both sides must match."""
    h = hashlib.sha256()
    for i, o in enumerate(ops):
        h.update(f"{i}:{o.key}:{o.word:08x}:{o.cls}{f':m{o.mem}' if o.mem else ''}\n".encode())
    h.update(repr((F32_EDGE, F64_EDGE, INT_EDGE, "sweep-v1")).encode())
    return h.hexdigest()[:16]


def check_unique(ops: list[Op]) -> None:
    keys, words = set(), {}
    for o in ops:
        if o.key in keys:
            raise SystemExit(f"duplicate key {o.key}")
        keys.add(o.key)
        if o.word in words:
            raise SystemExit(f"{o.key} and {words[o.word]} share word 0x{o.word:08x}")
        words[o.word] = o.key


def c_string(text: str, width: int = 100) -> str:
    """A C string literal (split over lines) holding `text` exactly."""
    out, cur = [], ""
    for ch in text:
        if ch == "\\":
            e = "\\\\"
        elif ch == '"':
            e = '\\"'
        elif ch == "\n":
            e = "\\n"
        elif ch == "?":
            e = "\\?"  # no trigraphs
        elif " " <= ch <= "~":
            e = ch
        else:
            raise ValueError(f"non-ASCII or control character {ch!r} in embedded text")
        cur += e
        if len(cur) >= width or ch == "\n":
            out.append(f'"{cur}"')
            cur = ""
    if cur or not out:
        out.append(f'"{cur}"')
    return "\n".join(out)


def ops_json(target: str) -> str:
    """The op list the web page reads from GET /ops-list: one entry per name,
    [name, cls, formula, imm_names, [allowed imm values]]."""
    import json
    groups: dict[str, list] = {}
    for o in table(target):
        e = groups.setdefault(o.name, [o.name, o.cls, o.formula, list(o.imm_names), []])
        if o.imm:
            e[4].append(list(o.imm) if len(o.imm) > 1 else o.imm[0])
    return json.dumps(list(groups.values()), separators=(",", ":"))


def gen_page_header(html: str) -> str:
    return ("/* Generated from oracle/page.html by the builder. Do not edit. */\n#pragma once\n"
            f"static const char oracle_page_html[] =\n{c_string(html)};\n")


def gen_header(target: str) -> str:
    ops = table(target)
    check_unique(ops)
    check_safe(ops)
    th = table_hash(ops)
    lines = [
        f"/* Generated by oracle/ops_table.py for {target}. Do not edit. */",
        "#pragma once",
        '#include "oracle_common.h"',
        f'#define ORACLE_TARGET "{target}"',
        f'#define ORACLE_TABLE_HASH "{th}"',
        f"#define ORACLE_NUM_OPS {len(ops)}",
        "",
        *edge_tables_c(),
        "",
        "/* GET /ops-list: [name, cls, formula, imm names, allowed imm values] per name. */",
        f"static const char oracle_ops_json[] =\n{c_string(ops_json(target))};",
        "",
        "const oracle_op_t oracle_ops[ORACLE_NUM_OPS] = {",
    ]
    for o in ops:
        assert len(o.imm) <= 3, f"{o.key}: at most 3 immediates fit in oracle_op_t"
        imm = list(o.imm) + [0] * (3 - len(o.imm))
        lines.append(f'  {{"{o.name}", {len(o.imm)}, {{{imm[0]}, {imm[1]}, {imm[2]}}}, {o.cls}, 0x{o.word:08x}u, {o.mem}}},')
    lines += ["};", "", "/* Two words per op: the instruction, then blr. Compiled in; never written at run time. */",
              "#ifndef ORACLE_HOST_TEST", "__asm__(", '  ".section .text\\n"', '  ".p2align 4\\n"',
              '  ".globl oracle_snippets\\n"', '  "oracle_snippets:\\n"']
    for o in ops:
        lines.append(f'  ".long 0x{o.word:08x}, 0x{BLR:08x}\\n"  /* {o.key} */')
    lines += ['  ".previous\\n"', ");", "#endif", ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[0] == "gen":
        text = gen_header(argv[1])
        with open(argv[2], "w", encoding="utf-8") as f:
            f.write(text)
        ops = table(argv[1])
        print(f"{argv[2]}: {len(ops)} ops, hash {table_hash(ops)}")
        return 0
    if argv and argv[0] == "list":
        target = argv[1] if len(argv) > 1 else "x360"
        for i, o in enumerate(table(target)):
            print(f"{i:5d}  0x{o.word:08x}  {o.key:24s} {o.formula}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
