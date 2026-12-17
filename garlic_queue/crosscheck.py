"""Cross-checked answers: a server with `cross_check = true` is believed only when two servers agree.

Coordinator 2026-12-08 18:10 UTC brought this in for a laptop on trial; at 18:17 UTC it became "agreement of any two"
with no server deciding alone ("Don't make the PS4 the sole decider for cross-checks. Use agreement of any two of the
Legion, 1060 and PS4"). So, in the pool (pool.py):

1. The server answers, asked to end with a line "FINAL: <the answer>".
2. The next free server (any other, in the pool's order) answers the same question.
3. The two final answers agree: that answer is used.
4. They don't: a third free server answers. The answer it shares with one of the first two is used.
5. All three differ, or the two differ and no third server can answer: no answer is used (NoAgreement). Asking
   again won't change that; settle it another way (a calculator, a test, an exact checker such as a console oracle,
   or a person). No second server at all: "try again later" (ServerUnavailable).

Agreement is judged on the final answer only: the "FINAL:" line when there is one, else the last line that has
something in it. When both hold numbers (decimal, hex, scientific), the numbers must be the same values in the same
order (and any opposing polarity words such as yes/no or big/little must not disagree); otherwise the words must be
the same after case, spacing and punctuation are evened out. The tally of how often each server agreed is kept beside
the slot files (crosscheck.json: counts and a date only, never a question or an answer), for deciding when one can be
trusted alone: "agreed" (its answer was the one used), "overruled" (two others agreed on another), "disputed" (no two
agreed) and "unchecked" (no other server could answer).
"""
import json
import os
import re
import threading
import time
from fractions import Fraction
from pathlib import Path

_LOCK = threading.Lock()
POLARITY = frozenset({
    "yes", "no", "true", "false", "valid", "invalid", "pass", "passed", "fail", "failed",
    "not", "none", "never", "always", "signed", "unsigned", "big", "little", "same", "different",
})

FINAL_HINT = "\n\nEnd your reply with one line: FINAL: followed by the answer only."
FINAL_LINE = re.compile(r"^\W*(?:final(?:\s+answer)?|answer)\s*[:=]\s*(.+)$", re.I)
NUMBER = re.compile(r"[-+]?0x[0-9a-f]+|[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:e[-+]?\d+)?", re.I)
FILE = "crosscheck.json"


def with_final_hint(messages):
    """The messages with the FINAL-line request added to the last user message (a copy; the caller's are kept)."""
    out = [dict(m) for m in messages]
    for m in reversed(out):
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            if FINAL_HINT not in m["content"]:
                m["content"] += FINAL_HINT
            break
    return out


def final_answer(text):
    """The final answer of a reply: its last FINAL:/Answer: line, else its last line with letters or digits."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if re.search(r"\w", ln)]
    for ln in reversed(lines):
        m = FINAL_LINE.match(ln)
        if m:
            return m.group(1).strip()
    return lines[-1] if lines else ""


def _numbers(text):
    values = []
    for tok in NUMBER.findall(text.replace(",", "")):
        try:
            values.append(int(tok, 16) if "x" in tok.lower() else Fraction(tok))
        except (ValueError, ZeroDivisionError):
            continue
    return values


def _words(text):
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def agree(a, b):
    """Whether two replies give the same final answer (see the module docstring)."""
    fa, fb = final_answer(a), final_answer(b)
    if not fa or not fb:
        return False
    na, nb = _numbers(fa), _numbers(fb)
    if na or nb:
        if na != nb:
            return False
        pa = {w for w in _words(NUMBER.sub(" ", fa)).split() if w in POLARITY}
        pb = {w for w in _words(NUMBER.sub(" ", fb)).split() if w in POLARITY}
        if pa and pb and pa != pb:
            return False
        return True
    return _words(fa) == _words(fb)


def record(folder, server, outcome):
    """Adds one outcome ("agreed", "overruled", "disputed" or "unchecked") to SERVER's tally. Never raises."""
    try:
        with _LOCK:
            path = Path(folder) / FILE
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            one = data.setdefault(server, {"agreed": 0, "overruled": 0, "disputed": 0, "unchecked": 0})
            one[outcome] = int(one.get(outcome, 0)) + 1
            one["last"] = time.strftime("%Y-%m-%d %H:%M", time.localtime())
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - a tally must never break an answer
        pass


def tally(folder):
    """{server: {"agreed", "overruled", "disputed", "unchecked", "last"}} or {} (older files lack "disputed")."""
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
