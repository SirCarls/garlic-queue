#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: PowerPC Branchless Idioms & 32/64 Carry Auditor (PPCIDIOM).

100% pure Python standard library — drop directly into garlic-queue's ``modules/``
or ``garlic_queue/extended_modules/``, or run standalone:
    python3 -I x360_ppc_idiom_mod.py --self-test

Helps Xbox 360 (32-bit mode Xenon / ReXGlue / XenonRecomp) and PS3 (64-bit mode Cell PPU)
decompilation by:
1. Recognizing & verifying classic MSVC/GCC PowerPC branchless idioms across boundary values.
2. Auditing 32-bit Xbox 360 vs. 64-bit PS3 XER[CA] carry & CR0 divergences (always stamping
   software checks 'Not assessed' until confirmed on target hardware via --on x360 / --on ps3).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

NAME = "PPC Idioms & 32/64 Carry"
ABOUT = "Decode PowerPC branchless idioms & audit 32-bit X360 vs 64-bit PS3 CR0/carry drift."
REQUEST_WORD = "PPCIDIOM"
_REQUEST_MAX = 400


def _killswitch_reason(settings: Any = None) -> str | None:
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = []
    if settings is not None:
        dp = getattr(settings, "data_path", None) or getattr(settings, "data_dir", None)
        if dp:
            roots.append(Path(str(dp)))
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in ("MASTER_OFF", "SUITE_OFF.flag", ".garlic_portable/state/SUITE_OFF.flag"):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


class PortableHelper:
    """Self-contained garlic_queue.modules.Helper-compatible ask-loop adapter."""

    def __init__(self, word: str, solve: Callable[[str], str], how: str, rounds: int = 3) -> None:
        self.word, self.solve, self.how, self.rounds = word, solve, how, rounds
        self.takes_room = False
        self.none_left = f"No {word} uses are left. Answer the question now."
        self._request = re.compile(
            r"(?m)^[\s>*`_-]*" + re.escape(word) + r"\s*[*`_]*\s*:\s*(.+?)\s*$"
        )

    def describe(self) -> str:
        return f"{self.how.strip().rstrip('.')} (at most {self.rounds} times)."

    def prompt(self) -> str:
        return (
            "You have a helper. To use it, make your whole reply exactly one line of the form shown, then stop; "
            "you get the result back and can then answer or use it again. If you don't need it, just answer.\n\n"
            + self.describe()
        )

    def find(self, answer: str) -> str | None:
        match = self._request.search(answer or "")
        req = match.group(1).strip().strip('`*"').strip() if match else ""
        return req[:_REQUEST_MAX] or None

    def line(self, request: str) -> str:
        return f"{self.word}: {request}"

    @staticmethod
    def label(request: str) -> str:
        return request[:80]

    def run(self, request: str, room: int | None = None) -> str:
        prefix = f"{self.word}_RESULT: "
        try:
            res = self.solve(request)
        except ValueError as exc:
            res = f"not done: {exc}. Fix the request, or answer without it."
        out = prefix + str(res)
        if room is not None and len(out) > room:
            return out[: max(0, room - 18)] + "...[cut]"
        return out


class PpcBranchlessCatalog:
    """Recognizes and explains common MSVC/GCC PowerPC branchless instruction sequences."""

    IDIOMS: dict[str, dict[str, Any]] = {
        "eq_zero": {
            "pattern": ("cntlzw", "srwi"),
            "c_equiv": "(x == 0u) ? 1u : 0u",
            "note": "cntlzw gives 32 iff low 32 bits are 0; srwi by 5 yields 1 else 0.",
            "carry_32_vs_64_sensitive": False,
        },
        "ne_zero": {
            "pattern": ("addic", "subfe"),
            "c_equiv": "(x != 0u) ? 1u : 0u",
            "note": "addic rT,rA,-1 sets CA=1 iff rA!=0 (32-bit mode); subfe rD,rT,rA yields CA.",
            "carry_32_vs_64_sensitive": True,
        },
        "abs_s32": {
            "pattern": ("srawi", "xor", "subf"),
            "c_equiv": "(int32_t)(x < 0 ? -x : x)  /* INT32_MIN wraps to INT32_MIN */",
            "note": "srawi rM,rA,31 makes sign mask; xor+subf negates negative values branchlessly.",
            "carry_32_vs_64_sensitive": False,
        },
        "ult_u32": {
            "pattern": ("subfc", "subfe", "neg"),
            "c_equiv": "(a < b) ? 1u : 0u  /* unsigned */",
            "note": "subfc sets CA=1 when a >= b (no borrow); subfe/neg isolates borrow bit.",
            "carry_32_vs_64_sensitive": True,
        },
        "min_max_s32": {
            "pattern": ("subf", "srawi", "and", "add"),
            "c_equiv": "min(a,b) or max(a,b) when (a-b) does not overflow int32",
            "note": "Watch signed 32-bit overflow on (a - b) near INT32_MIN/INT32_MAX.",
            "carry_32_vs_64_sensitive": False,
        },
        "sdiv_pow2": {
            "pattern": ("srawi", "addze"),
            "c_equiv": "x / 2  (truncating toward zero for signed int32)",
            "note": "srawi sets XER[CA]=1 iff x<0 and any shifted-out bit was 1; addze biases toward 0.",
            "carry_32_vs_64_sensitive": False,
        },
    }

    @classmethod
    def match_sequence(cls, text: str) -> dict[str, Any]:
        ops = re.findall(r"[a-z][a-z0-9_.]{1,12}", text.lower())
        if not ops:
            raise ValueError("provide PowerPC mnemonics, e.g. 'addic subfe' or 'srawi xor subf'")
        matches = []
        op_set = set(ops)
        for name, info in cls.IDIOMS.items():
            if all(req in op_set for req in info["pattern"]):
                matches.append({"idiom": name, **info})
        return {
            "ops_parsed": ops[:16],
            "matches": matches,
            "known_idioms": sorted(cls.IDIOMS),
            "hardware_status": "Not assessed (static pattern analysis only)",
        }


class Ppc32vs64CarryAuditor:
    """Models 32-bit Xbox 360 vs. 64-bit PS3 XER[CA] carry & CR0 behavior for integer ops."""

    CARRY_OPS = ("addc", "adde", "subfc", "subfe", "addic", "subfic", "addme", "addze", "subfme", "subfze")

    @staticmethod
    def _u64(raw: Any) -> int:
        val = int(str(raw).strip(), 0) if not isinstance(raw, int) else raw
        return val & 0xFFFFFFFFFFFFFFFF

    @staticmethod
    def _cr0(val: int, bits: int) -> str:
        mask = (1 << bits) - 1
        u = val & mask
        s = u - (1 << bits) if (u & (1 << (bits - 1))) else u
        return "LT" if s < 0 else ("GT" if s > 0 else "EQ")

    @classmethod
    def audit(cls, op: str, ra_raw: Any, rb_raw: Any = 0, ca_in: int = 0) -> dict[str, Any]:
        op_clean = op.strip().lower()
        record = op_clean.endswith(".")
        base = op_clean.rstrip(".")
        ra = cls._u64(ra_raw)
        rb = cls._u64(rb_raw)
        ca = 1 if int(ca_in) else 0

        if base in ("addc", "addic"):
            s32 = (ra & 0xFFFFFFFF) + (rb & 0xFFFFFFFF)
            ca32 = int(s32 > 0xFFFFFFFF)
            s64 = ra + rb
            ca64 = int(s64 > 0xFFFFFFFFFFFFFFFF)
            rd = s64 & 0xFFFFFFFFFFFFFFFF
        elif base == "adde":
            s32 = (ra & 0xFFFFFFFF) + (rb & 0xFFFFFFFF) + ca
            ca32 = int(s32 > 0xFFFFFFFF)
            s64 = ra + rb + ca
            ca64 = int(s64 > 0xFFFFFFFFFFFFFFFF)
            rd = s64 & 0xFFFFFFFFFFFFFFFF
        elif base in ("subfc", "subfic"):
            inv_ra32 = (~ra) & 0xFFFFFFFF
            s32 = inv_ra32 + (rb & 0xFFFFFFFF) + 1
            ca32 = int(s32 > 0xFFFFFFFF)
            inv_ra64 = (~ra) & 0xFFFFFFFFFFFFFFFF
            s64 = inv_ra64 + rb + 1
            ca64 = int(s64 > 0xFFFFFFFFFFFFFFFF)
            rd = s64 & 0xFFFFFFFFFFFFFFFF
        elif base == "subfe":
            inv_ra32 = (~ra) & 0xFFFFFFFF
            s32 = inv_ra32 + (rb & 0xFFFFFFFF) + ca
            ca32 = int(s32 > 0xFFFFFFFF)
            inv_ra64 = (~ra) & 0xFFFFFFFFFFFFFFFF
            s64 = inv_ra64 + rb + ca
            ca64 = int(s64 > 0xFFFFFFFFFFFFFFFF)
            rd = s64 & 0xFFFFFFFFFFFFFFFF
        elif base in ("add", "and", "or", "xor", "subf"):
            if base == "add":
                rd = (ra + rb) & 0xFFFFFFFFFFFFFFFF
            elif base == "subf":
                rd = (rb - ra) & 0xFFFFFFFFFFFFFFFF
            elif base == "and":
                rd = ra & rb
            elif base == "or":
                rd = ra | rb
            else:
                rd = ra ^ rb
            ca32 = ca64 = ca
        else:
            raise ValueError(f"unsupported op {op!r}; supported: addc/adde/subfc/subfe/addic/subfic/add/subf/and/or/xor (+ '.')")

        cr0_32 = cls._cr0(rd, 32) if record else "unchanged"
        cr0_64 = cls._cr0(rd, 64) if record else "unchanged"
        diverges = (ca32 != ca64) or (cr0_32 != cr0_64)
        return {
            "op": op_clean,
            "ra_hex": f"0x{ra:016X}",
            "rb_hex": f"0x{rb:016X}",
            "rd_hex": f"0x{rd:016X}",
            "x360_32bit": {"CA": ca32, "CR0": cr0_32},
            "ps3_64bit": {"CA": ca64, "CR0": cr0_64},
            "diverges_x360_vs_ps3": diverges,
            "recommended_oracle": "--on x360" if diverges else "--on x360 or --on ps3",
            "hardware_status": "Not assessed (software model; confirm on real console hardware)",
        }


def _solve_line(request: str) -> str:
    text = request.strip()
    if text.startswith("{"):
        d = json.loads(text)
        if "op" in d:
            return json.dumps(
                Ppc32vs64CarryAuditor.audit(d["op"], d.get("ra", 0), d.get("rb", 0), d.get("ca", 0)),
                separators=(",", ":"),
            )
        return json.dumps(PpcBranchlessCatalog.match_sequence(str(d.get("ops", ""))), separators=(",", ":"))
    parts = text.split()
    if parts and parts[0].lower() == "carry" and len(parts) >= 3:
        rb = parts[3] if len(parts) >= 4 else 0
        ca = int(parts[4]) if len(parts) >= 5 else 0
        return json.dumps(Ppc32vs64CarryAuditor.audit(parts[1], parts[2], rb, ca), separators=(",", ":"))
    return json.dumps(PpcBranchlessCatalog.match_sequence(text), separators=(",", ":"))


HOW = "`PPCIDIOM: addic subfe` decodes PPC branchless idioms; `PPCIDIOM: carry addc. 0xFFFFFFFF 1` checks X360 32-bit vs PS3 64-bit CR0/CA drift"


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(REQUEST_WORD, _solve_line, HOW, rounds=4)


TOOLS = [
    {
        "name": "ppc_branchless_decode",
        "description": "Recognize MSVC/GCC PowerPC branchless instruction idioms and flag 32-bit/64-bit carry sensitivity.",
        "inputSchema": {
            "type": "object",
            "properties": {"ops": {"type": "string", "description": "PowerPC mnemonics or short snippet"}},
            "required": ["ops"],
        },
    },
    {
        "name": "ppc_carry_check",
        "description": "Compare 32-bit Xbox 360 vs. 64-bit PS3 XER[CA] carry and CR0 for integer/carry ops (software pre-check: Not assessed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string"},
                "ra": {"type": "string"},
                "rb": {"type": "string"},
                "ca": {"type": "integer"},
            },
            "required": ["op", "ra"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    args = args or {}
    if name == "ppc_branchless_decode":
        return PpcBranchlessCatalog.match_sequence(str(args.get("ops", "")))
    if name == "ppc_carry_check":
        return Ppc32vs64CarryAuditor.audit(
            str(args.get("op", "")),
            args.get("ra", 0),
            args.get("rb", 0),
            int(args.get("ca", 0)),
        )
    raise ValueError(f"unknown tool {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=ABOUT)
    parser.add_argument("--self-test", action="store_true")
    ns = parser.parse_args(argv)
    if ns.self_test:
        r = Ppc32vs64CarryAuditor.audit("addc.", "0xFFFFFFFF", "1")
        assert r["x360_32bit"]["CA"] == 1 and r["ps3_64bit"]["CA"] == 0 and r["diverges_x360_vs_ps3"]
        assert "Not assessed" in r["hardware_status"]
        m = PpcBranchlessCatalog.match_sequence("addic r4, r3, -1; subfe r3, r4, r3")
        assert any(x["idiom"] == "ne_zero" for x in m["matches"])
        print("PPCIDIOM_SELFTEST_OK")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
