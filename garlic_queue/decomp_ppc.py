"""Decompiling helpers for console code, offered to agent apps as MCP tools (wired in mcp_server.py).

ppc_decode      PowerPC (Xbox 360, PS3): rotate-and-mask instructions as plain C, lis pairs as one value, branch
                BO/BI fields in words, and IBM-numbered bit fields.
compiler_idiom  the multiply-high division idiom back to its divisor, with a proof that it is exact for every input
                and a sampled check; the reverse (divisor -> the numbers compilers emit); and switch jump tables.

Pure Python: nothing leaves this PC. Results are small dicts (one line of JSON), because small local models call
these too. The interface is TOOLS (MCP schemas; "targets" says which consoles each tool is for) and call(name, args).

Sources (facts were re-derived and checked here, not copied):
- PowerPC rotate semantics (ROTL32 = the low word duplicated into both halves, MASK(mb, me) wrapping when mb > me):
  Power ISA Book I, "Fixed-Point Rotate and Shift Instructions"; checked against the ReXGlue SDK's code generator
  (src/codegen/builders/logical.cpp, compute_mask in helpers.h) on random inputs for every SH/MB/ME.
- Rotate extended mnemonics (slwi, extrwi, inslwi, sldi, ...): Power ISA Book I appendix "Assembler Extended
  Mnemonics"; the same expansions are GNU binutils' powerpc_macros table.
- BO encodings and the "at" hint bits: IBM AIX assembler reference, bc instruction
  (https://www.ibm.com/docs/en/aix/7.3?topic=set-bc-branch-conditional-instruction), confirmed the pre-2.00 (y bit)
  and 2.00 (a, t bits) tables and the AA/LK target rules.
- Division by constants: Granlund and Montgomery, "Division by Invariant Integers using Multiplication" (1994), and
  Hacker's Delight chapter 10; the exactness test below is our own derivation (written out in _floor_misses).
  Multiplier/shift known answers come from clang 18 output (i686-pc-windows-msvc, powerpc and powerpc64 linux).
"""
import json
import random
import re

def to_json(result):
    """One short line for a tool's answer."""
    return json.dumps(result, separators=(", ", ": "))


# =========================================================================== shared parsing
def _int(value, name, low=None, high=None):
    """An integer from an int or text: decimal, 0x hex, or hex with an h suffix (as IDA prints, e.g. 24924925h)."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} is a number: decimal or 0x hex")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    else:
        text = str(value).strip().lower().replace("_", "")
        negative = text.startswith("-")
        body = text[1:] if negative else text
        try:
            if body.endswith("h") and re.fullmatch(r"[0-9a-f]+h", body):
                number = int(body[:-1], 16)
            else:
                number = int(body, 0) if not re.fullmatch(r"0+\d+", body) else int(body, 10)
        except ValueError:
            raise ValueError(f"{name} is a number: decimal or 0x hex (got {value!r})") from None
        number = -number if negative else number
    if low is not None and number < low or high is not None and number > high:
        raise ValueError(f"{name} must be {low}..{high} (got {number})")
    return number


def _flag(value, name):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off", "", "none"):
        return False
    raise ValueError(f"{name} is true or false")


def _numbers(value, name):
    """A list of integers from a number, a list, or text separated by commas or spaces."""
    if isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, str):
        items = [part for part in re.split(r"[\s,;]+", value.strip()) if part]
    else:
        items = [value]
    if not items:
        raise ValueError(f"{name} is empty")
    return [_int(item, name) for item in items]


def _hex(value, bits=None):
    return f"0x{value:0{bits // 4}x}" if bits else f"0x{value:x}"


def _signed(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


# =========================================================================== ppc_decode: rotate
def ppc_mask(mb, me, width):
    """MASK(mb, me) with IBM bit numbering (bit 0 = most significant); wraps around when mb > me."""
    ones = (1 << width) - 1
    if mb <= me:
        return (ones >> mb) ^ (ones >> (me + 1))
    if mb == me + 1:
        return ones
    return ones ^ ppc_mask(me + 1, mb - 1, width)


def rotl(value, n, width):
    n %= width
    value &= (1 << width) - 1
    return ((value << n) | (value >> (width - n))) & ((1 << width) - 1) if n else value


# op: (width, kind, fields) where kind is "and" (rotate then AND), "insert" (rlwimi-style), "reg" (shift from rB);
# fields are the immediate operands after rA, rS in assembler order.
ROTATE_OPS = {
    "rlwinm": (32, "and", ("sh", "mb", "me")), "rlwimi": (32, "insert", ("sh", "mb", "me")),
    "rlwnm": (32, "reg", ("rb", "mb", "me")),
    "rldicl": (64, "and", ("sh", "mb")), "rldicr": (64, "and", ("sh", "me")), "rldic": (64, "and", ("sh", "mb")),
    "rldimi": (64, "insert", ("sh", "mb")), "rldcl": (64, "reg", ("rb", "mb")), "rldcr": (64, "reg", ("rb", "me")),
}

# Extended mnemonics -> (base op, function of their operands giving (sh, mb, me)). Power ISA Book I appendix,
# the same as binutils' powerpc_macros. Register-shift forms take rB instead of sh.
EXTENDED = {
    "rotlwi": ("rlwinm", 1, lambda n: (n, 0, 31)), "rotrwi": ("rlwinm", 1, lambda n: ((32 - n) % 32, 0, 31)),
    "slwi": ("rlwinm", 1, lambda n: (n, 0, 31 - n)), "srwi": ("rlwinm", 1, lambda n: ((32 - n) % 32, n, 31)),
    "clrlwi": ("rlwinm", 1, lambda n: (0, n, 31)), "clrrwi": ("rlwinm", 1, lambda n: (0, 0, 31 - n)),
    "extlwi": ("rlwinm", 2, lambda n, b: (b, 0, n - 1)),
    "extrwi": ("rlwinm", 2, lambda n, b: ((b + n) % 32, 32 - n, 31)),
    "clrlslwi": ("rlwinm", 2, lambda b, n: (n, b - n, 31 - n)),
    "inslwi": ("rlwimi", 2, lambda n, b: ((32 - b) % 32, b, b + n - 1)),
    "insrwi": ("rlwimi", 2, lambda n, b: ((32 - b - n) % 32, b, b + n - 1)),
    "rotlw": ("rlwnm", 0, lambda: (None, 0, 31)),
    "rotldi": ("rldicl", 1, lambda n: (n, 0, 63)), "rotrdi": ("rldicl", 1, lambda n: ((64 - n) % 64, 0, 63)),
    "sldi": ("rldicr", 1, lambda n: (n, 0, 63 - n)), "srdi": ("rldicl", 1, lambda n: ((64 - n) % 64, n, 63)),
    "clrldi": ("rldicl", 1, lambda n: (0, n, 63)), "clrrdi": ("rldicr", 1, lambda n: (0, 0, 63 - n)),
    "extldi": ("rldicr", 2, lambda n, b: (b, 0, n - 1)),
    "extrdi": ("rldicl", 2, lambda n, b: ((b + n) % 64, 64 - n, 63)),
    "insrdi": ("rldimi", 2, lambda n, b: ((64 - b - n) % 64, b, 63 - (64 - b - n) % 64)),
    "clrlsldi": ("rldic", 2, lambda b, n: (n, b - n, 63 - n)),
    "rotld": ("rldcl", 0, lambda: (None, 0, 63)),
}


def _full_fields(op, sh, mb, me):
    """(sh, mb, me) with the field an rld* form doesn't encode filled in from the architecture's definition."""
    if op in ("rldicl", "rldcl"):
        me = 63
    elif op in ("rldicr", "rldcr"):
        mb = 0
    elif op in ("rldic", "rldimi"):
        me = 63 - sh                                # MASK(mb, 63 - sh)
    return sh, mb, me


def simplified_name(op, sh, mb, me):
    """The extended mnemonic and its operands, or None. Checked in the order disassemblers prefer."""
    if op == "rlwinm":
        if mb == 0 and me == 31:
            return "rotlwi", [sh]
        if sh == 0 and me == 31:
            return "clrlwi", [mb]
        if sh == 0 and mb == 0:
            return "clrrwi", [31 - me]
        if me == 31 and mb > 0 and sh == 32 - mb:
            return "srwi", [mb]
        if mb == 0 and me == 31 - sh:
            return "slwi", [sh]
        if me == 31 and sh >= 32 - mb:
            return "extrwi", [32 - mb, sh - (32 - mb)]
        if mb == 0:
            return "extlwi", [me + 1, sh]
        if mb <= me and sh == 31 - me and mb + sh <= 31:
            return "clrlslwi", [mb + sh, sh]
    elif op == "rlwimi" and mb <= me:
        n = me - mb + 1
        if sh == (32 - mb) % 32:
            return "inslwi", [n, mb]
        if sh == (32 - mb - n) % 32:
            return "insrwi", [n, mb]
    elif op == "rlwnm" and mb == 0 and me == 31:
        return "rotlw", []
    elif op == "rldicl":
        if mb == 0:
            return "rotldi", [sh]
        if sh == 0:
            return "clrldi", [mb]
        if sh == 64 - mb:
            return "srdi", [mb]
        if sh >= 64 - mb:
            return "extrdi", [64 - mb, sh - (64 - mb)]
    elif op == "rldicr":
        if me == 63:
            return "rotldi", [sh]
        if sh == 0:
            return "clrrdi", [63 - me]
        if me == 63 - sh:
            return "sldi", [sh]
        return "extldi", [me + 1, sh]
    elif op == "rldic":
        if sh == 0:
            return "clrldi", [mb]
        if mb + sh <= 63:
            return "clrlsldi", [mb + sh, sh]
    elif op == "rldimi" and sh + mb <= 64:
        n = 64 - sh - mb if sh else 64 - mb
        if n > 0:
            return "insrdi", [n, mb]
    elif op == "rldcl" and mb == 0:
        return "rotld", []
    return None


def _shift_mask_c(src, n, mask, width):
    """rotl(src, n) & mask as plain shifts and masks when the mask keeps bits from one side of the rotate only."""
    ones = (1 << width) - 1
    n %= width
    if n == 0:
        return src if mask == ones else f"{src} & {_hex(mask)}"
    high, low = (ones << n) & ones, (1 << n) - 1      # bits filled by src << n, and by src >> (width - n)
    if mask & ~high == 0:
        return f"{src} << {n}" if mask == high else f"({src} & {_hex(mask >> n)}) << {n}"
    if mask & ~low == 0:
        right = width - n
        return f"{src} >> {right}" if mask == low else f"({src} >> {right}) & {_hex(mask)}"
    rotated = f"rotl{width}({src}, {n})"
    return rotated if mask == ones else f"{rotated} & {_hex(mask)}"


def rotate_value(op, sh, mb, me, x, ra=0):
    """(low 32 bits, whole 64-bit register) after the instruction, by the architecture's definition."""
    width, kind, _ = ROTATE_OPS[op]
    ones64 = (1 << 64) - 1
    if width == 32:
        word = rotl(x & 0xFFFFFFFF, sh % 32, 32)
        rotated = (word << 32) | word                 # ROTL32: the low word in both halves, rotated
        mask = ppc_mask(mb + 32, me + 32, 64)
    else:
        rotated = rotl(x, sh % 64, 64)
        mask = ppc_mask(mb, me, 64)
    result = rotated & mask
    if kind == "insert":
        result |= ra & ~mask & ones64
    return result & 0xFFFFFFFF, result


def _parse_insn(text):
    """'rlwinm r3,r4,2,0,29' or an extended form -> (op, record, rA, rS, rB or None, sh, mb, me)."""
    m = re.fullmatch(r"\s*([a-z]+)(\.?)\s+(.+?)\s*", str(text).lower())
    if not m:
        raise ValueError("insn is one instruction, such as 'rlwinm r3,r4,2,0,29' or 'srwi r3,r4,3'")
    name, record, operands = m.group(1), m.group(2) == ".", [p.strip() for p in m.group(3).split(",")]

    def reg(token):
        t = token.lstrip("%")
        t = t[1:] if t.startswith("r") else t
        if not t.isdigit() or int(t) > 31:
            raise ValueError(f"{token!r} isn't a general register (r0..r31)")
        return f"r{int(t)}"

    if name in ROTATE_OPS:
        _, _, fields = ROTATE_OPS[name]
        if len(operands) != 2 + len(fields):
            raise ValueError(f"{name} takes rA, rS, " + ", ".join(fields))
        values, rb = {"sh": None, "mb": 0, "me": 63}, None
        for field, token in zip(fields, operands[2:]):
            if field == "rb":
                rb = reg(token)
            else:
                values[field] = _int(token, field)
        return name, record, reg(operands[0]), reg(operands[1]), rb, values["sh"], values["mb"], values["me"]
    if name in EXTENDED:
        base, count, expand = EXTENDED[name]
        register_form = ROTATE_OPS[base][1] == "reg"
        want = 3 if register_form else 2 + count
        if len(operands) != want:
            raise ValueError(f"{name} takes {want} operands")
        rb = reg(operands[2]) if register_form else None
        numbers = [] if register_form else [_int(t, name) for t in operands[2:]]
        sh, mb, me = expand(*numbers)
        return base, record, reg(operands[0]), reg(operands[1]), rb, sh, mb, me
    raise ValueError(f"{name}: not a rotate instruction this helper knows (rlwinm rlwimi rlwnm rldicl rldicr rldic "
                     "rldimi rldcl rldcr, or an extended form such as slwi srwi extrwi inslwi clrlwi sldi srdi)")


def rotate(args):
    record, ra_name, rs_name, rb_name = False, None, None, None
    if args.get("insn"):
        op, record, ra_name, rs_name, rb_name, sh, mb, me = _parse_insn(args["insn"])
    else:
        op = str(args.get("op") or "").strip().lower()
        record = op.endswith(".")
        op = op.rstrip(".")
        if op not in ROTATE_OPS:
            raise ValueError("rotate needs insn text, or op: " + " ".join(ROTATE_OPS))
        width, kind, fields = ROTATE_OPS[op]
        sh = None if kind == "reg" and args.get("sh") in (None, "") else _int(args.get("sh", 0), "sh")
        mb = _int(args["mb"], "mb") if "mb" in fields and args.get("mb") not in (None, "") else 0
        me = _int(args["me"], "me") if "me" in fields and args.get("me") not in (None, "") else 0
        missing = [f for f in fields if f not in ("rb",) and args.get(f) in (None, "")]
        if missing:
            raise ValueError(f"{op} needs " + ", ".join(missing))
    width, kind, fields = ROTATE_OPS[op]
    top = width - 1
    if kind == "reg":                                 # the shift is rB's low 5 (6) bits; sh is rB's value if known
        sh = _int(args["sh"], "sh") & top if args.get("sh") not in (None, "") else None
    elif sh is None or not 0 <= sh <= top:
        raise ValueError(f"sh must be 0..{top}")
    sh, mb, me = _full_fields(op, sh if sh is not None else 0, mb, me)
    if not (0 <= mb <= top and 0 <= me <= top):
        raise ValueError(f"mb and me must be 0..{top}")
    if op in ("rldic", "rldimi") and sh > 63:
        raise ValueError("sh must be 0..63")

    src = rs_name or "x"
    dest = ra_name or "ra"
    mask = ppc_mask(mb, me, width)
    shift_known = kind != "reg" or args.get("sh") not in (None, "")
    if kind == "reg":
        n_name = rb_name or "n"
        inner = f"rotl{width}({src}, {n_name} & {top})" + ("" if mask == (1 << width) - 1 else f" & {_hex(mask)}")
    else:
        inner = _shift_mask_c(src, sh, mask, width)
    if kind == "insert":
        keep = ~mask & ((1 << width) - 1)
        expr = inner if not keep else f"({dest} & {_hex(keep)}) | ({inner})"
    else:
        expr = inner
    shown = {"sh": sh, "mb": mb, "me": me} if kind != "reg" else {"sh": n_name if not shift_known else sh,
                                                                  "mb": mb, "me": me}
    result = {"op": op + ("." if record else ""), "fields": " ".join(f"{k}={v}" for k, v in shown.items()),
              "mask": _hex(mask, width),
              "c": (f"{dest} = {expr}" if ra_name else expr),
              "types": f"uint{width}_t" + (" (rS's low word)" if width == 32 else "")}
    if "rotl" in expr:
        result["helper"] = f"rotl{width}(x, n) = (x << n) | (x >> ({width} - n)), n != 0"
    simple = simplified_name(op, sh, mb, me) if kind != "reg" else simplified_name(op, 0, mb, me)
    regs = [ra_name or "rA", rs_name or "rS"] + ([rb_name or "rB"] if kind == "reg" else [])
    result["simplified"] = (f"{simple[0]} " + ",".join(regs + [str(v) for v in simple[1]])) if simple else \
        f"none ({op} is the plainest form)"
    if width == 32:
        if mb > me:
            result["note64"] = "64-bit register: the high word is a copy of the rotated word (mask wraps, mb > me)"
        else:
            result["note64"] = "64-bit register: high word " + ("kept from rA" if kind == "insert" else "= 0")
    if record:
        result["record"] = ("also sets cr0 from the result vs 0: all 64 bits in 64-bit mode, the low word in "
                            "32-bit mode (they differ when bit 31 of the result is set)")
    if args.get("x") not in (None, "", []):
        if not shift_known:
            raise ValueError(f"{op} rotates by rB: give its value as sh to work out results")
        ra_value = _int(args.get("ra") or 0, "ra")
        rows = []
        for x in _numbers(args["x"], "x"):
            low, whole = rotate_value(op, sh, mb, me, x & ((1 << 64) - 1), ra_value & ((1 << 64) - 1))
            row = {"x": _hex(x & ((1 << 64) - 1)), "result": _hex(whole if width == 64 else low, width)}
            if width == 32 and whole != low:
                row["result64"] = _hex(whole, 64)
            rows.append(row)
        result["results"] = rows[:64]
    return result


# =========================================================================== ppc_decode: lis_pair
# The low instruction: (how the 16-bit immediate joins the high half, what it does with the address)
LO_OPS = {"addi": ("add", None), "la": ("add", None), "addic": ("add", None), "subi": ("sub", None),
          "ori": ("or", None), "xori": ("xor", None),
          "lbz": ("add", "loads u8"), "lhz": ("add", "loads u16"), "lha": ("add", "loads s16"),
          "lwz": ("add", "loads u32"), "lwa": ("add", "loads s32"), "ld": ("add", "loads u64"),
          "lfs": ("add", "loads a float"), "lfd": ("add", "loads a double"),
          "stb": ("add", "stores u8"), "sth": ("add", "stores u16"), "stw": ("add", "stores u32"),
          "std": ("add", "stores u64"), "stfs": ("add", "stores a float"), "stfd": ("add", "stores a double"),
          "lbzu": ("add", "loads u8, address kept in rA"), "lhzu": ("add", "loads u16, address kept in rA"),
          "lwzu": ("add", "loads u32, address kept in rA"), "stwu": ("add", "stores u32, address kept in rA"),
          "lfsu": ("add", "loads a float, address kept in rA"), "stfsu": ("add", "stores a float, address kept")}
C_ACCESS = {"loads u8": "uint8_t", "loads u16": "uint16_t", "loads s16": "int16_t", "loads u32": "uint32_t",
            "loads s32": "int32_t", "loads u64": "uint64_t", "loads a float": "float", "loads a double": "double",
            "stores u8": "uint8_t", "stores u16": "uint16_t", "stores u32": "uint32_t", "stores u64": "uint64_t",
            "stores a float": "float", "stores a double": "double"}


def _half(value, name):
    number = _int(value, name, -0x8000, 0xFFFF)
    return number & 0xFFFF


def lis_pair(args):
    full = args.get("x") if args.get("x") not in (None, "") else args.get("value")
    if full not in (None, "") and args.get("hi") in (None, ""):
        value = _int(full, "x", -(1 << 31), (1 << 32) - 1) & 0xFFFFFFFF
        low = value & 0xFFFF
        ha = ((value + 0x8000) >> 16) & 0xFFFF          # the high half that a signed low half adds back up to
        return {"value": _hex(value, 32),
                "ha_l": f"lis rX,{_hex(ha)} ({_signed(ha, 16)}) ; addi rX,rX,{_signed(low, 16)} "
                        f"(or lwz/stw/lfs ... {_signed(low, 16)}(rX))",
                "h_l": f"lis rX,{_hex(value >> 16)} ({_signed(value >> 16, 16)}) ; ori rX,rX,{_hex(low)}",
                "note": "@ha pairs with signed low halves (addi, loads, stores); @h pairs with ori"}
    if args.get("hi") in (None, "") or args.get("lo") in (None, ""):
        raise ValueError("lis_pair needs hi and lo (the two 16-bit immediates; op is the low instruction, default addi), or x (a full value to split)")
    hi, lo = _half(args["hi"], "hi"), _half(args["lo"], "lo")
    op = str(args.get("op") or "addi").strip().lower()
    if op not in LO_OPS:
        raise ValueError("op is the low instruction: " + " ".join(LO_OPS))
    how, access = LO_OPS[op]
    if op in ("lwa", "ld", "std") and lo & 3:
        raise ValueError(f"{op} is DS-form: its offset is a multiple of 4")
    base = _int(args.get("base") or 0, "base", -(1 << 63), (1 << 64) - 1)
    ones64 = (1 << 64) - 1
    high = (base + (_signed(hi, 16) << 16)) & ones64   # lis = addis rX,0,hi: sign-extended on a 64-bit core
    if how == "add":
        whole = (high + _signed(lo, 16)) & ones64
    elif how == "sub":
        whole = (high - _signed(lo, 16)) & ones64
    elif how == "or":
        whole = high | lo
    else:
        whole = high ^ lo
    value = whole & 0xFFFFFFFF
    result = {"value": _hex(value, 32), "signed": _signed(value, 32),
              "low_half": f"{'signed' if how in ('add', 'sub') else 'unsigned'} ({_signed(lo, 16) if how in ('add', 'sub') else lo})"}
    if whole != value:
        result["reg64"] = _hex(whole, 64) + " (64-bit core; addresses use the low word on the Xbox 360)"
    if access:
        result["access"] = f"{op} {access} at {_hex(value, 32)}"
        c_type = C_ACCESS.get(access.split(",")[0])
        if c_type:
            result["c"] = f"*({c_type} *){_hex(value, 32)}"
    return result


# =========================================================================== ppc_decode: branch
CR_BITS = ("lt", "gt", "eq", "so")
TRUE_NAMES = {"lt": "lt", "gt": "gt", "eq": "eq", "so": "so"}
FALSE_NAMES = {"lt": "ge", "gt": "le", "eq": "ne", "so": "ns"}
AT_HINTS = {0: "no hint", 1: "reserved (in pre-2.00 PowerPC: y=1, flip the default guess)",
            2: "likely not taken (-)", 3: "likely taken (+)"}


def _decode_word(word):
    """The branch fields of an instruction word."""
    primary = word >> 26
    if primary == 18:
        disp = _signed((word >> 2) & 0xFFFFFF, 24) << 2
        return {"kind": "b", "aa": (word >> 1) & 1, "lk": word & 1, "disp": disp}
    if primary == 16:
        return {"kind": "bc", "bo": (word >> 21) & 31, "bi": (word >> 16) & 31,
                "disp": _signed((word >> 2) & 0x3FFF, 14) << 2, "aa": (word >> 1) & 1, "lk": word & 1}
    if primary == 19:
        xo = (word >> 1) & 0x3FF
        kinds = {16: "bclr", 528: "bcctr", 560: "bctar"}
        if xo in kinds:
            return {"kind": kinds[xo], "bo": (word >> 21) & 31, "bi": (word >> 16) & 31, "bh": (word >> 11) & 3,
                    "lk": word & 1, "aa": 0, "disp": None}
    raise ValueError(f"{_hex(word, 32)} isn't a branch (b, bc, bclr or bcctr)")


def branch(args):
    if args.get("word") not in (None, ""):
        f = _decode_word(_int(args["word"], "word", 0, 0xFFFFFFFF))
    else:
        if args.get("bo") in (None, "") or args.get("bi") in (None, ""):
            raise ValueError("branch needs word (the instruction), or bo and bi")
        kind = str(args.get("kind") or "bc").lower()
        if kind not in ("bc", "bclr", "bcctr"):
            raise ValueError("kind is bc, bclr or bcctr")
        disp = _int(args["disp"], "disp", -0x8000, 0x7FFC) if args.get("disp") not in (None, "") else None
        if disp is not None and disp & 3:
            raise ValueError("disp is a byte displacement: a multiple of 4")
        f = {"kind": kind, "bo": _int(args["bo"], "bo", 0, 31), "bi": _int(args["bi"], "bi", 0, 31),
             "aa": int(_flag(args.get("aa", False), "aa")), "lk": int(_flag(args.get("lk", False), "lk")),
             "disp": disp if kind == "bc" else None}
    pc = _int(args["pc"], "pc", 0, (1 << 64) - 1) if args.get("pc") not in (None, "") else None
    kind = f["kind"]
    suffix = {"bclr": "lr", "bcctr": "ctr", "bctar": "tar"}.get(kind, "") + ("l" if f["lk"] else "") + \
        ("a" if f["aa"] else "")

    def target():
        if kind in ("bclr", "bcctr", "bctar"):
            return {"bclr": "LR", "bcctr": "CTR", "bctar": "TAR"}[kind]
        if f["disp"] is None:
            return None
        if f["aa"]:
            return _hex(f["disp"] & 0xFFFFFFFF, 32)
        if pc is not None:
            return _hex((pc + f["disp"]) & (0xFFFFFFFF if pc <= 0xFFFFFFFF else (1 << 64) - 1))
        return f"pc{'+' if f['disp'] >= 0 else '-'}{_hex(abs(f['disp']))}"

    where = target()
    result = {}
    if kind == "b":
        result.update(condition="always", mnemonic="b" + suffix + (f" {where}" if where else ""))
        if f["lk"]:
            result["link"] = "LR = address of the next instruction"
        result["target"] = where
        return result
    bo, bi = f["bo"], f["bi"]
    tests_cr, wants_set = not bo & 0x10, bool(bo & 0x08)
    decrements, wants_zero = not bo & 0x04, bool(bo & 0x02)
    field, bit = bi >> 2, CR_BITS[bi & 3]
    crbit = f"cr{field}.{bit}" + ("/un" if bit == "so" else "")
    parts = []
    if decrements:
        parts.append(f"decrement CTR, branch if CTR {'== 0' if wants_zero else '!= 0'}")
    if tests_cr:
        parts.append(("and " if decrements else "branch if ") + f"{crbit} is {'set' if wants_set else 'clear'}")
    condition = ", ".join(parts).replace(", and", " and") if parts else "always"
    # Hint bits (Power ISA 2.00+, used by the Xbox 360's Xenon and the PS3's Cell): "at" in BO's low bits.
    if tests_cr and not decrements:
        at = bo & 3
    elif decrements and not tests_cr:
        at = ((bo >> 2) & 2) | (bo & 1)
    else:
        at = None
    if tests_cr and decrements:
        hint = "none (z bit set: in pre-2.00 PowerPC a y hint)" if bo & 1 else "none"
    else:
        hint = AT_HINTS.get(at, "none") if at is not None else "none"
    sign = {2: "-", 3: "+"}.get(at, "") if at is not None else ""
    if not tests_cr and not decrements:
        name = {"bc": "b", "bclr": "blr", "bcctr": "bctr", "bctar": "btar"}[kind] + ("l" if f["lk"] else "")
        name += "a" if f["aa"] else ""
        operands = []
    elif tests_cr and not decrements:
        name = "b" + (TRUE_NAMES if wants_set else FALSE_NAMES)[bit] + suffix + sign
        operands = [f"cr{field}"] if field else []
    elif decrements and not tests_cr:
        name = ("bdz" if wants_zero else "bdnz") + suffix + sign
        operands = []
    else:
        name = ("bdz" if wants_zero else "bdnz") + ("t" if wants_set else "f") + suffix
        operands = [f"4*cr{field}+{bit}" if field else bit]
    if kind == "bc" and where:
        operands.append(where)
    result["condition"] = condition
    result["mnemonic"] = name + (" " + ",".join(operands) if operands else "")
    result["hint"] = hint
    result["target"] = where
    if f["lk"]:
        result["link"] = "LR = address of the next instruction"
    if kind == "bcctr" and decrements:
        result["invalid"] = "bcctr can't decrement CTR (BO bit 2 must be set): invalid form"
    if f.get("bh"):
        result["bh"] = {1: "not a subroutine return", 2: "reserved", 3: "target not predictable"}[f["bh"]]
    return result


# =========================================================================== ppc_decode: bits
def bits(args):
    width = _int(args.get("width") or 32, "width")
    if width not in (32, 64):
        raise ValueError("width is 32 or 64")
    if args.get("start") in (None, "") or args.get("end") in (None, ""):
        raise ValueError("bits needs start and end (inclusive bit numbers)")
    start, end = _int(args["start"], "start", 0, width - 1), _int(args["end"], "end", 0, width - 1)
    numbering = str(args.get("numbering") or "ibm").lower()
    if numbering == "ibm":
        if start > end:
            raise ValueError("IBM numbering: start <= end (bit 0 is the most significant)")
        low, high = width - 1 - end, width - 1 - start
    elif numbering == "lsb":
        low, high = min(start, end), max(start, end)
    else:
        raise ValueError("numbering is ibm (bit 0 = most significant) or lsb (bit 0 = least significant)")
    count = high - low + 1
    field_mask = (1 << count) - 1
    ibm_start, ibm_end = width - 1 - high, width - 1 - low
    c = f"(x >> {low}) & {_hex(field_mask)}" if low else f"x & {_hex(field_mask)}"
    result = {"lsb_bits": f"{low}..{high}", "ibm_bits": f"{ibm_start}..{ibm_end}", "width": count,
              "mask_in_place": _hex(field_mask << low, width), "c": c}
    if count == width:
        result["c"] = "x"
    if width == 32:
        result["ppc"] = f"extrwi rD,rS,{count},{ibm_start}" if count < 32 else "mr rD,rS"
    else:
        result["ppc"] = f"extrdi rD,rS,{count},{ibm_start}" if count < 64 else "mr rD,rS"
    if args.get("x") not in (None, "", []):
        rows = []
        for x in _numbers(args["x"], "x"):
            value = ((x & ((1 << width) - 1)) >> low) & field_mask
            row = {"x": _hex(x & ((1 << width) - 1)), "field": _hex(value), "decimal": value}
            if count > 1 and value >> (count - 1):
                row["as_signed"] = value - (1 << count)
            rows.append(row)
        result["results"] = rows[:64]
    return result


def ppc_decode(args):
    mode = str(args.get("mode") or "").lower()
    handlers = {"rotate": rotate, "lis_pair": lis_pair, "branch": branch, "bits": bits}
    if mode not in handlers:
        raise ValueError("mode is rotate, lis_pair, branch or bits")
    return handlers[mode](args)


# =========================================================================== compiler_idiom: magic_div
# The idiom: q = high half of (x * M), maybe x added back, shifted right, and (signed) 1 added when negative.
# Mathematically q = floor(m * x / 2^k) (+ 1 when that is negative), with m the "effective" multiplier:
#   unsigned:              m = M,            k = W + shift
#   unsigned, add fixup:   m = M + 2^W,      k = W + 1 + shift  ((x - t) >> 1) + t == floor((x + t) / 2)
#   signed:                m = M as signed,  k = W + shift      (+ 2^W with the add fixup, - 2^W with sub)
# Exactness is then a question about floor(m * y / 2^k) for y in a range, answered below without trying every y.

def _floor_misses(m, d, k, top):
    """A y in 0..top where floor(m*y / 2^k) != floor(y / d), or None if there is none. m, d > 0.

    Proof: write m*d = 2^k + e and y = q*d + r (0 <= r < d). Then m*y / 2^k = q + (r*2^k + y*e) / (d*2^k), so the
    floor is right exactly when 0 <= r*2^k + y*e < d*2^k. If e < 0, y = d already fails (m*d < 2^k gives 0, not 1).
    If e >= 0 the left side grows with y for a fixed r, and with r for the largest y of each r, so only two y can
    be worst: top itself, and the largest y <= top with r = d - 1. Checking those two decides every y."""
    e = m * d - (1 << k)
    if e < 0:
        if d <= top:
            return d
        return None if (m * top) >> k == 0 else top
    for y in (top, top - top % d - 1):
        if y >= 0 and (m * y) >> k != y // d:
            return y
    return None


def _ceil_misses(m, d, k, top):
    """A y in 1..top where ceil(m*y / 2^k) != floor(y / d) + 1, or None. m, d > 0.

    This is the negative side of signed division: floor(-m*y / 2^k) + 1 == -ceil(m*y / 2^k) + 1 must equal
    trunc(-y / d) == -floor(y / d). Same algebra: right exactly when 0 < r*2^k + y*e <= d*2^k; with e > 0 the
    lower bound always holds and the upper one is worst at the same two y as above."""
    if top < 1:
        return None
    e = m * d - (1 << k)
    if e <= 0:
        if d <= top:
            return d
        return None if m * top <= (1 << k) else top
    for y in (top, top - top % d - 1):
        if y >= 1 and -((-m * y) >> k) != y // d + 1:
            return y
    return None


def _true_quotient(x, d):
    q = abs(x) // abs(d)
    return -q if (x < 0) != (d < 0) else q


def emulate_division(x, multiplier, shift, signed, add, pre_shift, width):
    """The machine sequence with exact register semantics (mulhw/mulhwu or imul/mul edx, wrapping adds,
    srawi/sar, srwi/shr, and the srwi 31 sign fix). shift >= width: the whole product shifted (mulld, imul r64)."""
    ones = (1 << width) - 1
    if not signed:
        x = (x & ones) >> pre_shift
        if shift >= width:
            return ((x * multiplier) & ((1 << 2 * width) - 1)) >> shift
        t = (x * multiplier) >> width                                    # mulhwu / mul: high half
        if add:
            return ((((x - t) & ones) >> 1) + t & ones) >> shift
        return t >> shift
    x = _signed(x, width)
    m = _signed(multiplier, width)
    if shift >= width:
        q = _signed(x * m, 2 * width) >> shift
    else:
        t = (x * m) >> width                                             # mulhw / imul: floor of the high half
        if add is True:
            t = _signed(t + x, width)
        elif add == "sub":
            t = _signed(t - x, width)
        q = t >> shift                                                   # srawi / sar
    q = _signed(q, width)
    return _signed(q + ((q & ones) >> (width - 1)), width)               # srwi 31 + add: +1 when negative


def _add_mode(value):
    if isinstance(value, str) and value.strip().lower() == "sub":
        return "sub"
    return _flag(value, "add") if value not in (None, "") else False


def _proof(m, d, k, signed, width, pre_shift):
    """(None, text) when exact for every input, else (counterexample x, text)."""
    if not signed:
        top = (1 << (width - pre_shift)) - 1
        miss = _floor_misses(m, d, k, top)
        if miss is None:
            e = m * d - (1 << k)
            return None, (f"m*d = 2^{k} + {e}; floor(m*y/2^{k}) == y/{d} at the two worst y ({_hex(top)}, "
                          f"{_hex(top - top % d - 1)}), so at every y" + (f" (y = x >> {pre_shift})" if pre_shift
                                                                                 else ""))
        return miss << pre_shift, f"fails at x = {_hex(miss << pre_shift)}"
    half = 1 << (width - 1)
    am, ad = abs(m), abs(d)
    if m > 0:
        miss_pos, miss_neg = _floor_misses(am, ad, k, half - 1), _ceil_misses(am, ad, k, half)
    else:
        miss_pos, miss_neg = _ceil_misses(am, ad, k, half - 1), _floor_misses(am, ad, k, half)
    if miss_pos is None and miss_neg is None:
        e = am * ad - (1 << k)
        return None, (f"|m|*|d| = 2^{k} + {e}; the floor (x >= 0) and ceiling (x < 0) bounds hold at their worst "
                      f"x, so every {width}-bit x rounds toward zero like C")
    x = miss_pos if miss_pos is not None else -miss_neg
    return x, f"fails at x = {x}"


def _sample_inputs(d, width, signed, rng):
    ones = (1 << width) - 1
    values = set(range(0, 4097)) | {ones, ones - 1, 1 << (width - 1), (1 << (width - 1)) - 1}
    step = abs(d)
    for top in (ones, (1 << (width - 1)) - 1, 1 << (width - 1)):
        base = top - top % step
        values |= {(base + delta) & ones for delta in range(-3, 4)}
    if signed:
        values |= {(-v) & ones for v in range(1, 4097)}
    values |= {rng.getrandbits(width) for _ in range(20000)}
    return sorted({v & ones for v in values})


def _sampled(multiplier, shift, signed, add, pre_shift, width, d):
    rng = random.Random(width * 1000003 + abs(d))
    inputs = _sample_inputs(d, width, signed, rng)
    for raw in inputs:
        x = _signed(raw, width) if signed else raw
        got = emulate_division(raw, multiplier, shift, signed, add, pre_shift, width)
        if got != _true_quotient(x, d):
            return len(inputs), x, got
    return len(inputs), None, None


def _sequence(arch, signed, add, shift, pre_shift, width):
    if arch == "x86":
        reg = "edx" if width == 32 else "rdx"
        steps = [f"shr x,{pre_shift}"] if pre_shift else []
        steps += [f"mov eax,M; {'imul' if signed else 'mul'} x (t = {reg})"]
        if not signed and add:
            steps += ["sub x,t; shr x,1; add x,t", f"shr x,{shift}"]
        else:
            if add:
                steps.append(f"{'add' if add is True else 'sub'} t,x")
            if shift:
                steps.append(f"{'sar' if signed else 'shr'} t,{shift}")
            if signed:
                steps.append(f"mov eax,t; shr eax,{width - 1}; add t,eax")
        return "; ".join(steps)
    mul = ("mulhw" if signed else "mulhwu") if width == 32 else ("mulhd" if signed else "mulhdu")
    sra, srl = ("srawi", "srwi") if width == 32 else ("sradi", "srdi")
    steps = [f"{srl} x,x,{pre_shift}"] if pre_shift else []
    steps.append(f"{mul} t,x,M")
    if not signed and add:
        steps += ["subf u,t,x", f"{srl} u,u,1", "add u,u,t", f"{srl} q,u,{shift}"]
    else:
        if add:
            steps.append(f"{'add' if add is True else 'subf'} t,{'t,x' if add is True else 'x,t'}")
        if shift:
            steps.append(f"{sra if signed else srl} t,t,{shift}")
        if signed:
            steps.append(f"{srl} s,t,{width - 1}; add q,t,s")
    return "; ".join(steps)


def decode_division(multiplier, shift, signed, add, pre_shift, width, arch="ppc"):
    ones = (1 << width) - 1
    if not -(1 << (width - 1)) <= multiplier <= ones:
        raise ValueError(f"multiplier must fit in {width} bits (for a {width + 1}-bit one, give the low {width} "
                         "bits and add=true)")
    multiplier &= ones
    if multiplier == 0:
        raise ValueError("multiplier 0 divides nothing")
    if shift >= width:
        if add:
            raise ValueError("with a whole-product shift (shift >= width) there is no add fixup")
        m, k = (_signed(multiplier, width) if signed else multiplier), shift
    elif not signed:
        if add == "sub":
            raise ValueError("unsigned division has no sub fixup")
        m, k = (multiplier + (1 << width), width + 1 + shift) if add else (multiplier, width + shift)
    else:
        m = _signed(multiplier, width) + ((1 << width) if add is True else -(1 << width) if add == "sub" else 0)
        k = width + shift
    if pre_shift and signed:
        raise ValueError("pre_shift is for unsigned division")
    sign = -1 if m < 0 else 1
    estimate = (1 << k) // abs(m)
    candidates = [c for c in (estimate, estimate + 1, estimate - 1) if c >= 1]
    best, verdict = None, None
    for c in candidates:
        miss, text = _proof(m, sign * c, k, signed, width, pre_shift)
        if miss is None:
            best, verdict = c, text
            break
    exact = best is not None
    if not exact:                                    # nearest integer divisor, to say what it approximates
        best = min(candidates, key=lambda c: abs(c * abs(m) - (1 << k)))
        miss, verdict = _proof(m, sign * best, k, signed, width, pre_shift)
    divisor = sign * (best << pre_shift)
    count, bad_x, bad_q = _sampled(multiplier, shift, signed, add, pre_shift, width, divisor)
    c_type = f"{'int' if signed else 'uint'}{width}_t"
    result = {"divisor": divisor, "c": f"x / {divisor}", "type": c_type, "exact": exact and bad_x is None,
              "proof": verdict, "m_and_k": f"floor(x * {_hex(m) if m > 0 else '-' + _hex(-m)} / 2^{k})" +
              (" (+1 if negative)" if signed else "") + (f" on x >> {pre_shift}" if pre_shift else ""),
              "sampled": f"{count} inputs (edges, all small, random): " +
                         ("all match" if bad_x is None else f"x = {bad_x} gives {bad_q}, C gives "
                                                             f"{_true_quotient(bad_x, divisor)}"),
              "sequence": _sequence(arch, signed, add, shift, pre_shift, width) if shift < width else
              f"{width}x{width}->{2 * width}-bit multiply, then shift right {shift}",
              "mod": f"if q*{divisor} is then subtracted from x, that is x % {divisor} (C: the sign of x)"}
    if not exact:
        result["approximates"] = f"x / {(1 << k) / m:.9g} (rounded down), not x / {divisor} for every x"
    elif bad_x is not None:
        result["note"] = "the math is exact but this exact instruction sequence overflows; check the fixup"
    if signed and divisor < 0:
        result["note_gcc"] = "GCC may instead divide by the positive divisor and negate (q = (x >> 31) - t)"
    return result


def _unsigned_magic(d, width, leading_zeros=0):
    """(multiplier, add, shift) as LLVM picks them (Hacker's Delight's magicu): the smallest p >= width with
    2^p > nc * e, where nc is the largest dividend with nc % d == d - 1 and e = ceil(2^p/d)*d - 2^p."""
    all_ones = (1 << (width - leading_zeros)) - 1
    nc = all_ones - (all_ones + 1) % d
    for p in range(width, 2 * width + 1):
        m = ((1 << p) - 1) // d + 1
        if (1 << p) > nc * (m * d - (1 << p)):
            break
    add = m >= 1 << width
    return m & ((1 << width) - 1), add, p - width - (1 if add else 0)


def _signed_magic(d, width):
    """(multiplier, shift) as LLVM picks them (Hacker's Delight's magic, which also handles negative d)."""
    ad = abs(d)
    t = (1 << (width - 1)) + (1 if d < 0 else 0)
    anc = t - 1 - t % ad
    p = width - 1
    while True:
        p += 1
        q1, r1 = divmod(1 << p, anc)
        q2, r2 = divmod(1 << p, ad)
        delta = ad - r2
        if not (q1 < delta or (q1 == delta and r1 == 0)):
            break
    magic = q2 + 1
    return (-magic if d < 0 else magic) & ((1 << width) - 1), p - width


def magic_for_divisor(divisor, signed, width, arch="ppc"):
    ones = (1 << width) - 1
    if divisor == 0:
        raise ValueError("divisor can't be 0")
    if not signed and not 1 <= divisor <= ones:
        raise ValueError(f"an unsigned divisor is 1..{_hex(ones)}")
    if signed and not -(1 << (width - 1)) <= divisor < (1 << (width - 1)):
        raise ValueError(f"a signed divisor fits in {width} bits")
    ad = abs(divisor)
    if ad & (ad - 1) == 0:
        k = ad.bit_length() - 1
        if not signed:
            return {"divisor": divisor, "idiom": f"x >> {k}" if k else "x", "multiplier": None}
        text = (f"(x + ((x >> {width - 1}) >>> {width - k})) >> {k}" if k else "x") + \
            (" then negated" if divisor < 0 else "")
        return {"divisor": divisor, "idiom": text + " (>>> = logical shift)", "multiplier": None}
    pre_shift = 0
    if signed:
        multiplier, shift = _signed_magic(divisor, width)
        ms = _signed(multiplier, width)
        add = True if divisor > 0 and ms < 0 else "sub" if divisor < 0 and ms > 0 else False
    else:
        multiplier, add, shift = _unsigned_magic(divisor, width)
        if add and divisor % 2 == 0:                  # LLVM and GCC shift an even divisor's dividend first instead
            pre_shift = (divisor & -divisor).bit_length() - 1
            multiplier, add, shift = _unsigned_magic(divisor >> pre_shift, width, pre_shift)
    check = decode_division(multiplier, shift, signed, add, pre_shift, width, arch)
    return {"divisor": divisor, "multiplier": _hex(multiplier, width), "shift": shift, "add": add,
            "pre_shift": pre_shift, "sequence": check["sequence"], "exact": check["exact"],
            "source": "LLVM's choice (Hacker's Delight); GCC and MSVC usually emit the same numbers"}


def magic_div(args):
    width = _int(args.get("width") or 32, "width")
    if width not in (32, 64):
        raise ValueError("width is 32 or 64")
    signed = _flag(args.get("signed", False), "signed")
    arch = str(args.get("arch") or "ppc").lower()
    if arch not in ("ppc", "x86"):
        raise ValueError("arch is ppc or x86")
    if args.get("multiplier") in (None, ""):
        if args.get("divisor") in (None, ""):
            raise ValueError("magic_div needs multiplier and shift (to find the divisor), or divisor (to get them)")
        return magic_for_divisor(_int(args["divisor"], "divisor"), signed, width, arch)
    multiplier = _int(args["multiplier"], "multiplier")
    shift = _int(args.get("shift") or 0, "shift", 0, 2 * width - 1)
    pre_shift = _int(args.get("pre_shift") or 0, "pre_shift", 0, width - 1)
    return decode_division(multiplier, shift, signed, _add_mode(args.get("add")), pre_shift, width, arch)


# =========================================================================== compiler_idiom: jumptable
ENTRY_SIZE = {"abs32": 4, "rel32": 4, "rel16": 2, "rel8": 1}


def _case_ranges(cases):
    out, start, prev = [], None, None
    for c in cases:
        if start is None:
            start = prev = c
        elif c == prev + 1:
            prev = c
        else:
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = c
    if start is not None:
        out.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ", ".join(out)


def jumptable(args):
    kind = str(args.get("kind") or "abs32").lower()
    if kind not in ENTRY_SIZE:
        raise ValueError("kind is abs32, rel32, rel16 or rel8")
    size = ENTRY_SIZE[kind]
    if args.get("bytes") not in (None, ""):
        blob = re.sub(r"[\s,]", "", str(args["bytes"]).lower()).removeprefix("0x")
        if not re.fullmatch(r"[0-9a-f]*", blob) or len(blob) % (2 * size):
            raise ValueError(f"bytes is a hex dump whose length is a multiple of {size} bytes")
        endian = str(args.get("endian") or "big").lower()
        if endian not in ("big", "little"):
            raise ValueError("endian is big (Xbox 360, PS3) or little (Original Xbox)")
        read_as = endian if args.get("endian") not in (None, "") else \
            "big (the default, for the Xbox 360 and PS3; an Original Xbox table is little: pass endian=little)"
        raw = bytes.fromhex(blob)
        entries = [int.from_bytes(raw[i:i + size], endian) for i in range(0, len(raw), size)]
    elif args.get("entries") not in (None, "", []):
        read_as = None                                  # numbers, not memory: no byte order to pick
        entries = [e & ((1 << (8 * size)) - 1) for e in _numbers(args["entries"], "entries")]
    else:
        raise ValueError("jumptable needs entries (numbers) or bytes (a hex dump of the table)")
    if len(entries) > 4096:
        raise ValueError("at most 4096 entries")
    base = _int(args["base"], "base", 0, 0xFFFFFFFF) if args.get("base") not in (None, "") else None
    if kind == "abs32":
        targets = list(entries)
    else:
        if base is None and args.get("anchor") in (None, ""):
            raise ValueError(f"{kind} entries are offsets: give base (the table's address) or anchor")
        anchor = _int(args["anchor"], "anchor", 0, 0xFFFFFFFF) if args.get("anchor") not in (None, "") else base
        signed_default = kind == "rel32"
        is_signed = _flag(args["signed"], "signed") if args.get("signed") not in (None, "") else signed_default
        scale = _int(args.get("scale") or 1, "scale", 1, 64)
        targets = [(anchor + scale * (_signed(e, 8 * size) if is_signed else e)) & 0xFFFFFFFF for e in entries]
    first = _int(args.get("first_case") or 0, "first_case")
    if args.get("index") not in (None, "", []):
        index = _numbers(args["index"], "index")
        bad = [i for i in index if not 0 <= i < len(targets)]
        if bad:
            raise ValueError(f"index values must pick an entry 0..{len(targets) - 1} (got {bad[0]})")
        by_case = [targets[i] for i in index]
    else:
        by_case = targets
    groups = {}
    for n, target in enumerate(by_case):
        groups.setdefault(target, []).append(first + n)
    result = {**({"bytes_read_as": read_as} if read_as else {}),
              "cases": f"{first}..{first + len(by_case) - 1}", "distinct_targets": len(groups),
              "targets": [{"target": _hex(t, 32), "cases": _case_ranges(c)} for t, c in sorted(groups.items())]}
    if len(by_case) <= 128:
        result["by_case"] = [f"{first + n}: {_hex(t, 32)}" for n, t in enumerate(by_case)]
    if args.get("default") not in (None, ""):
        default = _int(args["default"], "default", 0, 0xFFFFFFFF)
        result["default_cases"] = _case_ranges(groups.get(default, [])) or "none"
    odd = sum(1 for t in groups if t & 3)
    if odd:
        result["note"] = f"{odd} target(s) not 4-byte aligned: fine for x86, wrong for PowerPC code"
    return result


def compiler_idiom(args):
    mode = str(args.get("mode") or "").lower()
    handlers = {"magic_div": magic_div, "jumptable": jumptable}
    if mode not in handlers:
        raise ValueError("mode is magic_div or jumptable")
    return handlers[mode](args)


# =========================================================================== MCP interface
# Kept small (each tool's JSON <= 800 characters): small local models get every tool's schema with each request.
# Argument details live in the error messages and the results instead.
TOOLS = [
    {"name": "ppc_decode",
     "description": "PowerPC (Xbox 360, PS3); numbers decimal or 0x. rotate: insn text (rlwinm, slwi, rldicl...) or "
                    "op+sh+mb+me -> mask, C, simpler name, results for x. lis_pair: hi+lo+op -> value; or x -> "
                    "@ha/@l, @h/@l. branch: word, or bo+bi+disp+pc -> condition, mnemonic, hint, target. bits: "
                    "start..end of x.",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"enum": ["rotate", "lis_pair", "branch", "bits"]},
         "insn": {}, "op": {}, "sh": {}, "mb": {}, "me": {}, "x": {}, "ra": {}, "hi": {}, "lo": {}, "base": {},
         "word": {}, "bo": {}, "bi": {}, "kind": {"enum": ["bc", "bclr", "bcctr"]}, "disp": {}, "pc": {},
         "aa": {}, "lk": {}, "start": {}, "end": {}, "numbering": {"enum": ["ibm", "lsb"]}, "width": {}},
         "required": ["mode"]},
     "targets": ("x360", "ps3")},
    {"name": "compiler_idiom",
     "description": "Compiler idioms (Xbox, Xbox 360, PS3). magic_div: multiplier+shift (+signed, add true or "
                    "\"sub\", pre_shift, width, arch ppc/x86) -> divisor, C, proof it is exact; or divisor -> "
                    "multiplier+shift. jumptable: entries or bytes, base, kind -> case -> target, grouped.",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"enum": ["magic_div", "jumptable"]},
         "multiplier": {}, "shift": {}, "signed": {}, "add": {}, "pre_shift": {}, "width": {}, "arch": {},
         "divisor": {}, "kind": {"enum": ["abs32", "rel32", "rel16", "rel8"]}, "entries": {}, "bytes": {},
         "endian": {}, "base": {}, "anchor": {}, "scale": {}, "index": {}, "first_case": {}, "default": {}},
         "required": ["mode"]},
     "targets": ("xbox", "x360", "ps3")},
]
HANDLERS = {"ppc_decode": ppc_decode, "compiler_idiom": compiler_idiom}


def call(name, args):
    """Run tool `name`; a JSON-serializable dict back, or ValueError with a plain-language message."""
    if name not in HANDLERS:
        raise ValueError(f"unknown tool {name!r}: " + ", ".join(HANDLERS))
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    return HANDLERS[name](args)
