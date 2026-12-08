"""Tests for decomp_ppc.py (ppc_decode and compiler_idiom). No network, no compiler, no console needed.

Known-answer numbers below were read from clang 18 output (-O2; i686-pc-windows-msvc, powerpc-unknown-linux-gnu,
powerpc64-unknown-linux-gnu) and from the ReXGlue SDK's rotate code generator evaluated in C; only the numbers are
kept here. Run from the project folder:  python -m unittest discover -s tests -p test_decomp_ppc.py
"""
import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from garlic_queue import decomp_ppc as d  # noqa: E402


def ppc(**args):
    return d.call("ppc_decode", args)


def idiom(**args):
    return d.call("compiler_idiom", args)


# ------------------------------------------------------------------ an independent model, bit by bit
def ref_mask(mb, me, width):
    """MASK(mb, me) written straight from the architecture book's words: bits mb..me set, wrapping around."""
    bits_set = set()
    i = mb
    while True:
        bits_set.add(i)
        if i == me:
            break
        i = (i + 1) % width
    return sum(1 << (width - 1 - b) for b in bits_set)


def ref_rotate(op, sh, mb, me, rs, ra=0):
    """The whole 64-bit rA, by the book: rlw* rotate the low word doubled (ROTL32 = ROTL64(x || x))."""
    if op.startswith("rlw"):
        low = rs & 0xFFFFFFFF
        doubled = (low << 32) | low
        rotated = ((doubled << sh) | (doubled >> (64 - sh))) & (2 ** 64 - 1) if sh else doubled
        mask = ref_mask(mb + 32, me + 32, 64)
    else:
        rotated = ((rs << sh) | (rs >> (64 - sh))) & (2 ** 64 - 1) if sh else rs
        mask = ref_mask(mb, me, 64)
    result = rotated & mask
    if op in ("rlwimi", "rldimi"):
        result |= ra & ~mask & (2 ** 64 - 1)
    return result


def eval_c(expr, width, **variables):
    """Evaluate one of the tool's C expressions in Python, with C's unsigned wrap at the end."""
    ones = (1 << width) - 1

    def rotl32(x, n):
        return d.rotl(x, n, 32)

    def rotl64(x, n):
        return d.rotl(x, n, 64)

    names = {k: v & ones for k, v in variables.items()}
    names.update(rotl32=rotl32, rotl64=rotl64)
    return eval(expr.split(" = ", 1)[-1], {"__builtins__": {}}, names) & ones


class RotateTests(unittest.TestCase):
    def test_model_matches_the_book_on_random_fields(self):
        rng = random.Random(1)
        for _ in range(3000):
            rs, ra = rng.getrandbits(64), rng.getrandbits(64)
            sh, mb, me = rng.randrange(32), rng.randrange(32), rng.randrange(32)
            for op in ("rlwinm", "rlwimi"):
                self.assertEqual(d.rotate_value(op, sh, mb, me, rs, ra)[1], ref_rotate(op, sh, mb, me, rs, ra))
            sh, mb, me = rng.randrange(64), rng.randrange(64), rng.randrange(64)
            for op, fields in (("rldicl", (sh, mb, 63)), ("rldicr", (sh, 0, me)), ("rldic", (sh, mb, 63 - sh)),
                               ("rldimi", (sh, mb, 63 - sh))):
                self.assertEqual(d.rotate_value(op, *fields, rs, ra)[1], ref_rotate(op, *fields, rs, ra), op)

    def test_sdk_code_generator_vectors(self):
        # (op, sh, mb, me, rS, rA) -> the 64-bit rA that the SDK's emitted C computes (logical.cpp + compute_mask).
        rs, ra = 0xdc1b77ae0bf34dad, 0x64f0eeb9026e6076
        vectors = [("rlwinm", 0, 31, 0, 0x0bf34dad00000001), ("rlwimi", 0, 31, 0, 0x0bf34dad026e6077),
                   ("rlwinm", 4, 24, 27, 0xd0), ("rlwimi", 4, 24, 27, 0x64f0eeb9026e60d6),
                   ("rlwinm", 5, 28, 2, 0x7e69b5a160000001), ("rlwimi", 5, 28, 2, 0x7e69b5a1626e6071),
                   ("rlwinm", 29, 27, 31, 0x15), ("rldicl", 32, 1, 63, 0x0bf34daddc1b77ae),
                   ("rldic", 34, 2, 29, 0x2fcd36b400000000), ("rldimi", 61, 3, 2, 0xbb836ef5c17e69b5),
                   ("rldicr", 61, 0, 3, 0xb000000000000000)]
        for op, sh, mb, me, want in vectors:
            self.assertEqual(d.rotate_value(op, sh, mb, me, rs, ra)[1], want, (op, sh, mb, me))

    def test_c_expression_equals_the_instruction(self):
        rng = random.Random(2)
        xs = [0, 0xFFFFFFFF, 0x80000001, 0x12345678]
        for sh in (0, 1, 3, 16, 29, 31):
            for mb in range(32):
                for me in range(32):
                    out = ppc(mode="rotate", op="rlwinm", sh=sh, mb=mb, me=me)
                    ins = ppc(mode="rotate", op="rlwimi", sh=sh, mb=mb, me=me)
                    for x in xs:
                        ra = rng.getrandbits(32)
                        self.assertEqual(eval_c(out["c"], 32, x=x), d.rotate_value("rlwinm", sh, mb, me, x)[0])
                        self.assertEqual(eval_c(ins["c"], 32, x=x, ra=ra),
                                         d.rotate_value("rlwimi", sh, mb, me, x, ra)[0], (sh, mb, me))
        for _ in range(400):
            sh, mb, x, ra = rng.randrange(64), rng.randrange(64), rng.getrandbits(64), rng.getrandbits(64)
            for op, fields in (("rldicl", {"mb": mb}), ("rldicr", {"me": mb}), ("rldic", {"mb": mb}),
                               ("rldimi", {"mb": mb})):
                out = ppc(mode="rotate", op=op, sh=sh, **fields)
                full = d._full_fields(op, sh, fields.get("mb", 0), fields.get("me", 0))
                self.assertEqual(eval_c(out["c"], 64, x=x, ra=ra), d.rotate_value(op, *full, x, ra)[1], (op, sh))

    def test_clang_examples(self):
        # (x >> 3) & 0x1F compiled to rlwinm 3,3,29,27,31; an insert to rlwimi 3,4,4,24,27; a rotate to rotlwi.
        out = ppc(mode="rotate", insn="rlwinm 3, 3, 29, 27, 31")
        self.assertEqual(out["c"], "r3 = (r3 >> 3) & 0x1f")
        self.assertEqual(out["simplified"], "extrwi r3,r3,5,24")
        out = ppc(mode="rotate", insn="rlwimi 3,4,4,24,27")
        self.assertEqual(out["c"], "r3 = (r3 & 0xffffff0f) | ((r4 & 0xf) << 4)")
        self.assertEqual(out["simplified"], "insrwi r3,r4,4,24")
        self.assertEqual(ppc(mode="rotate", op="rlwinm", sh=5, mb=0, me=31)["simplified"], "rotlwi rA,rS,5")
        self.assertEqual(ppc(mode="rotate", insn="rldicl 3,3,62,2")["c"], "r3 = r3 >> 2")      # srdi 2
        self.assertEqual(ppc(mode="rotate", insn="rldicl 4,3,1,63")["c"], "r4 = r3 >> 63")     # sign bit

    def test_extended_mnemonics_round_trip(self):
        for op, width, extra in (("rlwinm", 32, 3), ("rlwimi", 32, 3), ("rldicl", 64, 2), ("rldicr", 64, 2),
                                 ("rldic", 64, 2), ("rldimi", 64, 2)):
            for sh in range(width):
                for f in range(width):
                    for g in (range(width) if extra == 3 else (None,)):
                        if op.startswith("rlw"):
                            sh_, mb, me = sh, f, g
                        else:
                            sh_, mb, me = d._full_fields(op, sh, f, f)
                        simple = d.simplified_name(op, sh_, mb, me)
                        if not simple:
                            continue
                        base, _, expand = d.EXTENDED[simple[0]]
                        got = expand(*simple[1])
                        got = d._full_fields(base, *got)
                        self.assertEqual(d.ppc_mask(got[1], got[2], width), d.ppc_mask(mb, me, width), simple)
                        self.assertEqual(got[0] % width if d.ppc_mask(mb, me, width) else 0,
                                         sh_ % width if d.ppc_mask(mb, me, width) else 0, (op, sh_, mb, me, simple))

    def test_extended_input_and_values(self):
        out = ppc(mode="rotate", insn="srwi r3,r4,3", x=["0xF8", 1])
        self.assertEqual(out["c"], "r3 = r4 >> 3")
        self.assertEqual([r["result"] for r in out["results"]], ["0x0000001f", "0x00000000"])
        out = ppc(mode="rotate", insn="slwi. r5,r6,2")
        self.assertEqual(out["c"], "r5 = r6 << 2")
        self.assertIn("cr0", out["record"])
        # insrwi takes rS's rightmost n bits, inslwi its leftmost n bits (binutils powerpc_macros).
        out = ppc(mode="rotate", insn="insrwi r3,r4,8,16", x=0xAB, ra=0x11223344)
        self.assertEqual(out["results"][0]["result"], "0x1122ab44")
        out = ppc(mode="rotate", insn="inslwi r3,r4,8,16", x=[0xAB, 0xAB000000], ra=0x11223344)
        self.assertEqual([r["result"] for r in out["results"]], ["0x11220044", "0x1122ab44"])
        out = ppc(mode="rotate", insn="rlwnm r3,r4,r5,0,31", sh=37, x=1)       # rB = 37: rotates by 5
        self.assertEqual(out["results"][0]["result"], "0x00000020")
        self.assertEqual(out["simplified"], "rotlw r3,r4,r5")

    def test_wrap_mask_high_word(self):
        out = ppc(mode="rotate", op="rlwinm", sh=0, mb=31, me=0, x="0xFFFFFFFF")
        self.assertEqual(out["mask"], "0x80000001")
        self.assertEqual(out["results"][0]["result64"], "0xffffffff80000001")
        self.assertIn("copy of the rotated word", out["note64"])

    def test_bad_rotate_input(self):
        for args in ({"op": "rlwinm", "sh": 40, "mb": 0, "me": 31}, {"op": "rlwinm", "sh": 1},
                     {"insn": "addi r3,r4,1"}, {"insn": "rlwinm r3,r4,2"}, {"op": "nope"},
                     {"insn": "rlwinm r33,r4,1,2,3"}):
            with self.assertRaises(ValueError):
                ppc(mode="rotate", **args)


class LisPairTests(unittest.TestCase):
    def test_clang_pairs(self):
        # lis 3,-32255 + lwz 3,-32752(3) read 0x82008010; + stfs 1,-16(3) wrote 0x8200FFF0; ori pairs built
        # 0x82018000 and 0x7FFF8000; li 4,0 + addis 4,4,-32254 gave the jump table at 0x82020000.
        self.assertEqual(ppc(mode="lis_pair", hi=-32255, lo=-32752, op="lwz")["value"], "0x82008010")
        self.assertEqual(ppc(mode="lis_pair", hi=-32255, lo=-16, op="stfs")["c"], "*(float *)0x8200fff0")
        self.assertEqual(ppc(mode="lis_pair", hi=-32255, lo=32768, op="ori")["value"], "0x82018000")
        self.assertEqual(ppc(mode="lis_pair", hi=32767, lo=32768, op="ori")["value"], "0x7fff8000")
        self.assertEqual(ppc(mode="lis_pair", hi=-32254, lo=0)["value"], "0x82020000")
        self.assertEqual(ppc(mode="lis_pair", hi="0x8201", lo="0x8010")["value"], "0x82008010")  # hex halves

    def test_split_and_round_trip(self):
        out = ppc(mode="lis_pair", x="0x82008010")
        self.assertIn("lis rX,0x8201 (-32255) ; addi rX,rX,-32752", out["ha_l"])
        self.assertIn("lis rX,0x8200 (-32256) ; ori rX,rX,0x8010", out["h_l"])
        rng = random.Random(3)
        for value in [0, 0x7FFF8000, 0xFFFF8000, 0x8000, 0xFFFFFFFF] + [rng.getrandbits(32) for _ in range(300)]:
            ha = ((value + 0x8000) >> 16) & 0xFFFF
            self.assertEqual(ppc(mode="lis_pair", hi=ha, lo=value & 0xFFFF)["value"], f"0x{value:08x}")
            self.assertEqual(ppc(mode="lis_pair", hi=value >> 16, lo=value & 0xFFFF, op="ori")["value"],
                             f"0x{value:08x}")

    def test_sixty_four_bit_view_and_errors(self):
        self.assertIn("0xffffffff82008010", ppc(mode="lis_pair", hi=-32255, lo=-32752)["reg64"])
        with self.assertRaises(ValueError):
            ppc(mode="lis_pair", hi=0x10000, lo=0)
        with self.assertRaises(ValueError):
            ppc(mode="lis_pair", hi=1, lo=2, op="ld")              # DS-form needs a multiple of 4
        with self.assertRaises(ValueError):
            ppc(mode="lis_pair", hi=1)


class BranchTests(unittest.TestCase):
    def test_every_bo_class(self):
        # Power ISA 2.00 BO table (IBM AIX assembler reference, bc): each class, with a cr2.eq condition bit.
        cases = {0b00000: "decrement CTR, branch if CTR != 0 and cr2.eq is clear",
                 0b00010: "decrement CTR, branch if CTR == 0 and cr2.eq is clear",
                 0b00100: "branch if cr2.eq is clear",
                 0b01000: "decrement CTR, branch if CTR != 0 and cr2.eq is set",
                 0b01010: "decrement CTR, branch if CTR == 0 and cr2.eq is set",
                 0b01100: "branch if cr2.eq is set",
                 0b10000: "decrement CTR, branch if CTR != 0",
                 0b10010: "decrement CTR, branch if CTR == 0",
                 0b10100: "always"}
        names = {0b00000: "bdnzf", 0b00010: "bdzf", 0b00100: "bne", 0b01000: "bdnzt", 0b01010: "bdzt",
                 0b01100: "beq", 0b10000: "bdnz", 0b10010: "bdz", 0b10100: "b"}
        for bo, text in cases.items():
            out = ppc(mode="branch", bo=bo, bi=10, disp=8, pc="0x1000")
            self.assertEqual(out["condition"], text, bin(bo))
            self.assertEqual(out["mnemonic"].split()[0], names[bo], bin(bo))
            self.assertEqual(out["target"], "0x1008")

    def test_hints_match_llvm(self):
        # Words disassembled by llvm-mc (powerpc): bf+ 2 = bne+, bt- 0 = blt-, bc 24 = bdnz-, bc 25 = bdnz+.
        self.assertEqual(ppc(mode="branch", word="0x40e2000c")["mnemonic"].split()[0], "bne+")
        self.assertEqual(ppc(mode="branch", word="0x41c0000c")["mnemonic"].split()[0], "blt-")
        self.assertEqual(ppc(mode="branch", word="0x4302000c")["mnemonic"].split()[0], "bdnz-")
        self.assertEqual(ppc(mode="branch", word="0x4322000c")["mnemonic"].split()[0], "bdnz+")
        self.assertIn("likely taken", ppc(mode="branch", word="0x41e2000c")["hint"])
        self.assertIn("reserved", ppc(mode="branch", word="0x40a2000c")["hint"])    # at = 01

    def test_words(self):
        out = ppc(mode="branch", word="0x4182000c", pc="0x82000000")
        self.assertEqual((out["mnemonic"], out["target"]), ("beq 0x8200000c", "0x8200000c"))
        out = ppc(mode="branch", word="0x4200fff8", pc="0x82000010")
        self.assertEqual(out["mnemonic"], "bdnz 0x82000008")
        self.assertEqual(ppc(mode="branch", word="0x4e800020")["mnemonic"], "blr")
        out = ppc(mode="branch", word="0x4e800421")
        self.assertEqual((out["mnemonic"], out["target"]), ("bctrl", "CTR"))
        out = ppc(mode="branch", word="0x4bfffff1", pc="0x100")              # bl -16
        self.assertEqual((out["mnemonic"], out["target"]), ("bl 0xf0", "0xf0"))
        out = ppc(mode="branch", word="0x4d9a0020")                            # bclr 12,26: beqlr cr6
        self.assertEqual(out["mnemonic"], "beqlr cr6")
        out = ppc(mode="branch", bo=12, bi=0, disp=-8, aa=True)
        self.assertEqual(out["target"], "0xfffffff8")
        self.assertEqual(ppc(mode="branch", bo=12, bi=0, disp=16)["target"], "pc+0x10")
        self.assertIn("invalid", ppc(mode="branch", bo=16, bi=0, kind="bcctr"))
        with self.assertRaises(ValueError):
            ppc(mode="branch", word="0x38600001")                              # li r3,1
        with self.assertRaises(ValueError):
            ppc(mode="branch", bo=12)


class BitsTests(unittest.TestCase):
    def test_numbering(self):
        out = ppc(mode="bits", x="0x12345678", start=8, end=15)
        self.assertEqual((out["results"][0]["field"], out["c"], out["ppc"]), ("0x34", "(x >> 16) & 0xff",
                                                                              "extrwi rD,rS,8,8"))
        out = ppc(mode="bits", x="0x12345678", start=15, end=8, numbering="lsb")
        self.assertEqual(out["results"][0]["field"], "0x56")
        self.assertEqual(out["ibm_bits"], "16..23")
        out = ppc(mode="bits", x="0x8000000000000000", start=0, end=3, width=64)
        self.assertEqual((out["results"][0]["field"], out["results"][0]["as_signed"]), ("0x8", -8))
        with self.assertRaises(ValueError):
            ppc(mode="bits", start=5, end=2)
        with self.assertRaises(ValueError):
            ppc(mode="bits", start=0, end=40)


# (divisor, multiplier, shift, add, pre_shift) read from clang -O2: x86 mul/imul + shr/sar and PowerPC
# mulhwu/mulhw + srwi/srawi gave the same numbers for every one of these.
UNSIGNED_32 = [(3, 0xAAAAAAAB, 1, False, 0), (5, 0xCCCCCCCD, 2, False, 0), (6, 0xAAAAAAAB, 2, False, 0),
               (7, 0x24924925, 2, True, 0), (10, 0xCCCCCCCD, 3, False, 0), (12, 0xAAAAAAAB, 3, False, 0),
               (25, 0x51EB851F, 3, False, 0), (100, 0x51EB851F, 5, False, 0), (1000, 0x10624DD3, 6, False, 0),
               (641, 0x663D81, 0, False, 0), (14, 0x92492493, 2, False, 1), (28, 0x24924925, 0, False, 2),
               (60, 0x88888889, 5, False, 0), (19, 0xAF286BCB, 4, True, 0)]
SIGNED_32 = [(3, 0x55555556, 0, False), (5, 0x66666667, 1, False), (6, 0x2AAAAAAB, 0, False),
             (7, 0x92492493, 2, True), (10, 0x66666667, 2, False), (12, 0x2AAAAAAB, 1, False),
             (25, 0x51EB851F, 3, False), (100, 0x51EB851F, 5, False), (1000, 0x10624DD3, 6, False),
             (641, 0x663D81, 0, False), (-3, 0x55555555, 1, "sub"), (-7, 0x6DB6DB6D, 2, "sub"),
             (-5, 0x99999999, 1, False), (-6, 0xD5555555, 0, False)]
# powerpc64: mulhdu/mulhd with sradi/srdi (constants rebuilt from their lis/ori/rldic/oris/ori sequences).
WIDE_64 = [(7, False, 0x2492492492492493, 2, True, 0), (10, False, 0xCCCCCCCCCCCCCCCD, 3, False, 0),
           (1000, False, 0x20C49BA5E353F7CF, 4, False, 3), (7, True, 0x4924924924924925, 1, False, 0),
           (10, True, 0x6666666666666667, 2, False, 0), (-3, True, 0x5555555555555555, 1, "sub", 0)]


class MagicDivTests(unittest.TestCase):
    def test_decode_clang_vectors(self):
        for divisor, mult, shift, add, pre in UNSIGNED_32:
            out = idiom(mode="magic_div", multiplier=hex(mult), shift=shift, add=add, pre_shift=pre)
            self.assertEqual((out["divisor"], out["exact"]), (divisor, True), divisor)
            self.assertIn("all match", out["sampled"])
        for divisor, mult, shift, add in SIGNED_32:
            out = idiom(mode="magic_div", multiplier=hex(mult), shift=shift, add=add, signed=True, arch="x86")
            self.assertEqual((out["divisor"], out["exact"]), (divisor, True), divisor)
        for divisor, signed, mult, shift, add, pre in WIDE_64:
            out = idiom(mode="magic_div", multiplier=hex(mult), shift=shift, add=add, signed=signed,
                        pre_shift=pre, width=64)
            self.assertEqual((out["divisor"], out["exact"]), (divisor, True), divisor)

    def test_reverse_reproduces_clang(self):
        for divisor, mult, shift, add, pre in UNSIGNED_32:
            out = idiom(mode="magic_div", divisor=divisor)
            self.assertEqual((int(out["multiplier"], 16), out["shift"], out["add"], out["pre_shift"]),
                             (mult, shift, add, pre), divisor)
        for divisor, mult, shift, add in SIGNED_32:
            out = idiom(mode="magic_div", divisor=divisor, signed=True)
            self.assertEqual((int(out["multiplier"], 16), out["shift"], out["add"]), (mult, shift, add), divisor)
        for divisor, signed, mult, shift, add, pre in WIDE_64:
            out = idiom(mode="magic_div", divisor=divisor, signed=signed, width=64)
            self.assertEqual((int(out["multiplier"], 16), out["shift"], out["add"], out["pre_shift"]),
                             (mult, shift, add, pre), divisor)
        self.assertEqual(idiom(mode="magic_div", divisor=8)["idiom"], "x >> 3")

    def test_proof_agrees_with_every_input_at_small_widths(self):
        # The two-worst-case proof against trying every input, for every multiplier at width 6 (and a sample
        # at width 8), both signs, with and without the add fixup.
        for width, multipliers in ((6, range(1, 64)), (8, random.Random(4).sample(range(1, 256), 60))):
            ones, half = (1 << width) - 1, 1 << (width - 1)
            for m_raw in multipliers:
                for shift in range(width):
                    for signed in (False, True):
                        for add in (False, True):
                            if signed:
                                m = d._signed(m_raw, width) + ((1 << width) if add else 0)
                                if abs(m) >= 1 << width:
                                    continue
                                k, xs = width + shift, range(-half, half)
                            else:
                                m, k, xs = m_raw + ((1 << width) if add else 0), width + shift + add, range(ones + 1)
                            est = (1 << k) // abs(m)
                            for c in (est, est + 1):
                                if c < 1:
                                    continue
                                div = c if m > 0 else -c
                                miss, _ = d._proof(m, div, k, signed, width, 0)
                                truth = all(self._math_q(m, k, x, signed) == d._true_quotient(x, div) for x in xs)
                                self.assertEqual(miss is None, truth, (width, m_raw, shift, signed, add, div))
                                if miss is not None:
                                    self.assertNotEqual(self._math_q(m, k, miss, signed),
                                                        d._true_quotient(miss, div))

    @staticmethod
    def _math_q(m, k, x, signed):
        q = (m * x) >> k
        return q + 1 if signed and q < 0 else q

    def test_emulation_equals_the_math(self):
        rng = random.Random(5)
        for divisor, mult, shift, add in SIGNED_32:
            m = d._signed(mult, 32) + ((1 << 32) if add is True else -(1 << 32) if add == "sub" else 0)
            for _ in range(300):
                raw = rng.getrandbits(32)
                x = d._signed(raw, 32)
                self.assertEqual(d.emulate_division(raw, mult, shift, True, add, 0, 32),
                                 self._math_q(m, 32 + shift, x, True))

    def test_not_exact_and_errors(self):
        out = idiom(mode="magic_div", multiplier="0xAAAAAAAA", shift=1)       # one short of 3's multiplier
        self.assertFalse(out["exact"])
        self.assertEqual(out["divisor"], 3)
        self.assertIn("fails at x", out["proof"])
        self.assertTrue(idiom(mode="magic_div", multiplier="-1840700269", shift=2, add=True, signed=True)["exact"])
        self.assertEqual(idiom(mode="magic_div", multiplier="24924925h", shift=2, add=True)["divisor"], 7)
        for args in ({"multiplier": "0x1ffffffff"}, {"multiplier": 0}, {}, {"divisor": 0},
                     {"multiplier": 3, "add": "sub"}, {"multiplier": 3, "width": 16}):
            with self.assertRaises(ValueError):
                idiom(mode="magic_div", **args)


# Read from a linked powerpc binary (clang -O2, ld.lld): a 10-entry table for cases 3..12 at 0x82020000.
ABS_TABLE = ["0x82010030", "0x82010038", "0x82010050", "0x82010060", "0x82010058", "0x82010040", "0x82010038",
             "0x82010048", "0x82010064", "0x82010030"]
REL_TABLE = "ffff0048 ffff0050 ffff0068 ffff0078 ffff0070 ffff0058 ffff0050 ffff0060 ffff007c ffff0048"


class JumpTableTests(unittest.TestCase):
    def test_absolute_table(self):
        out = idiom(mode="jumptable", entries=ABS_TABLE, first_case=3, default="0x82010060")
        self.assertEqual(out["cases"], "3..12")
        groups = {g["target"]: g["cases"] for g in out["targets"]}
        self.assertEqual(groups["0x82010030"], "3, 12")
        self.assertEqual(groups["0x82010038"], "4, 9")
        self.assertEqual(out["default_cases"], "6")
        self.assertEqual(out["by_case"][0], "3: 0x82010030")

    def test_relative_table_from_a_hex_dump(self):
        out = idiom(mode="jumptable", bytes=REL_TABLE, kind="rel32", base="0x82020000", first_case=3)
        self.assertEqual(out["by_case"][0], "3: 0x82010048")
        self.assertEqual(out["by_case"][9], "12: 0x82010048")
        self.assertEqual(out["distinct_targets"], 8)

    def test_scaled_bytes_and_index_table(self):
        out = idiom(mode="jumptable", entries=[0, 3, 1], kind="rel8", scale=4, anchor="0x82001000")
        self.assertEqual(out["by_case"], ["0: 0x82001000", "1: 0x8200100c", "2: 0x82001004"])
        out = idiom(mode="jumptable", entries="0x401000 0x401020", index=[1, 0, 0, 1], first_case=1)
        self.assertEqual({g["target"]: g["cases"] for g in out["targets"]},
                         {"0x00401000": "2-3", "0x00401020": "1, 4"})
        out = idiom(mode="jumptable", bytes="0010 2000", kind="rel16", base=0x1000, endian="little")
        self.assertEqual(out["by_case"], ["0: 0x00002000", "1: 0x00001020"])
        self.assertIn("not 4-byte aligned", idiom(mode="jumptable", entries=[0x401001])["note"])
        for args in ({}, {"entries": [1], "kind": "rel32"}, {"bytes": "123"}, {"entries": [1], "index": [3]},
                     {"entries": [1], "kind": "jmp"}):
            with self.assertRaises(ValueError):
                idiom(mode="jumptable", **args)


class InterfaceTests(unittest.TestCase):
    def test_schemas_are_small_and_well_formed(self):
        allowed = {"xbox", "x360", "ps3"}
        self.assertEqual([t["name"] for t in d.TOOLS], ["ppc_decode", "compiler_idiom"])
        for tool in d.TOOLS:
            self.assertLessEqual(len(json.dumps(tool)), 800, tool["name"])
            self.assertLessEqual(len(tool["description"]), 300, tool["name"])
            self.assertTrue(set(tool["targets"]) <= allowed and tool["targets"])
            self.assertEqual(tool["inputSchema"]["required"], ["mode"])
            for mode in tool["inputSchema"]["properties"]["mode"]["enum"]:
                self.assertIn(mode, tool["description"])

    def test_call_errors_and_json(self):
        with self.assertRaises(ValueError):
            d.call("nope", {})
        with self.assertRaises(ValueError):
            d.call("ppc_decode", {"mode": "fly"})
        with self.assertRaises(ValueError):
            d.call("ppc_decode", ["not", "an", "object"])
        with self.assertRaises(ValueError):
            d.call("ppc_decode", {"mode": "rotate", "op": "rlwinm", "sh": "ten", "mb": 0, "me": 31})
        out = d.call("compiler_idiom", {"mode": "magic_div", "multiplier": "0x55555556", "signed": True})
        self.assertEqual(json.loads(d.to_json(out))["divisor"], 3)


if __name__ == "__main__":
    unittest.main()
