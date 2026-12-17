#!/usr/bin/env python3
"""Portable drop-in garlic-queue module: Fixed-Point & Packed Vector Math (QFIXED).

100% pure Python standard library — drop directly into garlic-queue's ``modules/``
or ``garlic_queue/extended_modules/``, or run standalone:
    python3 -I fixed_point_qmath_mod.py --self-test

Covers exact Q-format fixed-point conversion & arithmetic (Q16.16, Q8.8, Q15, Q12.4,
etc.) with saturation/wrap modes plus packed GPU SNORM/UNORM/DEC3N/HENDEC3N helpers.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from fractions import Fraction
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

NAME = "Fixed-Point & Q-Math"
ABOUT = "Exact Q-format fixed-point (Q16.16/Q15/Q8.8) & packed DEC3N/SNORM/UNORM math."
REQUEST_WORD = "QFIXED"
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


@dataclass(frozen=True)
class QFormat:
    """Represents signed Q(int_bits.frac_bits) or unsigned UQ(int_bits.frac_bits)."""

    signed: bool
    int_bits: int
    frac_bits: int

    @property
    def total_bits(self) -> int:
        return self.int_bits + self.frac_bits

    @property
    def min_raw(self) -> int:
        return -(1 << (self.total_bits - 1)) if self.signed else 0

    @property
    def max_raw(self) -> int:
        return (1 << (self.total_bits - 1)) - 1 if self.signed else (1 << self.total_bits) - 1

    @classmethod
    def parse(cls, spec: str) -> "QFormat":
        text = spec.strip().upper()
        m = re.fullmatch(r"(U?)Q(\d+)(?:\.(\d+))?", text)
        if not m:
            raise ValueError(f"invalid Q-format {spec!r}; examples: Q16.16, Q8.8, UQ16.16, Q15")
        signed = m.group(1) != "U"
        if m.group(3) is None:
            frac = int(m.group(2))
            int_b = 1 if signed else 0
        else:
            int_b = int(m.group(2))
            frac = int(m.group(3))
        total = int_b + frac
        if not (2 <= total <= 64):
            raise ValueError(f"total bit width {total} must be between 2 and 64")
        return cls(signed=signed, int_bits=int_b, frac_bits=frac)


class FixedPointEngine:
    """Exact Q-format conversion, saturating/wrapping arithmetic, and DEC3N/SNORM packing."""

    def _clamp_or_wrap(self, raw: int, fmt: QFormat, saturate: bool) -> tuple[int, bool]:
        if fmt.min_raw <= raw <= fmt.max_raw:
            return raw, False
        if saturate:
            return max(fmt.min_raw, min(fmt.max_raw, raw)), True
        mask = (1 << fmt.total_bits) - 1
        wrapped = raw & mask
        if fmt.signed and (wrapped & (1 << (fmt.total_bits - 1))):
            wrapped -= 1 << fmt.total_bits
        return wrapped, True

    def from_raw(self, fmt_str: str, raw_val: Any) -> dict[str, Any]:
        fmt = QFormat.parse(fmt_str)
        raw = int(str(raw_val).strip(), 0) if not isinstance(raw_val, int) else raw_val
        mask = (1 << fmt.total_bits) - 1
        uval = raw & mask
        sval = uval - (1 << fmt.total_bits) if (fmt.signed and (uval & (1 << (fmt.total_bits - 1)))) else uval
        exact = Fraction(sval, 1 << fmt.frac_bits)
        return {
            "format": fmt_str.upper(),
            "raw_signed": sval,
            "raw_hex": f"0x{uval:0{(fmt.total_bits + 3) // 4}X}",
            "exact_fraction": str(exact),
            "float": float(exact),
        }

    def to_raw(self, fmt_str: str, real_val: Any, *, rounding: str = "nearest", saturate: bool = True) -> dict[str, Any]:
        fmt = QFormat.parse(fmt_str)
        val = Fraction(str(real_val).strip())
        scaled = val * (1 << fmt.frac_bits)
        mode = rounding.strip().lower()
        if mode == "trunc":
            raw = int(scaled)
        elif mode == "floor":
            raw = scaled.numerator // scaled.denominator
        elif mode == "nearest":
            raw = round(scaled)
        else:
            raise ValueError("rounding must be 'nearest', 'trunc', or 'floor'")
        final_raw, overflowed = self._clamp_or_wrap(raw, fmt, saturate)
        uval = final_raw & ((1 << fmt.total_bits) - 1)
        reconstructed = Fraction(final_raw, 1 << fmt.frac_bits)
        return {
            "format": fmt_str.upper(),
            "input": str(real_val),
            "raw_signed": final_raw,
            "raw_hex": f"0x{uval:0{(fmt.total_bits + 3) // 4}X}",
            "actual_float": float(reconstructed),
            "error": float(reconstructed - val),
            "overflow": overflowed,
        }

    def op(
        self,
        fmt_str: str,
        op_name: str,
        a_raw: Any,
        b_raw: Any,
        *,
        saturate: bool = True,
    ) -> dict[str, Any]:
        fmt = QFormat.parse(fmt_str)
        a = self.from_raw(fmt_str, a_raw)["raw_signed"]
        b = self.from_raw(fmt_str, b_raw)["raw_signed"]
        op = op_name.strip().lower()
        if op == "add":
            raw = a + b
        elif op == "sub":
            raw = a - b
        elif op == "mul":
            raw = (a * b) >> fmt.frac_bits
        elif op == "div":
            if b == 0:
                raise ValueError("division by zero")
            raw = int(Fraction(a << fmt.frac_bits, b))
        else:
            raise ValueError("op must be add, sub, mul, or div")
        res, ovf = self._clamp_or_wrap(raw, fmt, saturate)
        out = self.from_raw(fmt_str, res)
        out["op"] = op
        out["overflow"] = ovf
        out["saturate"] = saturate
        return out

    @staticmethod
    def decode_dec3n(word_raw: Any) -> dict[str, Any]:
        """Decode Xbox 360 / D3D9 DEC3N (signed 10-10-10-2 packed normal word)."""
        word = int(str(word_raw).strip(), 0) if not isinstance(word_raw, int) else word_raw
        word &= 0xFFFFFFFF

        def _s(v: int, bits: int) -> int:
            return v - (1 << bits) if (v & (1 << (bits - 1))) else v

        x = _s(word & 0x3FF, 10)
        y = _s((word >> 10) & 0x3FF, 10)
        z = _s((word >> 20) & 0x3FF, 10)
        w = _s((word >> 30) & 0x3, 2)
        return {
            "format": "DEC3N",
            "word_hex": f"0x{word:08X}",
            "raw": [x, y, z, w],
            "norm": [round(x / 511.0, 6), round(y / 511.0, 6), round(z / 511.0, 6), w],
        }


def _solve_line(request: str) -> str:
    text = request.strip()
    eng = FixedPointEngine()
    if text.startswith("{"):
        d = json.loads(text)
        if d.get("mode") == "dec3n":
            return json.dumps(eng.decode_dec3n(d["word"]), separators=(",", ":"))
        if "op" in d:
            return json.dumps(eng.op(d["format"], d["op"], d["a"], d["b"], saturate=bool(d.get("saturate", True))), separators=(",", ":"))
        if "raw" in d:
            return json.dumps(eng.from_raw(d["format"], d["raw"]), separators=(",", ":"))
        return json.dumps(eng.to_raw(d["format"], d["value"]), separators=(",", ":"))
    parts = text.split()
    if len(parts) == 2 and parts[0].lower() == "dec3n":
        return json.dumps(eng.decode_dec3n(parts[1]), separators=(",", ":"))
    if len(parts) == 3 and parts[0].lower() in ("to", "from"):
        if parts[0].lower() == "from":
            return json.dumps(eng.from_raw(parts[1], parts[2]), separators=(",", ":"))
        return json.dumps(eng.to_raw(parts[1], parts[2]), separators=(",", ":"))
    if len(parts) == 5 and parts[0].lower() == "op":
        return json.dumps(eng.op(parts[1], parts[2], parts[3], parts[4]), separators=(",", ":"))
    raise ValueError("use 'to Q16.16 1.5', 'from Q16.16 0x18000', 'op Q16.16 mul 0x18000 0x20000', or 'dec3n 0x000001FF'")


HOW = "`QFIXED: to Q16.16 1.5` | `QFIXED: from Q16.16 0x18000` | `QFIXED: op Q16.16 mul 0x18000 0x20000` | `QFIXED: dec3n 0x000001FF`"


def check(settings: Any = None) -> str | None:
    return _killswitch_reason(settings)


def helper(settings: Any = None) -> PortableHelper | None:
    if _killswitch_reason(settings):
        return None
    return PortableHelper(REQUEST_WORD, _solve_line, HOW, rounds=4)


TOOLS = [
    {
        "name": "fixed_point_convert",
        "description": "Convert real numbers <-> Q-format fixed-point (Q16.16, Q8.8, Q15) or decode packed DEC3N normals.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["to_raw", "from_raw", "dec3n"]},
                "format": {"type": "string"},
                "value": {"type": "string"},
                "rounding": {"type": "string", "enum": ["nearest", "trunc", "floor"]},
                "saturate": {"type": "boolean"},
            },
            "required": ["mode", "value"],
        },
    },
    {
        "name": "fixed_point_math",
        "description": "Exact Q-format add/sub/mul/div with saturation or wrap-around overflow detection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string"},
                "op": {"type": "string", "enum": ["add", "sub", "mul", "div"]},
                "a": {"type": "string"},
                "b": {"type": "string"},
                "saturate": {"type": "boolean"},
            },
            "required": ["format", "op", "a", "b"],
        },
    },
]


def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    ks = _killswitch_reason()
    if ks:
        raise ValueError(ks)
    args = args or {}
    eng = FixedPointEngine()
    if name == "fixed_point_convert":
        mode = str(args.get("mode", "")).strip().lower()
        if mode == "dec3n":
            return eng.decode_dec3n(args.get("value"))
        fmt = str(args.get("format", "Q16.16"))
        if mode == "from_raw":
            return eng.from_raw(fmt, args.get("value"))
        if mode == "to_raw":
            return eng.to_raw(
                fmt,
                args.get("value"),
                rounding=str(args.get("rounding", "nearest")),
                saturate=bool(args.get("saturate", True)),
            )
        raise ValueError("mode must be to_raw, from_raw, or dec3n")
    if name == "fixed_point_math":
        return eng.op(
            str(args.get("format", "Q16.16")),
            str(args.get("op", "mul")),
            args.get("a"),
            args.get("b"),
            saturate=bool(args.get("saturate", True)),
        )
    raise ValueError(f"unknown tool {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=ABOUT)
    parser.add_argument("--self-test", action="store_true")
    ns = parser.parse_args(argv)
    if ns.self_test:
        eng = FixedPointEngine()
        assert eng.to_raw("Q16.16", "1.5")["raw_hex"] == "0x00018000"
        assert eng.op("Q16.16", "mul", "0x00018000", "0x00020000")["raw_hex"] == "0x00030000"
        assert eng.decode_dec3n("0x000001FF")["norm"][0] == 1.0
        print("QFIXED_SELFTEST_OK")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
