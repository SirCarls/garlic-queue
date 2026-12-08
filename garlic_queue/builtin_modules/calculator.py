"""Example module: an exact calculator, for the model while it answers and for AI agents as an MCP tool.

The model writes one line, such as

    CALC: 0.1 + 0.2

and gets back  CALC_RESULT: 0.1 + 0.2 = 3/10 (exact) = 0.3.  An agent calls the tool `calc` with
{"expression": "0.1 + 0.2"} and gets the same as JSON.

Numbers are kept as exact fractions, so 0.1 really is one tenth and 0.1 + 0.2 is exactly 3/10. Square roots that
don't come out even, logarithms, sine, cosine, pi and e can't be exact: those results say "about". The expression is
read with Python's ast module, and only the numbers, operators and functions listed below are allowed. It is never
run as Python code (no eval, no exec), and size limits keep every request quick: 2**10**10 is refused at once.

docs/ADDING-MODULES.md walks through this file.
"""
import ast
import math
import operator
from decimal import Decimal, localcontext
from fractions import Fraction

from garlic_queue.modules import Helper

NAME = "Calculator"
ABOUT = "Exact arithmetic: fractions, powers, hex and bitwise operators, sqrt, log, sin and cos."

MAX_LENGTH = 300      # characters in one expression
MAX_BITS = 2048       # the biggest number allowed along the way: about 617 decimal digits
MAX_DIGITS = 80       # longer numbers are shortened in results, so they can't fill a small model's context window
DECIMALS = 20         # significant digits shown of a decimal that never ends, such as 1/3

HOW = ("`CALC: <expression>` gives the exact value: + - * / // % ** ( ), sqrt abs round min max floor ceil log sin "
       "cos pi e, 0x hex, & | ^ << >> ~ (^ is XOR)")


def helper(settings):
    """The model's calculator. It needs no setup, so it is always available."""
    return Helper("CALC", answer, HOW, rounds=4)


TOOLS = [{
    "name": "calc",
    "description": "Exact calculator: + - * / // % ** ( ), sqrt abs round min max floor ceil log sin cos pi e, "
                   "0x 0b 0o numbers, & | ^ << >> ~ (^ is XOR). Fractions stay exact: 0.1+0.2 = 3/10.",
    "inputSchema": {"type": "object", "properties": {"expression": {"type": "string"}},
                    "required": ["expression"]},
}]


def call(name, args):
    """Runs the MCP tool: the result as a dict, which the agent gets as JSON."""
    expression = args.get("expression")
    if not isinstance(expression, str):
        raise ValueError('expression must be text, such as "2**32 - 1"')
    return calculate(expression)


def answer(request):
    """The model's request -> one short line (the Helper puts "CALC_RESULT: " in front)."""
    result = calculate(request)
    shown = result["expression"] if len(result["expression"]) <= 80 else "the result"
    if not result["exact"]:
        line = f"{shown} = about {result['value']} (not exact: floating point)"
    elif "decimal" in result:
        line = f"{shown} = {result['value']} (exact) = {result['decimal']}"
    else:
        hex_part = f" = {result['hex']}" if len(result["hex"].lstrip("-")) > 3 else ""   # only from 0x10 up
        line = f"{shown} = {result['value']}{hex_part} (exact)"
    return line + (f". Note: {result['note']}." if "note" in result else "")


# --------------------------------------------------------------------------- reading and working out
def calculate(expression):
    """{"expression", "value", "exact", and "hex" (whole numbers) or "decimal" (fractions), maybe "note"}.
    Raises ValueError, in plain words, for anything it can't or won't work out."""
    text = expression.strip().strip("`").strip()
    for fancy, plain in (("×", "*"), ("÷", "/"), ("−", "-")):     # x, division sign, minus sign
        text = text.replace(fancy, plain)
    text = text.rstrip("=").strip()             # models often end with "="
    if not text:
        raise ValueError("there is no expression")
    if len(text) > MAX_LENGTH:
        raise ValueError(f"the expression is longer than {MAX_LENGTH} characters")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ValueError("that isn't an expression I can read; check the brackets and operators") from None
    try:
        value = value_of(tree.body, text)
    except ZeroDivisionError:
        raise ValueError("division by zero") from None
    except OverflowError:
        raise ValueError("a number got too big for floating point") from None
    except RecursionError:
        raise ValueError("the expression is nested too deeply") from None
    result = {"expression": text, **written(value)}
    if "^" in text:
        result["note"] = "^ is bitwise XOR here; write ** for a power"
    return result


def value_of(node, text):
    """The value of one piece of the expression tree: a Fraction (exact) or a float (not exact)."""
    if isinstance(node, ast.Constant):
        return literal(node, text)
    if isinstance(node, ast.Name):
        if node.id in CONSTANTS:
            return CONSTANTS[node.id]
        raise ValueError(f"I don't know {node.id!r}; the names I know are {', '.join(CONSTANTS)}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY:
        return checked(UNARY[type(node.op)](value_of(node.operand, text)))
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
        return checked(BINARY[type(node.op)](value_of(node.left, text), value_of(node.right, text)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        if node.func.id not in FUNCTIONS:
            raise ValueError(f"I don't know the function {node.func.id!r}; I know {', '.join(FUNCTIONS)}")
        least, most, function = FUNCTIONS[node.func.id]
        if not least <= len(node.args) <= most:
            count = str(least) if least == most else f"{least} to {most}"
            raise ValueError(f"{node.func.id} takes {count} number{'s' if most > 1 else ''}")
        return checked(function(*[value_of(arg, text) for arg in node.args]))
    piece = ast.get_source_segment(text, node) or "that"
    raise ValueError(f"{piece!r} isn't allowed: only numbers, + - * / // % ** & | ^ << >> ~, brackets, pi, e and "
                     "the functions listed")


def literal(node, text):
    """A number written in the expression, as an exact Fraction."""
    value = node.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{ast.get_source_segment(text, node)} isn't a number")
    if isinstance(value, int):
        return checked(Fraction(value))         # 0x, 0b and 0o numbers arrive here as whole numbers
    # A decimal such as 0.1: read its own digits, so it is exactly one tenth (Python's float 0.1 is not quite).
    digits = Decimal(ast.get_source_segment(text, node).replace("_", ""))
    if abs(digits.adjusted()) > 600:            # 1e999999 would need a huge whole number to hold exactly
        raise ValueError(f"{ast.get_source_segment(text, node)} is too big or too small")
    return checked(Fraction(digits))


def checked(value):
    """value as a Fraction or a float, refused if it got too big to keep working with."""
    if isinstance(value, int):
        value = Fraction(value)                 # // and floor() give plain whole numbers
    if isinstance(value, Fraction):
        if max(value.numerator.bit_length(), value.denominator.bit_length()) > MAX_BITS:
            raise ValueError(f"a number along the way is bigger than {MAX_BITS} bits, so I stopped")
        return value
    if isinstance(value, float):
        if math.isinf(value) or math.isnan(value):
            raise ValueError("a number got too big for floating point")
        return value
    raise ValueError("the result isn't a real number")


def whole(value, what):
    if isinstance(value, Fraction) and value.denominator == 1:
        return value.numerator
    raise ValueError(f"{what} works on whole numbers only")


def power(base, exponent):
    """base ** exponent: exact when it can be, and refused before it could grow past MAX_BITS."""
    if isinstance(base, Fraction) and isinstance(exponent, Fraction):
        if exponent.denominator == 2 and base >= 0:          # a square root: exact when it comes out even
            root = square_root(base)
            if isinstance(root, Fraction):
                return power(root, Fraction(exponent.numerator))
        if exponent.denominator == 1:
            size = max(base.numerator.bit_length(), base.denominator.bit_length())
            if (size - 1) * abs(exponent.numerator) > MAX_BITS:
                raise ValueError(f"that power is far bigger than {MAX_BITS} bits, so I didn't work it out")
            return base ** exponent.numerator
    try:
        return math.pow(base, exponent)
    except ValueError:
        raise ValueError("a negative number to a fractional power has no real value") from None


def square_root(x):
    if x < 0:
        raise ValueError("a negative number has no real square root")
    if isinstance(x, Fraction):
        top, bottom = math.isqrt(x.numerator), math.isqrt(x.denominator)
        if top * top == x.numerator and bottom * bottom == x.denominator:
            return Fraction(top, bottom)
    return math.sqrt(x)


def logarithm(x, base=None):
    """log(x) is the natural logarithm; log(x, base) any other."""
    if x <= 0 or (base is not None and (base <= 0 or base == 1)):
        raise ValueError("log needs a number above 0, and a base above 0 that isn't 1")
    def plain(n):              # a whole number goes in as one: math.log takes any size of those without overflow
        return n.numerator if isinstance(n, Fraction) and n.denominator == 1 else n
    value = math.log(plain(x)) if base is None else math.log(plain(x), plain(base))
    if base is not None and isinstance(x, Fraction) and isinstance(base, Fraction) and abs(value) < MAX_BITS:
        # A whole-number answer is checked exactly and kept exact: log(1000, 10) is 3, not 2.9999999999999996.
        guess = round(value)
        try:
            if power(base, Fraction(guess)) == x:
                return Fraction(guess)
        except ValueError:
            pass
    return value


def rounded(x, places=None):
    """round(x) or round(x, places), as Python rounds: a half goes to the even neighbor (round(2.5) is 2)."""
    if places is None:
        return same_kind(x, round(x))
    places = whole(places, "round's second number")
    if abs(places) > 100:
        raise ValueError("round keeps at most 100 decimal places")
    return round(x, places)


def same_kind(x, whole_number):
    """floor(), ceil() and round() stay exact for an exact number, and stay "about" for one from floating point."""
    return Fraction(whole_number) if isinstance(x, Fraction) else float(whole_number)


def shift_left(a, b):
    count = whole(b, "<<")
    if not 0 <= count <= MAX_BITS:
        raise ValueError(f"a shift count must be from 0 to {MAX_BITS}")
    return whole(a, "<<") << count


def shift_right(a, b):
    count = whole(b, ">>")
    if count < 0:
        raise ValueError("a shift count can't be negative")
    return whole(a, ">>") >> min(count, MAX_BITS + 1)       # past every bit, the result is 0 (or -1): no need to go on


def bitwise(function, symbol):
    return lambda a, b: function(whole(a, symbol), whole(b, symbol))


UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Invert: lambda x: ~whole(x, "~")}
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
          ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: power,
          ast.BitAnd: bitwise(operator.and_, "&"), ast.BitOr: bitwise(operator.or_, "|"),
          ast.BitXor: bitwise(operator.xor, "^"), ast.LShift: shift_left, ast.RShift: shift_right}
FUNCTIONS = {   # name: (fewest numbers, most numbers, function)
    "sqrt": (1, 1, square_root), "abs": (1, 1, abs), "round": (1, 2, rounded),
    "min": (1, 20, min), "max": (1, 20, max),
    "floor": (1, 1, lambda x: same_kind(x, math.floor(x))), "ceil": (1, 1, lambda x: same_kind(x, math.ceil(x))),
    "log": (1, 2, logarithm), "sin": (1, 1, math.sin), "cos": (1, 1, math.cos), "tan": (1, 1, math.tan),
}
CONSTANTS = {"pi": math.pi, "e": math.e}


# --------------------------------------------------------------------------- writing the result
def written(value):
    """How a result is shown: {"value", "exact", and "hex" for a whole number or "decimal" for a fraction}."""
    if isinstance(value, float):
        return {"value": repr(value), "exact": False}
    if value.denominator == 1:
        return {"value": short(str(value.numerator)), "hex": short(hex(value.numerator)), "exact": True}
    return {"value": f"{short(str(value.numerator))}/{short(str(value.denominator))}", "decimal": decimal(value),
            "exact": True}


def short(digits):
    """A long number cut to its first and last digits, so it can't fill a small model's context window."""
    if len(digits) <= MAX_DIGITS:
        return digits
    count = len(digits.lstrip("-").removeprefix("0x"))
    return f"{digits[:30]}...{digits[-10:]} ({count} digits)"


def decimal(fraction):
    """A fraction as a decimal: exact when it ends (3/8 = 0.375), else DECIMALS significant digits and "..."."""
    rest, places = fraction.denominator, 0
    for prime in (2, 5):                        # a decimal ends exactly when the denominator has no other factors
        count = 0
        while rest % prime == 0:
            rest //= prime
            count += 1
        places = max(places, count)
    if rest == 1 and places <= MAX_DIGITS:
        digits = str(abs(fraction.numerator) * 10 ** places // fraction.denominator).rjust(places + 1, "0")
        return ("-" if fraction < 0 else "") + digits[:-places] + "." + digits[-places:]
    with localcontext() as context:
        context.prec = DECIMALS
        text = str(Decimal(fraction.numerator) / Decimal(fraction.denominator))
    return text + "..." if "E" not in text else "about " + text
