#!/usr/bin/env python3
"""Example model for `oracle_client.py verify`.

Your project's model can be written in any language: read one JSON object per
line on stdin, write one JSON line with the outputs you compute. This one models
three instructions in plain Python, to show the protocol; everything else gets an
empty answer, which `verify` reports as skipped.

    python3 tools/oracle_client.py verify --in fadd.jsonl --cmd "python3 tools/example_model.py"
"""
import json
import struct
import sys
from fractions import Fraction


def f64(bits: int) -> float:
    return struct.unpack(">d", bits.to_bytes(8, "big"))[0]


def bits64(x: float) -> int:
    return int.from_bytes(struct.pack(">d", x), "big")


def lanes(v: int) -> list[float]:
    return list(struct.unpack(">4f", v.to_bytes(16, "big")))


def pack_lanes(xs: list[float]) -> int:
    out = b""
    for x in xs:
        try:
            out += struct.pack(">f", x)
        except OverflowError:
            out += struct.pack(">f", float("inf") if x > 0 else float("-inf"))
    return int.from_bytes(out, "big")


def model(op: str, inp: dict) -> dict:
    g = {k: int(v, 16) for k, v in inp.items()}
    if op == "fadd":
        return {"fd": hex(bits64(f64(g["fa"]) + f64(g["fb"])))}
    if op == "fmadd":  # one rounding: exact product and sum, rounded once
        a, c, b = f64(g["fa"]), f64(g["fc"]), f64(g["fb"])
        if all(map(lambda x: x == x and abs(x) != float("inf"), (a, b, c))):
            return {"fd": hex(bits64(float(Fraction(a) * Fraction(c) + Fraction(b))))}
        return {"fd": hex(bits64(a * c + b))}
    if op == "vaddfp":  # ignores denormal flushing (VSCR[NJ]): verify will show where that matters
        return {"vd": hex(pack_lanes([x + y for x, y in zip(lanes(g["va"]), lanes(g["vb"]))]))}
    return {}


for line in sys.stdin:
    case = json.loads(line)
    print(json.dumps(model(case["op"], case["in"])), flush=True)
