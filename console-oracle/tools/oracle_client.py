#!/usr/bin/env python3
"""Talk to the PS3 and Xbox 360 instruction oracles from a PC.

Standard library only. Keys come from --ps3-key / --x360-key or, better (they
stay out of your shell history), the PS3_API_KEY / X360_API_KEY variables.

  selftest     known-answer checks on one console
  exec         run one instruction (JSON endpoint) and print the reply
  record       run random and edge-case inputs through ops, write JSON Lines
  compare      the same inputs on the PS3 and the 360, report every difference
  compare-all  selftest both, then compare every op the two consoles share
  sweep        millions of console-generated cases per request, compared by hash
               (one console: hashes and speed; two: PS3 vs 360, narrowed down to the
               exact differing inputs); --masks hashes only some output bits
  cases        run your own cases from a JSON Lines file ({"op", "imm", "operands"} per line; --in, --out, --group)
  replay       run a sweep's cases one by one (/exec-bin) and write them like record does,
               so your own model can check exactly the cases a sweep covered
  rust         turn a record file into a Rust test table
  c            turn a record file into a C/C++ header
  verify       check your own emulator / recompiler / decompiler model against a record file

Works for any PS3 or Xbox 360 project (decompilation, static recompilation,
emulation): the consoles only run single instructions, never game code.

verify protocol (any language): the program reads one JSON object per line on
stdin, {"op", "imm", "word", "in": {...}}, and writes one JSON line back with
the outputs it computes, {"vd": "0x...", "fd": "0x...", ...} (hex strings or
integers; omit what it does not model). Example: tools/example_model.py.

Examples:
  export X360_API_KEY=...; export PS3_API_KEY=...
  python3 tools/oracle_client.py selftest --x360 http://192.168.1.60:8080
  python3 tools/oracle_client.py record --x360 http://192.168.1.60:8080 --op vrsqrtefp128 --cases 4000 --out rsqrte.jsonl
  python3 tools/oracle_client.py record --x360 http://192.168.1.60:8080 --op 'v*128' --cases 200 --out vmx128.jsonl
  python3 tools/oracle_client.py compare --ps3 http://192.168.1.50:8080 --x360 http://192.168.1.60:8080 --op fres --cases 2000
  python3 tools/oracle_client.py rust --in rsqrte.jsonl --out vmx128_cases.rs
  python3 tools/oracle_client.py sweep --x360 http://192.168.1.60:8080 --op vrsqrtefp128 --mode counter --field vb --count 1073741824
  python3 tools/oracle_client.py sweep --ps3 http://192.168.1.50:8080 --x360 http://192.168.1.60:8080 --op 'f*' --count 1000000
  python3 tools/oracle_client.py sweep --ps3 http://192.168.1.50:8080 --op fadd --masks fpscr=0 --hashes-out h.jsonl
  python3 tools/oracle_client.py replay --ps3 http://192.168.1.50:8080 --op fadd --seed 1 --start 65536 --count 256 --out c.jsonl
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import fnmatch
import ipaddress
import json
import math
import os
import random
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "oracle"))
import ops_table as T  # noqa: E402
import sweep as S  # noqa: E402

# 160-byte record, see oracle/oracle_common.h
REC = struct.Struct(">IIIIQ4Q4QII64s")
assert REC.size == 160
# POST /exec-mem (Xbox 360 memory entries): a 160-byte record, then the 256-byte scratch buffer before / after.
SCRATCH = 256
MEM_MAX_BATCH = 150
OUT_KEYS = ("cr", "fpscr", "vscr", "xer", "rd", "ra", "rb", "rc", "fd", "fa", "fb", "fc", "vd", "va", "vb", "vc")


# ------------------------------------------------------------------ transport

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect would carry the key to another host
        return None


# No proxy (it could be outside your network) and no redirects (urllib would resend X-API-Key).
_LAN_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
_PRIVATE = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")]


def check_console_url(url: str) -> str:
    """The key only goes to http://<private or loopback IPv4>[:port]; consoles also refuse host names."""
    parts = urllib.parse.urlsplit(url)
    try:
        addr = ipaddress.IPv4Address(parts.hostname or "")
    except ValueError:
        raise SystemExit(f"{url}: use the console's IP address, e.g. http://192.168.1.60:8080 "
                         "(the consoles refuse host names, and the key is only sent to private addresses)")
    if parts.scheme != "http" or not any(addr in n for n in _PRIVATE) or parts.path not in ("", "/") \
            or parts.query or parts.username:
        raise SystemExit(f"{url}: not a private-network console address (http://10.x, 172.16-31.x or 192.168.x)")
    return f"http://{parts.netloc}"


class Oracle:
    def __init__(self, url: str, key: str, target: str, name: str | None = None):
        self.url = check_console_url(url)
        self.key = key
        self.target = target          # which op table: "ps3" or "x360"
        self.name = name or target    # how it's shown: "ps3", "x360", "x360#2", ...
        self.model = ""
        self.ops = T.table(target)
        self.index = {o.key: i for i, o in enumerate(self.ops)}

    def _req(self, method: str, path: str, body: bytes | None = None, ctype: str = "application/json",
             timeout: float = 30.0) -> bytes:
        headers = {"X-API-Key": self.key}
        if body is not None:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(self.url + path, data=body, headers=headers, method=method)
        try:
            with _LAN_OPENER.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{self.name}: HTTP {e.code} on {path}: {e.read().decode('utf-8', 'replace')}")
        except OSError as e:
            raise SystemExit(f"{self.name}: cannot reach {self.url} ({e})")

    def check_table(self) -> None:
        info = json.loads(self._req("GET", "/ops"))
        self.model = str(info.get("model", ""))[:80]
        want = T.table_hash(self.ops)
        if info.get("target") != self.target or info.get("hash") != want:
            raise SystemExit(f"{self.name}: the console runs table {info.get('target')}/{info.get('hash')}, "
                             f"this PC has {self.target}/{want}. Rebuild and redeploy the console program.")

    def exec_json(self, payload: dict) -> dict:
        return json.loads(self._req("POST", "/exec", json.dumps(payload).encode()))

    def sweep(self, op: T.Op, mode: str, seed: int, start: int, count: int, field: str | None,
              base: dict, masks: dict | None = None) -> tuple[int, int]:
        """Run `count` console-generated cases; returns (hash, milliseconds on the console). `masks` (from
        sweep.full_masks) hashes only those output bits; a console program that doesn't know masks is refused,
        since its hash would cover every bit."""
        body = {"op": op.name, "imm": list(op.imm), "mode": mode, "seed": hex(seed), "start": start, "count": count}
        if masks:
            for k in S.MASK_KEYS:
                body[f"mask_{k}"] = f"0x{masks[k]:016x}"
        if field:
            body["field"] = field
        for k in S.VKEYS:
            body[k] = f"{base[k]:032x}"
        for k in S.FKEYS + S.RKEYS:
            body[k] = f"0x{base[k]:016x}"
        for k in ("fpscr", "vscr", "xer", "cr"):
            body[k] = hex(base[k])
        reply = json.loads(self._req("POST", "/sweep", json.dumps(body).encode(), timeout=180))
        if masks:
            echo = reply.get("masks") if reply.get("masked") is True else None
            if not isinstance(echo, dict) or any(int(str(echo.get(k, "-1")), 0) != masks[k] for k in S.MASK_KEYS):
                raise SystemExit(f"{self.name}: its program doesn't apply sweep masks (it's older than this PC's "
                                 f"copy, or reached over Bluetooth). Rebuild and reinstall it, or sweep without "
                                 f"--masks.")
        return int(reply["hash"], 16), int(reply.get("ms", 0))

    def run(self, cases: list[dict]) -> list[dict]:
        """cases: dicts with 'key' (op key) and operand fields (ints). Returns output dicts.
        Memory entries (360) go through /exec-mem: 'mem' is the scratch buffer as a 256-byte big-endian int, 'rb'
        the offset into it, 'memflags' 1 to allow an unaligned integer access."""
        if any(self.ops[self.index[c["key"]]].cls & T.MEM for c in cases):
            return self.run_mem(cases)
        out: list[dict] = []
        for start in range(0, len(cases), 400):
            chunk = cases[start:start + 400]
            body = b"".join(pack(self.index[c["key"]], c) for c in chunk)
            reply = self._req("POST", "/exec-bin", body, "application/octet-stream", timeout=60)
            if len(reply) != len(body):
                raise SystemExit(f"{self.name}: short reply ({len(reply)} of {len(body)} bytes)")
            for k in range(len(chunk)):
                out.append(unpack(reply[k * 160:(k + 1) * 160]))
        return out

    def run_mem(self, cases: list[dict]) -> list[dict]:
        out: list[dict] = []
        size = REC.size + SCRATCH
        for start in range(0, len(cases), MEM_MAX_BATCH):
            chunk = cases[start:start + MEM_MAX_BATCH]
            body = b"".join(pack(self.index[c["key"]], c) + c.get("mem", 0).to_bytes(SCRATCH, "big") for c in chunk)
            reply = self._req("POST", "/exec-mem", body, "application/octet-stream", timeout=60)
            if len(reply) != len(body):
                raise SystemExit(f"{self.name}: short reply ({len(reply)} of {len(body)} bytes)")
            for k in range(len(chunk)):
                rec = reply[k * size:(k + 1) * size]
                d = unpack(rec[:REC.size])
                d["mem"] = int.from_bytes(rec[REC.size:], "big")
                out.append(d)
        return out


def pack(index: int, c: dict) -> bytes:
    vec = b"".join(c.get(k, 0).to_bytes(16, "big") for k in ("vd", "va", "vb", "vc"))
    return REC.pack(index, c.get("cr", 0), c.get("fpscr", 0), c.get("vscr", 0x00010000), c.get("xer", 0),
                    c.get("rd", 0), c.get("ra", 0), c.get("rb", 0), c.get("rc", 0),
                    c.get("fd", 0), c.get("fa", 0), c.get("fb", 0), c.get("fc", 0), 0, c.get("memflags", 0), vec)


def unpack(rec: bytes) -> dict:
    f = REC.unpack(rec)
    if f[0] != 0:
        raise SystemExit("console refused an op index (table mismatch?)")
    d = {"cr": f[1], "fpscr": f[2], "vscr": f[3], "xer": f[4], "rd": f[5], "ra": f[6], "rb": f[7], "rc": f[8],
         "fd": f[9], "fa": f[10], "fb": f[11], "fc": f[12], "word": f[13], "memcrc": f[14]}
    v = f[15]
    for i, k in enumerate(("vd", "va", "vb", "vc")):
        d[k] = int.from_bytes(v[i * 16:(i + 1) * 16], "big")
    return d


# ------------------------------------------------------------------ inputs

F32_EDGE, F64_EDGE, INT_EDGE = list(T.F32_EDGE), list(T.F64_EDGE), list(T.INT_EDGE)


def f32_bits(x: float) -> int:
    return struct.unpack(">I", struct.pack(">f", x))[0]


def f64_bits(x: float) -> int:
    return struct.unpack(">Q", struct.pack(">d", x))[0]


def rand_f32(rng: random.Random) -> int:
    r = rng.random()
    if r < 0.15:
        return rng.choice(F32_EDGE)
    if r < 0.35:
        return rng.getrandbits(32)
    if r < 0.45:
        return rng.getrandbits(23) | (rng.getrandbits(1) << 31)  # denormals
    mag = 10.0 ** rng.uniform(-6, 6)
    return f32_bits(math.copysign(mag, rng.random() - 0.5))


def rand_f64(rng: random.Random, single: bool) -> int:
    if single:  # single-precision ops need single-representable inputs (Power ISA)
        b = rand_f32(rng)
        return f64_bits(struct.unpack(">f", struct.pack(">I", b))[0])
    r = rng.random()
    if r < 0.15:
        return rng.choice(F64_EDGE)
    if r < 0.35:
        return rng.getrandbits(64)
    mag = 10.0 ** rng.uniform(-12, 12)
    return f64_bits(math.copysign(mag, rng.random() - 0.5))


def rand_int(rng: random.Random) -> int:
    r = rng.random()
    if r < 0.3:
        return rng.choice(INT_EDGE)
    if r < 0.6:
        return rng.getrandbits(32)
    return rng.getrandbits(64)


def rand_vec(rng: random.Random) -> int:
    if rng.random() < 0.2:
        return rng.getrandbits(128)
    v = 0
    for _ in range(4):
        v = (v << 32) | rand_f32(rng)
    return v


def make_cases(op: T.Op, n: int, rng: random.Random, fpscr: int, vscr: int) -> list[dict]:
    single = bool(op.cls & T.FPU) and (op.word >> 26) == 59  # primary opcode 59: single precision
    cases = []
    for _ in range(n):
        c: dict = {"key": op.key, "fpscr": fpscr, "vscr": vscr}
        if op.cls & T.VEC:
            for k in ("vd", "va", "vb", "vc"):
                c[k] = rand_vec(rng)
        if op.cls & T.FPU:
            for k in ("fd", "fa", "fb", "fc"):
                c[k] = rand_f64(rng, single)
        if op.cls & T.GPR:
            for k in ("rd", "ra", "rb", "rc"):
                c[k] = rand_int(rng)
        if op.cls & T.MEM:
            # A random buffer (with edge values: the float and integer edge tables' bytes appear often), a random
            # offset, every other one aligned. Unaligned integer accesses only with ORACLE_UNALIGNED=1: whether the
            # 360 takes an alignment exception for them is what that run finds out (see the test plan).
            mem = bytearray(rng.getrandbits(8) for _ in range(SCRATCH))
            for _ in range(8):
                v = rng.choice(F32_EDGE).to_bytes(4, "big") if rng.random() < 0.5 else rng.choice(F64_EDGE).to_bytes(8, "big")
                at = rng.randrange(0, SCRATCH - len(v) + 1, len(v))
                mem[at:at + len(v)] = v
            c["mem"] = int.from_bytes(mem, "big")
            off = rng.randrange(SCRATCH)
            c["rb"] = off & ~15 if rng.random() < 0.5 else off
            c["ra"] = 0
            c["memflags"] = 1 if os.environ.get("ORACLE_UNALIGNED") == "1" else 0
        cases.append(c)
    return cases


def relevant(op: T.Op) -> tuple[str, ...]:
    keys: list[str] = []
    if op.cls & T.VEC:
        keys += ["vd", "vscr"]
    if op.cls & T.FPU:
        keys += ["fd", "fpscr"]
    if op.cls & T.GPR:
        keys += ["rd", "xer"]
    if op.cls & T.CR:
        keys += ["cr"]
    if op.cls & T.MEM:
        keys += ["mem", "rb"]
    return tuple(keys)


def pick_ops(target: str, pattern: str, imm: str | None) -> list[T.Op]:
    ops = [o for o in T.table(target) if fnmatch.fnmatchcase(o.name, pattern)]
    if imm:
        want = tuple(int(x, 0) for x in imm.split(","))
        ops = [o for o in ops if o.imm == want]
    if not ops:
        raise SystemExit(f"no op in the {target} table matches {pattern!r}" + (f" with imm {imm}" if imm else ""))
    return ops


# ------------------------------------------------------------------ self test

def vec(*lanes: float) -> int:
    v = 0
    for x in lanes:
        v = (v << 32) | f32_bits(x)
    return v


BYTES_0_15 = int.from_bytes(bytes(range(16)), "big")
BYTES_16_31 = int.from_bytes(bytes(range(16, 32)), "big")

# (op key, inputs, {output: expected}, mask per output or None, note)
SELFTEST = [
    ("fadd", {"fa": f64_bits(1.5), "fb": f64_bits(2.25)}, {"fd": f64_bits(3.75)}, None, "architecture"),
    ("fmadd", {"fa": f64_bits(1 + 2.0 ** -30), "fc": f64_bits(1 - 2.0 ** -30), "fb": f64_bits(-1.0)},
     {"fd": f64_bits(-(2.0 ** -60))}, None, "one rounding (two roundings give 0)"),
    ("fctiwz", {"fb": f64_bits(3e9)}, {"fd": 0x7FFFFFFF}, {"fd": 0xFFFFFFFF}, "saturates (low word)"),
    ("fdiv", {"fa": f64_bits(1.0), "fb": 0}, {"fd": 0x7FF0000000000000, "fpscr": 0x04000000},
     {"fpscr": 0x04000000}, "1/0 = +inf, FPSCR[ZX]"),
    ("addc.", {"ra": 0xFFFFFFFFFFFFFFFF, "rb": 1}, {"rd": 0, "xer": 0x20000000, "cr": 0x20000000},
     {"xer": 0x20000000, "cr": 0xF0000000}, "carry out, CR0 = EQ"),
    ("cntlzw.", {"ra": 0x00100000}, {"rd": 11}, None, "architecture"),
    ("vaddfp", {"va": vec(1, 1, 1, 1), "vb": vec(2, 2, 2, 2)}, {"vd": vec(3, 3, 3, 3)}, None, "architecture"),
    ("vmaddfp", {"va": vec(2, 3, 4, 5), "vc": vec(10, 10, 10, 10), "vb": vec(0.5, 1.5, 2.5, 3.5)},
     {"vd": vec(20.5, 31.5, 42.5, 53.5)}, None, "vD = vA*vC + vB"),
    ("vperm", {"va": BYTES_0_15, "vb": BYTES_16_31, "vc": BYTES_0_15}, {"vd": BYTES_0_15}, None, "identity"),
    ("vsldoi:4", {"va": BYTES_0_15, "vb": BYTES_16_31},
     {"vd": int.from_bytes(bytes(range(4, 20)), "big")}, None, "architecture"),
    ("vspltisw:31", {}, {"vd": (1 << 128) - 1}, None, "SIMM -1"),
    # VMX128: no public specification; these follow Xenia's and binutils' reading. A miss is a finding.
    ("vaddfp128", {"va": vec(1, 1, 1, 1), "vb": vec(2, 2, 2, 2)}, {"vd": vec(3, 3, 3, 3)}, None, "VMX128"),
    ("vmulfp128", {"va": vec(2, 3, 4, 5), "vb": vec(10, 10, 10, 10)}, {"vd": vec(20, 30, 40, 50)}, None, "VMX128"),
    ("vmaddfp128", {"vd": vec(1, 1, 1, 1), "va": vec(2, 3, 4, 5), "vb": vec(10, 10, 10, 10)},
     {"vd": vec(21, 31, 41, 51)}, None, "VMX128: vD = vA*vB + vD"),
    ("vmsum4fp128", {"va": vec(1, 2, 3, 4), "vb": vec(1, 1, 1, 1)}, {"vd": vec(10, 10, 10, 10)}, None, "VMX128 dot4"),
    ("vmsum3fp128", {"va": vec(1, 2, 3, 4), "vb": vec(1, 1, 1, 1)}, {"vd": vec(6, 6, 6, 6)}, None, "VMX128 dot3"),
    ("vsldoi128:4", {"va": BYTES_0_15, "vb": BYTES_16_31},
     {"vd": int.from_bytes(bytes(range(4, 20)), "big")}, None, "VMX128"),
    ("vrlimi128:8:0", {"vd": 0, "vb": 0x11111111222222223333333344444444},
     {"vd": 0x11111111000000000000000000000000}, None, "VMX128 per Xenia: IMM 8 = lane x"),
]


def selftest(o: Oracle) -> int:
    o.check_table()
    cases, meta = [], []
    for key, inputs, want, mask, note in SELFTEST:
        if key not in o.index:
            continue
        c = {"key": key, "vscr": 0x00010000, **inputs}
        cases.append(c)
        meta.append((key, want, mask or {}, note))
    outs = o.run(cases)
    bad = 0
    for (key, want, mask, note), out in zip(meta, outs):
        fails = []
        for k, v in want.items():
            m = mask.get(k)
            got = out[k] & m if m is not None else out[k]
            exp = v & m if m is not None else v
            if got != exp:
                fails.append(f"{k}: got 0x{out[k]:x}, expected 0x{v:x}" + (f" (mask 0x{m:x})" if m is not None else ""))
        print(f"  [{'PASS' if not fails else 'FAIL'}] {o.name} {key:16s} {note}" + ("" if not fails else "\n        " + "; ".join(fails)))
        bad += bool(fails)
    print(f"{o.name} ({o.model or 'model unknown'}): {len(outs) - bad}/{len(outs)} known-answer checks passed")
    return bad


# ------------------------------------------------------------------ record / compare

def hexs(k: str, v: int) -> str:
    width = {"vd": 32, "va": 32, "vb": 32, "vc": 32, "cr": 8, "fpscr": 8, "vscr": 8, "word": 8,
             "mem": SCRATCH * 2, "memcrc": 8, "memflags": 8}.get(k, 16)
    return f"0x{v:0{width}x}"


def record(o: Oracle, ops: list[T.Op], n: int, seed: int, out_path: Path, fpscr: int, vscr: int) -> None:
    o.check_table()
    rng = random.Random(seed)
    total = 0
    with out_path.open("w", encoding="utf-8") as f:
        for op in ops:
            cases = make_cases(op, n, rng, fpscr, vscr)
            outs = o.run(cases)
            for c, r in zip(cases, outs):
                ins = {k: hexs(k, v) for k, v in c.items() if k != "key"}
                res = {k: hexs(k, r[k]) for k in relevant(op)}
                f.write(json.dumps({"target": o.target, "model": o.model, "op": op.name, "imm": list(op.imm),
                                    "word": f"0x{op.word:08x}", "in": ins, "out": res}) + "\n")
            total += len(cases)
            print(f"  {op.key:22s} {len(cases)} cases")
    print(f"{total} cases from {o.name} ({o.model}) -> {out_path}")


def compare(a: Oracle, b: Oracle, ops: list[T.Op], n: int, seed: int, fpscr: int, vscr: int, show: int = 3) -> int:
    a.check_table()
    b.check_table()
    rng = random.Random(seed)
    differing_ops = 0
    mixed = a.target != b.target
    for op in ops:
        if op.x360_only and mixed:
            continue
        cases = make_cases(op, n, rng, fpscr, vscr)
        with cf.ThreadPoolExecutor(2) as pool:  # both consoles at once
            fa, fb = pool.submit(a.run, cases), pool.submit(b.run, cases)
            ra, rb = fa.result(), fb.result()
        diffs = [(c, x, y, [k for k in relevant(op) if x[k] != y[k]]) for c, x, y in zip(cases, ra, rb)]
        diffs = [d for d in diffs if d[3]]
        if diffs:
            differing_ops += 1
            print(f"  [DIFF] {op.key:22s} {len(diffs)}/{len(cases)} cases differ")
            for c, x, y, keys in diffs[:show]:
                ins = " ".join(f"{k}={hexs(k, v)}" for k, v in c.items() if k not in ("key",) and k in
                               ("va", "vb", "vc", "vd", "fa", "fb", "fc", "ra", "rb"))
                outs = " ".join(f"{k}: {a.name} {hexs(k, x[k])} vs {b.name} {hexs(k, y[k])}" for k in keys)
                print(f"         in {ins}\n         {outs}")
        else:
            print(f"  [same] {op.key:22s} {len(cases)} cases")
    shared = sum(1 for o in ops if not (o.x360_only and mixed))
    print(f"{differing_ops} of {shared} ops differ between {a.name} ({a.model}) and {b.name} ({b.model})")
    return differing_ops


# ------------------------------------------------------------------ your own cases

CASE_FIELDS = {"vd": 128, "va": 128, "vb": 128, "vc": 128, "fd": 64, "fa": 64, "fb": 64, "fc": 64, "rd": 64, "ra": 64,
               "rb": 64, "rc": 64, "cr": 32, "fpscr": 32, "vscr": 32, "xer": 64, "mem": SCRATCH * 8, "memflags": 32}


def case_value(field: str, value) -> int:
    """One operand of a cases file as register bits. Vectors and `mem` are hex digits (0x optional); the rest are
    0x hex or decimal, and a floating-point register also takes a number such as 1.5 (stored as a double)."""
    if field not in CASE_FIELDS:
        raise ValueError(f"unknown operand {field!r} (known: {', '.join(CASE_FIELDS)})")
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{field}: {value!r} isn't a number")
    text = str(value).strip()
    if field[0] == "v" and field != "vscr" or field == "mem":
        bits = int(text.replace(" ", ""), 16)
    else:
        try:
            bits = int(text, 0)
        except ValueError:
            if field[0] != "f" or field == "fpscr":
                raise ValueError(f"{field}: {text!r} isn't a whole number") from None
            bits = f64_bits(float(text))
    if not 0 <= bits < 1 << CASE_FIELDS[field]:
        raise ValueError(f"{field}: {text} doesn't fit in {CASE_FIELDS[field]} bits")
    return bits


def run_cases_file(o: Oracle, src: Path, dst: Path, group: int) -> int:
    """Runs a JSON Lines file of {"op", "imm", "operands"} and writes one answer line per case, in order. `group` is how
    many cases go in one request. The output is flushed after every request, so when a console stops answering, the
    answers it gave are kept and the first missing one is in the request it stopped on."""
    cases = []
    for number, line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        row = json.loads(line)
        key = row["op"] + "".join(f":{int(i)}" for i in row.get("imm") or ())
        if key not in o.index:
            raise SystemExit(f"line {number}: the {o.target} table has no {key}")
        try:
            cases.append({"key": key, **{k: case_value(k, v) for k, v in (row.get("operands") or {}).items()}})
        except ValueError as e:
            raise SystemExit(f"line {number}: {e}") from None
    o.check_table()
    with dst.open("w", encoding="utf-8") as f:
        at = 0
        while at < len(cases):
            # One request holds register cases or memory cases, not both (two endpoints).
            mem = bool(o.ops[o.index[cases[at]["key"]]].cls & T.MEM)
            end = at + 1
            while end < len(cases) and end - at < group and \
                    bool(o.ops[o.index[cases[end]["key"]]].cls & T.MEM) == mem:
                end += 1
            for c, r in zip(cases[at:end], o.run(cases[at:end])):
                f.write(json.dumps({k: hexs(k, r[k]) for k in relevant(o.ops[o.index[c["key"]]])}) + "\n")
            f.flush()
            at = end
    return len(cases)


# ------------------------------------------------------------------ sweep

def _sweep_all(consoles: list[Oracle], op: T.Op, mode, seed, start, count, field, base,
               masks: dict | None = None) -> list[tuple[int, int]]:
    with cf.ThreadPoolExecutor(len(consoles)) as pool:
        futs = [pool.submit(o.sweep, op, mode, seed, start, count, field, base, masks) for o in consoles]
        return [f.result() for f in futs]


def parse_masks(text: str | None) -> dict | None:
    """--masks fpscr=0,cr=0xe0000000 -> every mask (missing ones all ones), or None when not given."""
    if not text:
        return None
    pairs = {}
    for part in text.split(","):
        k, sep, v = part.partition("=")
        if not sep:
            raise SystemExit(f"--masks: {part!r} isn't NAME=VALUE (names: {', '.join(S.MASK_KEYS)})")
        pairs[k.strip()] = v.strip()
    try:
        return S.full_masks(pairs)
    except ValueError as e:
        raise SystemExit(f"--masks: {e}")


def _masked(k: str, v: int, masks: dict | None) -> int:
    if not masks or k not in masks:
        return v
    if k == "vd":
        return (((v >> 64) & masks["vd"]) << 64) | (v & S.M64 & masks["vd"])
    return v & masks[k]


def _replay(consoles: list[Oracle], op: T.Op, mode, seed, start, count, field, base) -> tuple[list[dict], list[list[dict]]]:
    cases = [{"key": op.key, **S.gen_case(op, base, mode, seed, start + i, field)} for i in range(count)]
    with cf.ThreadPoolExecutor(len(consoles)) as pool:
        outs = list(pool.map(lambda o: o.run(cases), consoles))
    return cases, outs


def _consistency(o: Oracle, op: T.Op, mode, seed, start, field, base, n: int = 256,
                 masks: dict | None = None) -> str | None:
    """Replay n cases through /exec-bin and check the console's sweep hash matches oracle/sweep.py.
    This proves, on the real hardware and compiler, that the console generates the same inputs."""
    want, _ = o.sweep(op, mode, seed, start, n, field, base, masks)
    _, outs = _replay([o], op, mode, seed, start, n, field, base)
    got = S.sweep_hash(op, outs[0], masks)
    if got != want:
        return (f"{o.name}: the console's sweep of {op.key} hashes to 0x{want:016x}, but replaying the same cases "
                f"gives 0x{got:016x}. Its sweep generator disagrees with oracle/sweep.py; don't trust sweep results "
                f"from it (rebuild it from this folder; if it persists, please report it).")
    return None


def _bisect(consoles, op, mode, seed, start, count, field, base, found: list, limit: int,
            masks: dict | None = None) -> None:
    """Narrow a range whose hashes differ down to single cases."""
    if len(found) >= limit:
        return
    if count <= 256:
        cases, outs = _replay(consoles, op, mode, seed, start, count, field, base)
        for i, c in enumerate(cases):
            keys = [k for k in relevant(op) if len({_masked(k, o[i][k], masks) for o in outs}) > 1]
            if keys:
                found.append((start + i, c, [o[i] for o in outs], keys))
                if len(found) >= limit:
                    return
        return
    half = count // 2
    for s0, n in ((start, half), (start + half, count - half)):
        hashes = _sweep_all(consoles, op, mode, seed, s0, n, field, base, masks)
        if len({h for h, _ in hashes}) > 1:
            _bisect(consoles, op, mode, seed, s0, n, field, base, found, limit, masks)


def sweep(consoles: list[Oracle], ops: list[T.Op], mode: str, field: str | None, total: int, seed: int,
          base_in: dict, start: int = 0, show: int = 5, hashes_out: Path | None = None,
          masks: dict | None = None) -> int:
    for o in consoles:
        o.check_table()
    base = S.base_state(base_in)
    log: list[dict] = []
    differing = 0
    for op in ops:
        if op.x360_only and any(o.target != "x360" for o in consoles):
            continue
        if op.cls & T.MEM:  # the console refuses to sweep memory entries; record or compare them instead
            print(f"  [skip] {op.key}: memory instructions don't sweep (use record or compare)")
            continue
        problems = [p for p in (_consistency(o, op, mode, seed, start, field, base, masks=masks) for o in consoles)
                    if p]
        if problems:
            print(f"  [ERROR] {op.key}: " + "\n          ".join(problems))
            differing += 1
            continue
        done, chunk, secs = 0, min(total, 1 << 16), {o.name: 0.0 for o in consoles}
        found: list = []
        hash_diff = False
        while done < total:
            n = min(chunk, total - done)
            t0 = time.monotonic()
            res = _sweep_all(consoles, op, mode, seed, start + done, n, field, base, masks)
            wall = time.monotonic() - t0
            for o, (h, ms) in zip(consoles, res):
                secs[o.name] += ms / 1000.0
                entry = {"target": o.target, "console": o.name, "model": o.model, "op": op.name, "imm": list(op.imm),
                         "mode": mode, "field": field, "seed": hex(seed), "start": start + done, "count": n,
                         "hash": f"0x{h:016x}"}
                if masks:
                    entry["masks"] = {k: f"0x{masks[k]:016x}" for k in S.MASK_KEYS}
                log.append(entry)
            if len(consoles) > 1 and len({h for h, _ in res}) > 1:
                hash_diff = True
                _bisect(consoles, op, mode, seed, start + done, n, field, base, found, show, masks)
            done += n
            if wall < 1.0 and chunk < (1 << 26):  # aim for about 1-2 s per request
                chunk = min(chunk * 2, 1 << 26)
        rate = ", ".join(f"{t} {done / s:,.0f}/s" if s > 0 else f"{t} -" for t, s in secs.items())
        if found:
            differing += 1
            print(f"  [DIFF] {op.key:22s} {done:,} cases; first differences:")
            for idx, c, outs, keys in found:
                ins = " ".join(f"{k}={hexs(k, c[k])}" for k in ("va", "vb", "vc", "vd", "fa", "fb", "fc", "ra", "rb")
                               if (op.cls & T.VEC and k[0] == "v") or (op.cls & T.FPU and k[0] == "f")
                               or (op.cls & T.GPR and k[0] == "r"))
                res_txt = "; ".join(f"{k}: " + " vs ".join(f"{o.name} {hexs(k, out[k])}" for o, out in zip(consoles, outs))
                                    for k in keys)
                print(f"         case {idx}: {ins}\n           {res_txt}")
        elif hash_diff:
            differing += 1
            print(f"  [DIFF] {op.key:22s} the consoles' hashes differ, but replaying the cases gave identical "
                  f"results: the instruction may not be deterministic. Rerun to see if it repeats.")
        else:
            label = "same" if len(consoles) > 1 else "done"
            print(f"  [{label}] {op.key:22s} {done:,} cases ({rate})")
    if hashes_out:
        hashes_out.write_text("\n".join(json.dumps(x) for x in log) + "\n", encoding="utf-8")
        print(f"chunk hashes -> {hashes_out} (recompute them with oracle/sweep.py to check your own model)")
    if len(consoles) > 1:
        print(f"{differing} op(s) differ between {' and '.join(f'{o.name} ({o.model})' for o in consoles)}")
    return differing


def replay(o: Oracle, ops: list[T.Op], mode: str, field: str | None, seed: int, start: int, count: int,
           base_in: dict, out_path: Path) -> None:
    """Runs sweep cases start..start+count-1 one by one (/exec-bin) and writes them like `record` does."""
    o.check_table()
    base = S.base_state(base_in)
    total = 0
    with out_path.open("w", encoding="utf-8") as f:
        for op in ops:
            if op.cls & T.MEM:
                print(f"  [skip] {op.key}: memory instructions don't sweep")
                continue
            cases, outs = _replay([o], op, mode, seed, start, count, field, base)
            for c, r in zip(cases, outs[0]):
                ins = {k: hexs(k, v) for k, v in c.items() if k != "key"}
                res = {k: hexs(k, r[k]) for k in relevant(op)}
                f.write(json.dumps({"target": o.target, "model": o.model, "op": op.name, "imm": list(op.imm),
                                    "word": f"0x{op.word:08x}", "in": ins, "out": res}) + "\n")
            total += len(cases)
            print(f"  {op.key:22s} {len(cases)} cases (sweep cases {start}..{start + count - 1})")
    print(f"{total} cases from {o.name} ({o.model}) -> {out_path}")


# ------------------------------------------------------------------ Rust export

RUST_HEAD = """// Generated by tools/oracle_client.py rust from {src}. Do not edit.
// Real-hardware results from the {targets} instruction oracle.
// Registers: vD=v1 vA=v2 vB=v3 vC=v4, fD=f1.., rD=r5..; inputs and outputs as raw bits.

pub struct OracleCase {{
    pub target: &'static str,
    pub op: &'static str,
    pub imm: &'static [i32],
    pub vin: [u128; 4],  // vD vA vB vC before
    pub fin: [u64; 4],   // fD fA fB fC before
    pub rin: [u64; 4],   // rD rA rB rC before
    pub fpscr_in: u32,
    pub vscr_in: u32,
    pub vd: u128,
    pub fd: u64,
    pub rd: u64,
    pub cr: u32,
    pub xer: u64,
    pub fpscr: u32,
    pub vscr: u32,
}}

pub const CASES: &[OracleCase] = &[
"""


C_HEAD = """/* Generated by tools/oracle_client.py c from {src}. Do not edit.
 * Real-hardware results from the {targets} instruction oracle. Vectors are
 * big-endian 128-bit values split into hi/lo 64-bit halves. */
#pragma once
#include <stdint.h>

typedef struct {{
    const char *target, *op;
    int nimm, imm[3];
    uint64_t vin[4][2];  /* vD vA vB vC before: hi, lo */
    uint64_t fin[4];     /* fD fA fB fC before */
    uint64_t rin[4];     /* rD rA rB rC before */
    uint32_t fpscr_in, vscr_in;
    uint64_t vd[2], fd, rd, xer;
    uint32_t cr, fpscr, vscr;
}} oracle_case_t;

static const oracle_case_t ORACLE_CASES[] = {{
"""


def read_records(src: Path) -> list[dict]:
    return [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]


def to_c(src: Path, dst: Path) -> None:
    rows, targets = [], set()
    g = lambda d, k: int(d.get(k, "0x0"), 16)  # noqa: E731
    v2 = lambda x: f"{{0x{x >> 64:016x}ull, 0x{x & ((1 << 64) - 1):016x}ull}}"  # noqa: E731
    for r in read_records(src):
        targets.add(r["target"])
        i, o = r["in"], r["out"]
        imm = (r["imm"] + [0, 0, 0])[:3]
        rows.append(
            f'    {{"{r["target"]}", "{r["op"]}", {len(r["imm"])}, {{{imm[0]}, {imm[1]}, {imm[2]}}}, '
            f'{{{", ".join(v2(g(i, k)) for k in ("vd", "va", "vb", "vc"))}}}, '
            f'{{{", ".join(f"0x{g(i, k):016x}ull" for k in ("fd", "fa", "fb", "fc"))}}}, '
            f'{{{", ".join(f"0x{g(i, k):016x}ull" for k in ("rd", "ra", "rb", "rc"))}}}, '
            f'0x{g(i, "fpscr"):08x}u, 0x{g(i, "vscr"):08x}u, {v2(g(o, "vd"))}, 0x{g(o, "fd"):016x}ull, '
            f'0x{g(o, "rd"):016x}ull, 0x{g(o, "xer"):016x}ull, 0x{g(o, "cr"):08x}u, 0x{g(o, "fpscr"):08x}u, '
            f'0x{g(o, "vscr"):08x}u}},')
    text = C_HEAD.format(src=src.name, targets=" + ".join(sorted(targets))) + "\n".join(rows)
    text += "\n};\n#define ORACLE_NUM_CASES (sizeof(ORACLE_CASES) / sizeof(ORACLE_CASES[0]))\n"
    dst.write_text(text, encoding="utf-8")
    print(f"{len(rows)} cases -> {dst}")


def verify(src: Path, cmd: str, show: int = 5) -> int:
    """Feed recorded hardware cases to another program's model; report disagreements."""
    import shlex
    import subprocess
    records = read_records(src)
    proc = subprocess.Popen(shlex.split(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    assert proc.stdin and proc.stdout

    def writer():  # feed every case at once; the model answers in order (no round trip per case)
        try:
            for r in records:
                proc.stdin.write(json.dumps({"op": r["op"], "imm": r["imm"], "word": r["word"], "in": r["in"]}) + "\n")
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    threading.Thread(target=writer, daemon=True).start()
    per_op: dict[str, list[int]] = {}
    shown = 0
    for r in records:
        line = proc.stdout.readline()
        if not line:
            raise SystemExit("the model program stopped answering")
        got = json.loads(line)
        key = r["op"] + "".join(f":{x}" for x in r["imm"])
        stats = per_op.setdefault(key, [0, 0, 0])
        stats[0] += 1
        modeled = [k for k in r["out"] if k in got]
        if not modeled:
            stats[2] += 1
            continue
        bad = [k for k in modeled if int(str(got[k]), 0) != int(r["out"][k], 16)]
        if bad:
            stats[1] += 1
            if shown < show:
                shown += 1
                print(f"  [MISMATCH] {key} in {r['in']}")
                for k in bad:
                    print(f"      {k}: hardware {r['out'][k]}, model 0x{int(str(got[k]), 0):x}")
    proc.wait(timeout=10)
    total_bad = 0
    for key, (n, bad, skipped) in sorted(per_op.items()):
        state = "skipped" if skipped == n else ("ok" if not bad else f"{bad} wrong")
        print(f"  {key:24s} {n:6d} cases  {state}")
        total_bad += bad
    print(f"{sum(v[0] for v in per_op.values())} cases, {total_bad} disagree with the hardware")
    return 1 if total_bad else 0


def to_rust(src: Path, dst: Path) -> None:
    rows, targets = [], set()
    for r in read_records(src):
        targets.add(r["target"])
        i, o = r["in"], r["out"]
        g = lambda d, k: int(d.get(k, "0x0"), 16)  # noqa: E731
        rows.append(
            f'    OracleCase {{ target: "{r["target"]}", op: "{r["op"]}", imm: &{r["imm"]}, '
            f'vin: [{", ".join(hex(g(i, k)) for k in ("vd", "va", "vb", "vc"))}], '
            f'fin: [{", ".join(hex(g(i, k)) for k in ("fd", "fa", "fb", "fc"))}], '
            f'rin: [{", ".join(hex(g(i, k)) for k in ("rd", "ra", "rb", "rc"))}], '
            f'fpscr_in: {hex(g(i, "fpscr"))}, vscr_in: {hex(g(i, "vscr"))}, '
            f'vd: {hex(g(o, "vd"))}, fd: {hex(g(o, "fd"))}, rd: {hex(g(o, "rd"))}, cr: {hex(g(o, "cr"))}, '
            f'xer: {hex(g(o, "xer"))}, fpscr: {hex(g(o, "fpscr"))}, vscr: {hex(g(o, "vscr"))} }},')
    dst.write_text(RUST_HEAD.format(src=src.name, targets=" + ".join(sorted(targets))) + "\n".join(rows) + "\n];\n",
                   encoding="utf-8")
    print(f"{len(rows)} cases -> {dst}")


# ------------------------------------------------------------------ CLI

def consoles_of(args, which: str) -> list[Oracle]:
    """Every --ps3 / --x360 given (repeat them for several consoles, e.g. two 360 models).
    Keys: PS3_API_KEY / X360_API_KEY for the first, PS3_API_KEY_2 / X360_API_KEY_2 ... for the next."""
    urls = getattr(args, which) or []
    env = "PS3_API_KEY" if which == "ps3" else "X360_API_KEY"
    out = []
    for n, url in enumerate(urls, 1):
        var = env if n == 1 else f"{env}_{n}"
        key = (getattr(args, f"{which}_key") if n == 1 else "") or os.environ.get(var, "")
        if not key:
            raise SystemExit(f"{which} #{n}: set {var}" + (f" or --{which}-key" if n == 1 else ""))
        out.append(Oracle(url, key, which, which if len(urls) == 1 else f"{which}#{n}"))
    return out


def console(args, which: str) -> Oracle:
    found = consoles_of(args, which)
    if not found:
        raise SystemExit(f"--{which} URL needed")
    return found[0]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["selftest", "exec", "record", "compare", "compare-all", "sweep", "replay",
                                        "cases", "rust", "c", "verify"])
    ap.add_argument("--ps3", action="append", help="PS3 oracle URL, e.g. http://192.168.1.50:8080 (repeatable)")
    ap.add_argument("--x360", action="append",
                    help="Xbox 360 oracle URL, e.g. http://192.168.1.60:8080 (repeatable: compare 360 models)")
    ap.add_argument("--ps3-key", dest="ps3_key", default="")
    ap.add_argument("--x360-key", dest="x360_key", default="")
    ap.add_argument("--op", default="*", help="op name or pattern (fnmatch), e.g. 'v*128'")
    ap.add_argument("--imm", help="only this immediate, e.g. 5,2")
    ap.add_argument("--cases", type=int, default=200)
    ap.add_argument("--count", type=lambda x: int(x, 0), default=1 << 20, help="sweep: cases per op (default 1,048,576)")
    ap.add_argument("--start", type=lambda x: int(x, 0), default=0, help="sweep: first case index / counter value")
    ap.add_argument("--mode", choices=["random", "counter"], default="random", help="sweep: generated inputs")
    ap.add_argument("--field", choices=S.FIELDS, help="sweep --mode counter: the operand that counts")
    ap.add_argument("--hashes-out", type=Path, help="sweep: save every chunk's hash (JSON Lines)")
    ap.add_argument("--masks", help="sweep: hash only these output bits, e.g. fpscr=0,cr=0xe0000000 (names: "
                                    + ", ".join(S.MASK_KEYS) + "; missing ones are all ones)")
    ap.add_argument("--seed", type=lambda x: int(x, 0), default=1, help="sweep seed, decimal or 0x hex")
    ap.add_argument("--fpscr", type=lambda x: int(x, 0), default=0, help="FPSCR in (default 0: round to nearest)")
    ap.add_argument("--vscr", type=lambda x: int(x, 0), default=0x00010000, help="VSCR in (default NJ=1)")
    ap.add_argument("--operands", default="{}", help='exec: JSON operands, e.g. \'{"va":"4000...","vb":"..."}\'')
    ap.add_argument("--in", dest="inp", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--group", type=int, default=400, help="cases: how many cases go in one request (1 to 400)")
    ap.add_argument("--cmd", help="verify: the command that runs your model, e.g. 'python3 tools/example_model.py'")
    a = ap.parse_args(argv)

    if a.command in ("rust", "c"):
        if not a.inp or not a.out:
            raise SystemExit(f"{a.command} needs --in and --out")
        (to_rust if a.command == "rust" else to_c)(a.inp, a.out)
        return 0
    if a.command == "verify":
        if not a.inp or not a.cmd:
            raise SystemExit("verify needs --in and --cmd")
        return verify(a.inp, a.cmd)
    if a.command == "selftest":
        cons = consoles_of(a, "ps3") + consoles_of(a, "x360")
        if not cons:
            raise SystemExit("give --ps3 and/or --x360")
        return 1 if sum(selftest(o) for o in cons) else 0
    if a.command == "exec":
        w = "x360" if a.x360 else "ps3"
        payload = {"op": a.op, **json.loads(a.operands)}
        if a.imm:
            payload["imm"] = [int(x, 0) for x in a.imm.split(",")]
        print(json.dumps(console(a, w).exec_json(payload), indent=2))
        return 0
    if a.command == "record":
        w = "x360" if a.x360 else "ps3"
        if not a.out:
            raise SystemExit("record needs --out")
        record(console(a, w), pick_ops(w, a.op, a.imm), a.cases, a.seed, a.out, a.fpscr, a.vscr)
        return 0
    if a.command == "cases":
        if not a.inp or not a.out:
            raise SystemExit("cases needs --in and --out")
        o = console(a, "x360" if a.x360 else "ps3")
        n = run_cases_file(o, a.inp, a.out, max(1, min(400, a.group)))
        print(f"{n} cases from {o.name} ({o.model}) -> {a.out}")
        return 0
    if a.command == "sweep":
        if a.mode == "counter" and not a.field:
            raise SystemExit("--mode counter needs --field (vb, fb, ra, ...)")
        cons = consoles_of(a, "ps3") + consoles_of(a, "x360")
        if not cons:
            raise SystemExit("give --ps3 and/or --x360 (each can be repeated)")
        ops = pick_ops("x360" if all(o.target == "x360" for o in cons) else "ps3", a.op, a.imm)
        base = json.loads(a.operands)
        base.setdefault("fpscr", a.fpscr)
        base.setdefault("vscr", a.vscr)
        return 1 if sweep(cons, ops, a.mode, a.field, a.count, a.seed, base, a.start, hashes_out=a.hashes_out,
                          masks=parse_masks(a.masks)) else 0
    if a.command == "replay":
        if a.mode == "counter" and not a.field:
            raise SystemExit("--mode counter needs --field (vb, fb, ra, ...)")
        if not a.out:
            raise SystemExit("replay needs --out")
        if a.count > 1 << 16:
            raise SystemExit("replay runs cases one by one: --count at most 65536 (use sweep for more)")
        w = "x360" if a.x360 else "ps3"
        base = json.loads(a.operands)
        base.setdefault("fpscr", a.fpscr)
        base.setdefault("vscr", a.vscr)
        replay(console(a, w), pick_ops(w, a.op, a.imm), a.mode, a.field, a.seed, a.start, a.count, base, a.out)
        return 0
    cons = consoles_of(a, "ps3") + consoles_of(a, "x360")
    if len(cons) != 2:
        raise SystemExit("compare needs exactly two consoles: --ps3 and --x360, or --x360 twice (two 360 models)")
    first, second = cons
    table = "x360" if first.target == second.target == "x360" else "ps3"
    if a.command == "compare-all":
        bad = selftest(first) + selftest(second)
        compare(first, second, T.table(table), a.cases, a.seed, a.fpscr, a.vscr)
        return 1 if bad else 0
    first.check_table()
    second.check_table()
    compare(first, second, pick_ops(table, a.op, a.imm), a.cases, a.seed, a.fpscr, a.vscr)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:  # output piped into head, less, ...: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
