"""Sweep masks and replay in the console oracle client (console-oracle/tools/oracle_client.py, oracle/sweep.py).

A stand-in console on this computer's loopback address answers /ops, /sweep and /exec-bin with a small made-up
"instruction", so the client's masks, its refusal of an older console program (which ignores masks) and `replay`
can be checked without a console. The console's own C code is checked against oracle/sweep.py separately (the same
masked hashes for vector, float, integer and compare instructions). Nothing leaves this computer.

Run from the project folder:  python -m unittest discover -s tests
"""
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
ORACLE = ROOT_DIR / "console-oracle"
KEY = "k" * 64                       # the stand-in's key (a test value, not a real one)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    writing = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writing
    return module


C = load("oracle_client_masks_test", ORACLE / "tools" / "oracle_client.py")
S, T = C.S, C.T
M64 = S.M64


def model(c):
    """The stand-in instruction: every output depends on the inputs."""
    rd = ((c["ra"] ^ c["rb"]) + 7) & M64
    return {"vd": c["va"] ^ c["vb"], "vscr": c["vscr"] | 1, "fd": (c["fa"] + c["fb"] * 3) & M64,
            "fpscr": c["fpscr"] ^ 0x1234, "rd": rd, "xer": c["xer"] ^ (0x20000000 if rd & 1 else 0),
            "cr": ((rd >> 3) ^ 0xA5) & 0xFFFFFFFF}


class StandIn(BaseHTTPRequestHandler):
    knows_masks = True
    ops = T.table("ps3")

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("X-API-Key") != KEY:
            return self.send(401, b"{}")
        if self.path == "/ops":
            return self.send(200, json.dumps({"target": "ps3", "hash": T.table_hash(self.ops),
                                              "model": "stand-in"}).encode())
        self.send(404, b"{}")

    def do_POST(self):
        if self.headers.get("X-API-Key") != KEY:
            return self.send(401, b"{}")
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/sweep":
            req = json.loads(body)
            op = next(o for o in self.ops if o.name == req["op"] and list(o.imm) == req.get("imm", []))
            base = S.base_state({k: req[k] for k in S.VKEYS + S.FKEYS + S.RKEYS + ("fpscr", "vscr", "xer", "cr")
                                 if k in req})
            given = {k: req[f"mask_{k}"] for k in S.MASK_KEYS if f"mask_{k}" in req} if self.knows_masks else {}
            seed, start, count = int(req["seed"], 0), int(req["start"]), int(req["count"])
            outs = [model(S.gen_case(op, base, req["mode"], seed, start + i, req.get("field"))) for i in range(count)]
            reply = {"op": op.name, "hash": f"0x{S.sweep_hash(op, outs, given):016x}", "ms": 1}
            if self.knows_masks:
                reply["masked"] = bool(given)
                if given:
                    reply["masks"] = {k: f"0x{v:016x}" for k, v in S.full_masks(given).items()}
            return self.send(200, json.dumps(reply).encode())
        if self.path == "/exec-bin":
            out = b""
            for k in range(0, len(body), 160):
                record = bytearray(body[k:k + 160])
                record[0:4] = b"\0\0\0\0"         # the request carries the op index; unpack reads a reply
                d = C.unpack(bytes(record))
                d.update(model(d))
                out += C.pack(0, d)
            return self.send(200, out, "application/octet-stream")
        self.send(404, b"{}")


class SweepMaskTests(unittest.TestCase):
    def setUp(self):
        StandIn.knows_masks = True
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.oracle = C.Oracle(f"http://127.0.0.1:{self.server.server_address[1]}", KEY, "ps3")
        self.ops = {o.key: o for o in T.table("ps3")}
        self.base = S.base_state({"fpscr": 0, "vscr": 0x10000, "xer": 0x20000000, "cr": 0x12345678})

    def test_masks_parse_and_hash_like_the_console(self):
        masks = C.parse_masks("fpscr=0,cr=0xe0000000")
        self.assertEqual(masks["fpscr"], 0)
        self.assertEqual(masks["cr"], 0xE0000000)
        self.assertEqual(masks["fd"], M64)                          # missing masks are all ones
        with self.assertRaises(SystemExit):
            C.parse_masks("nope=1")
        with self.assertRaises(SystemExit):
            C.parse_masks("fpscr")
        op = self.ops["fmadd"]
        outs = [model(S.gen_case(op, self.base, "random", 9, i)) for i in range(50)]
        self.assertEqual(S.sweep_hash(op, outs), S.sweep_hash(op, outs, S.full_masks()))
        self.assertNotEqual(S.sweep_hash(op, outs), S.sweep_hash(op, outs, {"fpscr": 0}))
        # a field masked to 0 may be missing from what a model gives
        trimmed = [{k: v for k, v in o.items() if k != "fpscr"} for o in outs]
        self.assertEqual(S.sweep_hash(op, trimmed, {"fpscr": 0}), S.sweep_hash(op, outs, {"fpscr": 0}))

    def test_a_masked_sweep_checks_and_echoes(self):
        masks = C.parse_masks("fpscr=0,fd=0xffffffff00000000")
        for key in ("fmadd", "vaddfp", "addc.", "fcmpu"):
            op = self.ops[key]
            self.assertIsNone(C._consistency(self.oracle, op, "random", 3, 0, None, self.base, 64, masks=masks), key)
            h, _ = self.oracle.sweep(op, "random", 3, 0, 64, None, self.base, masks)
            outs = [model(S.gen_case(op, self.base, "random", 3, i)) for i in range(64)]
            self.assertEqual(h, S.sweep_hash(op, outs, masks))

    def test_an_older_console_program_is_refused(self):
        StandIn.knows_masks = False
        with self.assertRaises(SystemExit) as caught:
            self.oracle.sweep(self.ops["fmadd"], "random", 3, 0, 16, None, self.base, C.parse_masks("fpscr=0"))
        self.assertIn("doesn't apply sweep masks", str(caught.exception))
        h, _ = self.oracle.sweep(self.ops["fmadd"], "random", 3, 0, 16, None, self.base)   # unmasked still works
        self.assertIsInstance(h, int)

    def test_replay_writes_the_sweep_cases(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "cases.jsonl"
            C.replay(self.oracle, [self.ops["fmadd"]], "random", None, 5, 100, 20,
                     {"fpscr": 0, "vscr": 0x10000}, out)
            rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 20)
        base = S.base_state({"fpscr": 0, "vscr": 0x10000})
        first = S.gen_case(self.ops["fmadd"], base, "random", 5, 100)
        self.assertEqual(int(rows[0]["in"]["fa"], 16), first["fa"])
        self.assertEqual(int(rows[0]["out"]["fd"], 16), model(first)["fd"])
        self.assertEqual(tuple(rows[0]["out"]), C.relevant(self.ops["fmadd"]))


if __name__ == "__main__":
    unittest.main()
