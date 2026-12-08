"""Lets the model run single PowerPC instructions on the user's own PS3 or Xbox 360 while it answers.

The instruction oracle (README section 9b) runs one instruction on a real console and gives back the exact result
bits. With this helper (see askloop.py) the model may reply with one line, such as

    ORACLE_EXEC: fmadds fa=1.5 fc=2 fb=0.25

garlic-queue checks the request against the oracle's own instruction table, runs it through the oracle's client
(the console's key stays in that program's environment and is wiped from its output) and gives the model the result.
Only numbers go back to the model: never a key or an address.
"""
import difflib
import json
import re
import struct

from . import consoles

WORD = "ORACLE_EXEC"
# A request on a line of its own, also as models write it: in backticks or bold, in lower case, after a sentence.
REQUEST = re.compile(r"(?im)^[\s>*`_-]*oracle_exec\s*[*`_]*\s*:\s*[*`_]*\s*(.+?)\s*[*`_\"]*\s*$")
VECTOR, FLOAT, INTEGER = ("vd", "va", "vb", "vc"), ("fd", "fa", "fb", "fc"), ("rd", "ra", "rb", "rc")
STATUS_BITS = {"fpscr": 32, "vscr": 32, "xer": 64, "cr": 32}
CONSOLE_WORDS = {"ps3": "ps3", "playstation3": "ps3", "x360": "x360", "xbox360": "x360", "360": "x360"}
# Words for the Original Xbox, which is an x86 PC (x87 math), not one of these PowerPC consoles. "xbox" used to mean
# the 360 here, so an Original Xbox question could get an Xbox 360 answer.
ORIGINAL_XBOX_WORDS = {"xbox", "xbox1", "originalxbox", "ogxbox", "og", "xb", "x86", "x87"}
# What the oracle table's class bits say an instruction writes (oracle/ops_table.py; these are its values).
CLASS_BITS = {"VEC": 1, "FPU": 2, "GPR": 4, "CR": 8, "XER": 16, "VSCR": 32, "FPSCR": 64}
# Anything that looks like a network address, in case an error message names the console.
ADDRESS = re.compile(r"(?i)(?:https?://)?\b\d{1,3}(?:\.\d{1,3}){3}\b(?::\d+)?(?:/\S*)?")

PROMPT_LINE = (
    "`ORACLE_EXEC: <instruction> <register>=<value> ...` runs one PowerPC instruction on the user's {where} and "
    "returns the exact hardware result (at most {rounds} times). Use it to check rounding, NaN, infinity, denormals "
    "or saturation instead of guessing. Registers: fd fa fb fc are floats (1.5, -0, nan, inf, or 0x and 16 hex "
    "digits); vd va vb vc are vectors (four comma-separated numbers or 0x words, or 32 hex digits); rd ra rb rc are "
    "integers; also fpscr vscr xer cr, and imm=a,b{on_hint}. PowerPC operand order: fmadd is fD = fA*fC + fB. "
    "Not for Original Xbox (x86 x87) math. Example: ORACLE_EXEC: fmadds fa=1.5 fc=2 fb=0.25"
)


class RequestError(ValueError):
    """A request the model wrote that can't be run; the message goes back to the model."""


# --------------------------------------------------------------------------- values
def f32_to_f64_bits(word):
    """Exact float -> double widening on bit patterns, as the PowerPC's lfs does (denormals normalized, NaN
    payloads kept). Python's own conversion can't be used: it may quiet a signaling NaN."""
    sign = (word >> 31) << 63
    exponent, fraction = (word >> 23) & 0xFF, word & 0x7FFFFF
    if exponent == 0xFF:
        return sign | (0x7FF << 52) | (fraction << 29)
    if exponent == 0:
        if fraction == 0:
            return sign
        exponent = 1
        while not fraction & 0x800000:
            fraction <<= 1
            exponent -= 1
        fraction &= 0x7FFFFF
    return sign | ((exponent - 127 + 1023) << 52) | (fraction << 29)


def _number(text):
    try:
        return float(text)
    except ValueError:
        raise RequestError(f"{text!r} isn't a number") from None


def _hex_digits(text):
    digits = text[2:] if text.startswith("0x") else ""
    return digits if digits and all(c in "0123456789abcdef" for c in digits) else None


def float_bits(text):
    """A floating-point register value: a number, or 0x + 16 hex digits (a double's bits) or 8 (a single's)."""
    text = text.strip().lower()
    digits = _hex_digits(text)
    if digits is not None:
        if len(digits) == 16:
            return int(digits, 16)
        if len(digits) == 8:
            return f32_to_f64_bits(int(digits, 16))
        raise RequestError(f"{text}: float bits are 0x and 16 hex digits (a double) or 8 (a single)")
    return struct.unpack(">Q", struct.pack(">d", _number(text)))[0]


def vector_bits(text):
    """A vector register value: 32 hex digits, four lanes separated by commas, or one lane for all four. A lane is
    a number (stored as a single) or 0x and up to 8 hex digits. Lane 0 is the first word in memory."""
    text = text.strip().lower()
    digits = _hex_digits(text) if text.startswith("0x") else (text if len(text) == 32 else None)
    if digits is not None and len(digits) == 32 and all(c in "0123456789abcdef" for c in digits):
        return int(digits, 16)
    lanes = text.split(",") if "," in text else [text] * 4
    if len(lanes) != 4:
        raise RequestError(f"{text}: a vector is four values separated by commas, one value for all four lanes, "
                           "or 32 hex digits")
    value = 0
    for lane in lanes:
        digits = _hex_digits(lane)
        if digits is not None:
            if len(digits) > 8:
                raise RequestError(f"{lane}: a vector lane in hex is 0x and 1 to 8 hex digits")
            word = int(digits, 16)
        else:
            try:
                word = struct.unpack(">I", struct.pack(">f", _number(lane)))[0]
            except OverflowError:
                raise RequestError(f"{lane} is too big for a single-precision lane") from None
        value = (value << 32) | word
    return value


def int_bits(text, bits=64):
    """An integer: decimal, 0x hex or 0b binary; a negative one is stored as two's complement."""
    try:
        value = int(text.strip().lower(), 0)
    except ValueError:
        raise RequestError(f"{text!r} isn't a whole number (decimal, or 0x hex)") from None
    if value < 0:
        value += 1 << bits
    if not 0 <= value < 1 << bits:
        raise RequestError(f"{text} doesn't fit in {bits} bits")
    return value


def parse_request(text):
    """'fmadds fa=1.5 fc=2' -> {"op", "operands" (as the oracle's client takes them), "imm", "on"}."""
    text = " ".join(text.replace("`", " ").split())
    text = re.sub(r"\s*([,=])\s*", r"\1", text)
    parts = text.split(" ") if text else []
    if not parts:
        raise RequestError("no instruction named")
    request = {"op": parts[0].lower(), "operands": {}, "imm": None, "on": None}
    for part in parts[1:]:
        key, sep, value = part.partition("=")
        key = key.lower()
        if not sep or not value:
            raise RequestError(f"{part!r}: write each operand as name=value, such as fa=1.5")
        if key in request["operands"] or (key == "imm" and request["imm"] is not None) \
                or (key in ("on", "console") and request["on"]):
            raise RequestError(f"{key} is given twice")
        if key in VECTOR:
            request["operands"][key] = f"{vector_bits(value):032x}"
        elif key in FLOAT:
            request["operands"][key] = f"0x{float_bits(value):016x}"
        elif key in INTEGER:
            request["operands"][key] = f"0x{int_bits(value):016x}"
        elif key in STATUS_BITS:
            request["operands"][key] = f"0x{int_bits(value, STATUS_BITS[key]):x}"
        elif key == "imm":
            try:
                request["imm"] = [int(x, 0) for x in value.split(",")]
            except ValueError:
                raise RequestError(f"imm={value}: immediates are whole numbers, such as imm=8,0") from None
            if not 1 <= len(request["imm"]) <= 2:
                raise RequestError("imm takes one or two numbers")
        elif key in ("on", "console"):
            word = value.lower().replace(" ", "").replace("_", "").replace("-", "")
            if word in ORIGINAL_XBOX_WORDS:
                raise RequestError(f"on={value}: the Original Xbox is x86 (x87 math), not a PowerPC console, so "
                                   "these results aren't its results; for the Xbox 360 write on=x360")
            request["on"] = CONSOLE_WORDS.get(word)
            if not request["on"]:
                raise RequestError(f"on={value}: the consoles are ps3 and x360")
        else:
            raise RequestError(f"unknown operand {key!r}; the names are vd va vb vc, fd fa fb fc, rd ra rb rc, "
                               "fpscr vscr xer cr, imm and on")
    return request


# --------------------------------------------------------------------------- consoles
def usable(settings, environ=None):
    """The consoles the model can use: set up in the oracle with a private-network address and a key, and an
    instruction table this version can read. Reads files only: no network."""
    if not consoles.oracle_folder(settings) or not consoles.ops_table(settings):
        return []
    found = consoles.consoles(settings, environ)
    return [w for w in ("ps3", "x360") if w in found and found[w]["url"] and found[w]["key_from"]]


def pick(module, request, available):
    """(console, table entry) for a request, or RequestError saying what to change."""
    which = request["on"]
    if which and which not in available:
        raise RequestError(f"the {consoles.NAMES[which]} isn't set up in garlic-queue; use "
                           + " or ".join(f"on={w}" for w in available))
    def has(console):
        return any(o.name == request["op"] for o in module.table(console))
    if not which:
        which = available[0]
        if which != "x360" and "x360" in available and not has(which) and has("x360"):
            which = "x360"          # an Xbox 360-only instruction (VMX128) goes there by itself
    ops = module.table(which)
    same = [o for o in ops if o.name == request["op"]]
    if not same and which != "x360" and has("x360"):
        raise RequestError(f"{request['op']} is an Xbox 360-only instruction (VMX128), and the Xbox 360 isn't set "
                           "up in garlic-queue")
    if not same:
        close = difflib.get_close_matches(request["op"], sorted({o.name for o in ops}), n=6, cutoff=0.6)
        raise RequestError(f"the {consoles.NAMES[which]} program has no instruction {request['op']!r}"
                           + (f"; close names: {', '.join(close)}" if close else ""))
    if request["imm"] is not None:
        entry = next((o for o in same if list(o.imm) == request["imm"]), None)
        if entry is None:
            choices = ", ".join(",".join(map(str, o.imm)) for o in same[:16]) or "none"
            raise RequestError(f"{request['op']} has no imm={','.join(map(str, request['imm']))}; "
                               f"it takes: {choices}")
        return which, entry
    if len(same) > 1:              # one entry for each immediate the console program was built with
        names = ",".join(same[0].imm_names) or "imm"
        choices = ", ".join(",".join(map(str, o.imm)) for o in same[:16])
        raise RequestError(f"{request['op']} needs imm=<{names}>; it takes: {choices}"
                           + (" ..." if len(same) > 16 else ""))
    return which, same[0]


def _signed(hex_text, bits=64):
    value = int(hex_text, 16)
    return value - (1 << bits) if value >> (bits - 1) else value


def describe_result(reply, entry, which, request_text, bits=None):
    """The console's /exec reply as a few lines for the model: only what the instruction writes."""
    bits = bits or CLASS_BITS
    cls = entry.cls or sum(bits.values())
    lines = [f"ORACLE_RESULT for `{request_text}` on the user's {consoles.NAMES[which]} (exact hardware result"
             + (f"; {entry.formula}" if entry.formula else "") + "):"]
    if cls & bits["VEC"] and reply.get("vd") is not None:
        vd = reply["vd"]
        words = " ".join("0x" + vd[i:i + 8] for i in range(0, len(vd), 8))
        lanes = ", ".join(str(x) for x in reply.get("vd_f32", []))
        lines.append(f"vD = {words}   as single floats: {lanes}")
    if cls & bits["FPU"] and reply.get("fd") is not None:
        lines.append(f"fD = {reply.get('fd')} (as a double: {reply.get('fd_value')})")
    if cls & bits["GPR"] and reply.get("rd") is not None:
        rd = reply["rd"]
        lines.append(f"rD = {rd} (signed: {_signed(rd[2:] or '0')})")
    for name in ("CR", "XER", "FPSCR", "VSCR"):
        if cls & bits[name] and reply.get(name.lower()) is not None:
            lines.append(f"{name} = {reply[name.lower()]}")
    note = consoles.mode_note(which, entry.name)
    if note:
        lines.append("NOTE: " + note)
    return "\n".join(lines)


def _json_in(output):
    try:
        return json.loads(output)
    except ValueError:
        start, end = output.find("{"), output.rfind("}")
        try:
            return json.loads(output[start:end + 1]) if 0 <= start < end else None
        except ValueError:
            return None


def tidy_error(text):
    """An error for the model: first lines only, and no addresses."""
    text = ADDRESS.sub("the console", " ".join((text or "").split()))
    return text[:300] or "no details"


class ConsoleHelper:
    """The instruction oracle as a helper for askloop.ask_with_helpers."""
    word = WORD
    none_left = "No console runs are left. Answer the question now."

    def __init__(self, settings, rounds=None, runner=None, environ=None):
        self.settings = settings
        self.rounds = getattr(settings, "oracle_rounds", 4) if rounds is None else rounds
        self.runner = runner or consoles.run_client
        self.environ = environ
        self.available = usable(settings, environ)
        if not self.available:
            self.rounds = 0                  # nothing to offer

    def describe(self):
        where = " and ".join(consoles.NAMES[w] for w in self.available) or "console"
        if len(self.available) == 2:
            on_hint = "; add on=x360 for the Xbox 360 (PlayStation 3 otherwise)"
        else:
            on_hint = ""
        return PROMPT_LINE.format(where=where, rounds=self.rounds, on_hint=on_hint)

    def prompt(self):
        return ("You can run PowerPC instructions on real console hardware. If a result would help, make your whole "
                "reply exactly one line of this form, then stop; you will get the result back and can then answer "
                "or run another one. If you don't need one, just answer.\n\n" + self.describe())

    @staticmethod
    def find(answer):
        if not answer or not answer.strip():
            return None
        m = REQUEST.search(answer)
        text = " ".join(m.group(1).strip("`*_\"' ").split())[:400] if m else ""
        return text or None

    @staticmethod
    def line(text):
        return f"{WORD}: {text}"

    @staticmethod
    def label(text):
        return text[:80]

    def run(self, text):
        """Runs one request; every problem comes back as text for the model, never as an exception."""
        try:
            request = parse_request(text)
            module = consoles.ops_table(self.settings)
            if not module:
                raise RequestError("the oracle's instruction table can't be read here")
            which, entry = pick(module, request, self.available)
        except RequestError as e:
            return f"ORACLE_RESULT for `{text}`: not run ({e}). Fix the request, or answer without it."
        args = ["--op", entry.name, "--operands", json.dumps(request["operands"])]
        if entry.imm:
            args += ["--imm", ",".join(str(i) for i in entry.imm)]
        try:
            code, output = self.runner(self.settings, "exec", args, on=which,
                                       **({"environ": self.environ} if self.environ is not None else {}))
        except Exception as e:  # noqa: BLE001 - no address, no client: tell the model, never crash a question
            return f"ORACLE_RESULT for `{text}`: the console couldn't run it ({tidy_error(str(e))}). Answer without it."
        reply = _json_in(output) if code == 0 else None
        if not isinstance(reply, dict) or "error" in reply:
            reason = reply.get("error") if isinstance(reply, dict) else output
            return (f"ORACLE_RESULT for `{text}`: the console couldn't run it ({tidy_error(str(reason))}). "
                    "Answer without it.")
        bits = {name: getattr(module, name, value) for name, value in CLASS_BITS.items()}
        return describe_result(reply, entry, which, text, bits)
