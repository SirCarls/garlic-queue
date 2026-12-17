"""Example module for logical reasoning: propositional logic, settled by checking every case.

The model writes one line, such as

    LOGIC: (p -> q) & p -> q            always true, never true, or sometimes true (with an example)?
    LOGIC: p -> q; q; therefore p       is this argument valid (or what is a counterexample)?
    LOGIC: table p -> q                 the truth table (up to TABLE_LETTERS letters)

and gets back a short verdict. An agent calls the tool `logic` with {"formula": "..."} (and "table": true for the
truth table) and gets the same as JSON.

Formulas use letters or words for statements and these operators, from tightest to loosest binding:
not (! ~), and (& &&), or (| ||), implies (-> =>; a -> b -> c means a -> (b -> c)), iff (<-> <=>). The words true
and false, and brackets, work too. Premises are separated by ; or , and the conclusion comes after "therefore".

How it checks: each letter is true or false, so n letters make 2**n cases. All cases are worked out at once: a
letter's column of the truth table is one big whole number whose bits are its values, so "p and q" is a single
bitwise AND for every case together. That stays quick up to MAX_LETTERS letters (65,536 cases).
"""
import re

from garlic_queue.modules import Helper

NAME = "Logic"
ABOUT = "Propositional logic: always, never or sometimes true (with examples), valid arguments, truth tables."

MAX_LETTERS = 16      # 2**16 = 65,536 cases: still a fraction of a second
TABLE_LETTERS = 6     # a truth table of 6 letters is 64 rows; more would crowd out a small model's context window
MAX_LENGTH = 400      # characters in one request
MAX_DEPTH = 50        # brackets inside brackets

HOW = ("`LOGIC: <formula>` says if it is always, never or sometimes true, with examples; `LOGIC: p -> q; p; "
       "therefore q` checks an argument; `LOGIC: table <formula>` gives the truth table. Operators: and or not "
       "implies iff (& | ! -> <->)")


def helper(settings):
    """The model's logic checker. It needs no setup, so it is always available."""
    return Helper("LOGIC", answer, HOW, takes_room=True)


TOOLS = [{
    "name": "logic",
    "description": "Propositional logic, checking every case: is a formula a tautology, a contradiction or "
                   "satisfiable (with examples); is \"p1; p2; therefore c\" valid (else a counterexample). "
                   "Operators: and or not implies iff, & | ! -> <->. table: also the truth table (up to 6 letters).",
    "inputSchema": {"type": "object", "properties": {"formula": {"type": "string"}, "table": {"type": "boolean"}},
                    "required": ["formula"]},
}]


def call(name, args):
    """Runs the MCP tool: the result as a dict, which the agent gets as JSON."""
    formula, table = args.get("formula"), args.get("table", False)
    if not isinstance(formula, str):
        raise ValueError('formula must be text, such as "p -> q; p; therefore q"')
    if not isinstance(table, bool):
        raise ValueError("table must be true or false")
    return analyze(formula, table)


def answer(request, room=None):
    """The model's request -> a short verdict, and the truth table's rows as far as room allows."""
    result = analyze(request)
    lines = [verdict_sentence(result) + "."] + result.get("table", [])
    text = "\n".join(lines)
    if room is None or len(text) <= room:
        return text
    for kept in range(len(lines) - 1, 0, -1):          # drop whole rows from the end until it fits
        text = "\n".join(lines[:kept]) + f"\n({len(lines) - kept} more rows not shown)"
        if len(text) <= room:
            return text
    return lines[0]


# --------------------------------------------------------------------------- reading formulas
WORDS = {"and": "&", "&&": "&", "∧": "&", "or": "|", "||": "|", "∨": "|",
         "not": "!", "~": "!", "¬": "!", "implies": "->", "=>": "->", "→": "->", "⇒": "->",
         "iff": "<->", "<=>": "<->", "↔": "<->", "⇔": "<->", "true": "1", "false": "0"}
OPERATORS = {"&", "|", "!", "->", "<->", "(", ")", "1", "0"}
PIECE = re.compile(r"<->|<=>|->|=>|&&|\|\||[A-Za-z_][A-Za-z0-9_']*|\S")
LETTER = re.compile(r"[A-Za-z_][A-Za-z0-9_']{0,23}")
THEREFORE = re.compile(r"(?i)\btherefore\b|∴|⊢|\|-")


def tokens(text):
    """'p and not q' -> ['p', '&', '!', 'q']: operators in one spelling, statement letters as written."""
    out = []
    for piece in PIECE.findall(text):
        token = WORDS.get(piece.lower(), piece)
        if token not in OPERATORS and not LETTER.fullmatch(token):
            raise ValueError(f"I can't read {piece!r}; write statements as letters and use and or not implies iff "
                             "(or & | ! -> <->)")
        out.append(token)
    return out


class Formula:
    """Reads one formula and works it out for every case at once: each value is a whole number with one bit per
    case (see the notes at the top)."""

    def __init__(self, tokens, columns, every):
        self.tokens, self.at, self.columns, self.every, self.depth = tokens, 0, columns, every, 0

    def take(self, token):
        if self.at < len(self.tokens) and self.tokens[self.at] == token:
            self.at += 1
            return True
        return False

    def value(self):
        value = self.iff()
        if self.at < len(self.tokens):
            raise ValueError(f"unexpected {self.tokens[self.at]!r}; join statements with an operator, and separate "
                             "premises with ;")
        return value

    def iff(self):
        value = self.implies()
        while self.take("<->"):
            value = self.every & ~(value ^ self.implies())
        return value

    def implies(self):
        left = self.either()
        if self.take("->"):
            return self.every & (~left | self.implies())          # right to left: a -> b -> c is a -> (b -> c)
        return left

    def either(self):
        value = self.both()
        while self.take("|"):
            value |= self.both()
        return value

    def both(self):
        value = self.negation()
        while self.take("&"):
            value &= self.negation()
        return value

    def negation(self):
        flips = 0
        while self.take("!"):
            flips += 1
        value = self.atom()
        return value ^ self.every if flips % 2 else value

    def atom(self):
        if self.at >= len(self.tokens):
            raise ValueError("the formula ends too soon")
        token = self.tokens[self.at]
        self.at += 1
        if token == "(":
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise ValueError("the brackets are nested too deeply")
            value = self.iff()
            if not self.take(")"):
                raise ValueError("a '(' has no matching ')'")
            self.depth -= 1
            return value
        if token in ("1", "0"):
            return self.every if token == "1" else 0
        if token in self.columns:
            return self.columns[token]
        raise ValueError(f"expected a letter or '(' where {token!r} is")


def column(bit, cases):
    """The cases (bits) in which a letter is true: those whose number has this bit set. Doubling the pattern
    (false for 2**bit cases, then true for 2**bit) builds it in a few steps, even for 65,536 cases."""
    width = 1 << bit
    pattern, size = ((1 << width) - 1) << width, 2 * width
    while size < cases:
        pattern |= pattern << size
        size *= 2
    return pattern


# --------------------------------------------------------------------------- the verdict
def analyze(request, table=False):
    """{"kind": formula, formulas or argument, "letters", "cases", "verdict", and examples}. Raises ValueError
    in plain words for anything it can't read."""
    text = request.strip().strip("`").strip().rstrip(".?").strip()
    asked = re.match(r"(?i)table\b\s*:?\s*", text)
    if asked:
        table, text = True, text[asked.end():]
    if not text:
        raise ValueError("there is no formula")
    if len(text) > MAX_LENGTH:
        raise ValueError(f"the request is longer than {MAX_LENGTH} characters")
    parts = THEREFORE.split(text)
    if len(parts) > 2:
        raise ValueError("write therefore only once")
    premises = [p for p in re.split(r"[;,]", parts[0]) if p.strip()]
    conclusion = parts[1] if len(parts) == 2 else None
    if conclusion is not None and not conclusion.strip():
        raise ValueError("there is nothing after therefore")
    if not premises and conclusion is None:
        raise ValueError("there is no formula")
    formulas = [tokens(p) for p in premises] + ([tokens(conclusion)] if conclusion is not None else [])
    letters = list(dict.fromkeys(t for f in formulas for t in f if t not in OPERATORS))   # in order of first use
    if len(letters) > MAX_LETTERS:
        raise ValueError(f"it has {len(letters)} letters; I check at most {MAX_LETTERS} "
                         f"(that is already {2 ** MAX_LETTERS:,} cases)")
    cases = 1 << len(letters)
    every = (1 << cases) - 1                    # one bit per case, all true
    columns = {name: column(len(letters) - 1 - i, cases) for i, name in enumerate(letters)}
    values = [Formula(f, columns, every).value() for f in formulas]
    result = {"letters": letters, "cases": cases}
    if conclusion is not None:
        if table:
            raise ValueError("a truth table is for one formula; leave out therefore")
        together = every
        for v in values[:-1]:
            together &= v
        wrong = together & ~values[-1]          # all premises true, conclusion false
        result.update(kind="argument", verdict="invalid" if wrong else "valid")
        if wrong:
            result["counterexample"] = first_case(wrong, letters)
        elif not together:
            result["note"] = "the premises can never all be true at once"
        return result
    value = every
    for v in values:
        value &= v
    result.update(kind="formula" if len(values) == 1 else "formulas", true_in=value.bit_count(),
                  verdict="tautology" if value == every else "contradiction" if not value else "satisfiable")
    if value:
        result["example_true"] = first_case(value, letters)
    if value != every:
        result["example_false"] = first_case(every & ~value, letters)
    if table:
        result["table"] = truth_table(letters, value, " ".join(text.split()))
    return result


def first_case(bits, letters):
    """The first case, in truth-table order (all true first), among bits: {letter: True or False}."""
    case = bits.bit_length() - 1
    return {name: bool(case >> (len(letters) - 1 - i) & 1) for i, name in enumerate(letters)}


def truth_table(letters, value, formula):
    if len(letters) > TABLE_LETTERS:
        raise ValueError(f"a truth table is shown for up to {TABLE_LETTERS} letters; this has {len(letters)}")
    rows = [" ".join(letters) + " | " + formula]
    for case in range((1 << len(letters)) - 1, -1, -1):
        cells = ("T" if case >> (len(letters) - 1 - i) & 1 else "F" for i in range(len(letters)))
        rows.append(" ".join(c.ljust(len(n)) for c, n in zip(cells, letters)) + " | " + "FT"[value >> case & 1])
    return rows


def written(case):
    return " ".join(f"{name}={'T' if true else 'F'}" for name, true in case.items()) or "(no letters)"


def verdict_sentence(result):
    cases = f"{result['cases']} case{'s' if result['cases'] > 1 else ''}"
    if result["kind"] == "argument":
        if "counterexample" in result:
            return (f"invalid. Counterexample: {written(result['counterexample'])} makes every premise true and the "
                    "conclusion false")
        if "note" in result:
            return f"valid, but only because {result['note']} ({cases} checked)"
        return f"valid: in every case where all the premises are true, the conclusion is too ({cases} checked)"
    several = result["kind"] == "formulas"
    if result["verdict"] == "tautology":
        return ("all of them are" if several else "tautology:") + f" true in all {cases}"
    if result["verdict"] == "contradiction":
        return (f"they can never all be true at once ({cases} checked)" if several
                else f"contradiction: false in all {cases}")
    true, false = written(result["example_true"]), written(result["example_false"])
    if several:
        return f"they can all be true at once, in {result['true_in']} of {cases}, such as {true}"
    return (f"satisfiable, not a tautology: true in {result['true_in']} of {cases}; true for {true}, "
            f"false for {false}")
