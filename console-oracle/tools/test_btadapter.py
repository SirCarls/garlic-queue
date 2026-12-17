#!/usr/bin/env python3
"""Tests for oracle/btadapter.c (the Bluetooth adapter link), run on the PC.

Builds btadapter.c into a shared library with gcc and plays the other side: the
USB Bluetooth adapter (answers HCI commands, hands out ACL buffers) and the PC's
Bluetooth stack connecting to the serial channel the way Linux and Windows do
(L2CAP connection to PSM 3, configuration both ways, RFCOMM SABM on DLCI 0,
parameter negotiation with credit-based flow control, SABM on the data channel,
modem status, data, credits, disconnection).

The PC side here is written from the specifications on its own (not from
btadapter.c), and checked against known frames: the RFCOMM frames of a real
connection start 03 3F 01 1C (SABM on DLCI 0) and the reply is 03 73 01 D7 (UA).

    python3 tools/test_btadapter.py
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "oracle" / "btadapter.c"


def fcs(data: bytes) -> int:
    """TS 07.10 frame check, computed bit by bit from the polynomial (reflected 0x07)."""
    crc = 0xFF
    for byte in data:
        for i in range(8):
            bit = (byte >> i) & 1
            if (crc & 1) ^ bit:
                crc = (crc >> 1) ^ 0xE0
            else:
                crc >>= 1
    return 0xFF - crc


def ea_len(n: int) -> bytes:
    return bytes([(n << 1) | 1]) if n <= 127 else bytes([(n & 0x7F) << 1, n >> 7])


def rfc(addr: int, ctrl: int, data: bytes = b"", credits: int | None = None) -> bytes:
    head = bytes([addr, ctrl]) + ea_len(len(data))
    span = head[:2] if (ctrl & 0xEF) == 0xEF else head
    c = bytes([credits]) if credits is not None else b""
    return head + c + data + bytes([fcs(span)])


def parse_rfc(f: bytes) -> dict:
    addr, ctrl = f[0], f[1]
    if f[2] & 1:
        n, h = f[2] >> 1, 3
    else:
        n, h = (f[2] >> 1) | (f[3] << 7), 4
    kind = ctrl & 0xEF
    span = f[:2] if kind == 0xEF else f[:h]
    credits = None
    if kind == 0xEF and ctrl & 0x10 and addr >> 2:
        credits = f[h]
        h += 1
    assert len(f) == h + n + 1, f"frame length {len(f)} != {h + n + 1}: {f.hex()}"
    assert f[-1] == fcs(span), f"bad FCS in {f.hex()}"
    return {"dlci": addr >> 2, "cr": (addr >> 1) & 1, "kind": kind, "pf": bool(ctrl & 0x10),
            "data": f[h:h + n], "credits": credits}


SEND = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t)
WAIT = ctypes.CFUNCTYPE(None)
NOW = ctypes.CFUNCTYPE(ctypes.c_uint32)


class HW(ctypes.Structure):
    _fields_ = [("send_cmd", SEND), ("send_acl", SEND), ("wait", WAIT), ("now_ms", NOW)]


class Sim:
    """The adapter and the PC, around one loaded copy of btadapter.c."""

    HANDLE = 0x000B
    PC = bytes([0x66, 0x55, 0x44, 0x33, 0x22, 0x11])

    def __init__(self, lib, acl_len=64, acl_num=2, answer_init=True):
        self.lib = lib
        self.acl_len, self.acl_num = acl_len, acl_num
        self.answer_init = answer_init
        self.cmds: list[tuple[int, bytes]] = []
        self.acl_out: list[tuple[int, int, bytes]] = []   # (handle, pb, data)
        self.l2_out: list[tuple[int, bytes]] = []         # whole L2CAP frames from the console
        self.partial = b""
        self.clock = 1000
        self.on_wait = self.complete_packets   # the adapter sends while the console waits
        self.hw = HW(SEND(self._send_cmd), SEND(self._send_acl), WAIT(self._wait), NOW(self._now))

    # -- the adapter
    def _now(self):
        return self.clock

    def _wait(self):
        self.clock += 1
        if self.on_wait:
            self.on_wait()

    def event(self, code: int, params: bytes, split: int = 0):
        b = bytes([code, len(params)]) + params
        if split:
            for i in range(0, len(b), split):
                self.lib.bta_rx_event_bytes(b[i:i + split], len(b[i:i + split]))
        else:
            self.lib.bta_rx_event_bytes(b, len(b))

    def _send_cmd(self, p, n):
        b = bytes(p[:n])
        op, plen = int.from_bytes(b[:2], "little"), b[2]
        assert plen == n - 3
        self.cmds.append((op, b[3:]))
        if not self.answer_init:
            return 0
        ret = b"\x00"
        if op == 0x1005:
            ret = b"\x00" + self.acl_len.to_bytes(2, "little") + b"\x40" + self.acl_num.to_bytes(2, "little") + b"\x08\x00"
        elif op == 0x1009:
            ret = b"\x00" + bytes([0x13, 0x71, 0xDA, 0x7D, 0x1A, 0x00])
        if op in (0x0409, 0x040A):
            self.event(0x0F, b"\x00\x01" + op.to_bytes(2, "little"))
        else:
            self.event(0x0E, b"\x01" + op.to_bytes(2, "little") + ret)
        return 0

    def _send_acl(self, p, n):
        b = bytes(p[:n])
        h = int.from_bytes(b[:2], "little")
        handle, pb = h & 0xFFF, h >> 12
        ln = int.from_bytes(b[2:4], "little")
        assert ln == n - 4 and ln <= self.acl_len, (ln, n, self.acl_len)
        assert handle == self.HANDLE
        self.acl_out.append((handle, pb, b[4:]))
        if pb == 0x2:
            self.partial = b[4:]
        else:
            assert pb == 0x1, pb
            self.partial += b[4:]
        if len(self.partial) >= 4 and len(self.partial) == 4 + int.from_bytes(self.partial[:2], "little"):
            self.l2_out.append((int.from_bytes(self.partial[2:4], "little"), self.partial[4:]))
            self.partial = b""
        self.outstanding = getattr(self, "outstanding", 0) + 1
        assert self.outstanding <= self.acl_num, "more ACL packets than the adapter has buffers"
        return 0

    def complete_packets(self):
        """The adapter finished sending: Number Of Completed Packets."""
        k = getattr(self, "outstanding", 0)
        if k:
            self.outstanding = 0
            self.event(0x13, b"\x01" + self.HANDLE.to_bytes(2, "little") + k.to_bytes(2, "little"))

    # -- the PC
    def acl_in(self, l2: bytes, frag: int = 27, split: int = 0):
        first = True
        for i in range(0, len(l2), frag):
            part = l2[i:i + frag]
            hdr = (self.HANDLE | ((0x2 if first else 0x1) << 12)).to_bytes(2, "little") + len(part).to_bytes(2, "little")
            pkt = hdr + part
            if split:
                for j in range(0, len(pkt), split):
                    self.lib.bta_rx_acl_bytes(pkt[j:j + split], len(pkt[j:j + split]))
            else:
                self.lib.bta_rx_acl_bytes(pkt, len(pkt))
            first = False

    def l2cap(self, cid: int, payload: bytes, **kw):
        self.acl_in(len(payload).to_bytes(2, "little") + cid.to_bytes(2, "little") + payload, **kw)

    def sig(self, code: int, ident: int, data: bytes):
        self.l2cap(1, bytes([code, ident]) + len(data).to_bytes(2, "little") + data)

    def poll(self, times: int = 3):
        for _ in range(times):
            self.lib.bta_poll()
            self.complete_packets()

    def take(self):
        out, self.l2_out = self.l2_out, []
        return out

    def sigs(self, frames):
        res = []
        for cid, p in frames:
            if cid != 1:
                continue
            while p:
                n = int.from_bytes(p[2:4], "little")
                res.append((p[0], p[1], p[4:4 + n]))
                p = p[4 + n:]
        return res


class BtAdapterTest(unittest.TestCase):
    lib = None
    tmp = None

    @classmethod
    def setUpClass(cls):
        if not shutil.which("gcc"):
            raise unittest.SkipTest("gcc not found")
        cls.tmp = tempfile.mkdtemp()
        so = os.path.join(cls.tmp, "btadapter.so")
        subprocess.run(["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-O1", "-g", "-fsanitize=undefined",
                        "-fno-sanitize-recover", "-shared", "-fPIC", "-o", so, str(SRC)], check=True)
        cls.lib = ctypes.CDLL(so)
        for fn in ("bta_rx_event_bytes", "bta_rx_acl_bytes"):
            getattr(cls.lib, fn).argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        cls.lib.bta_write.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        cls.lib.bta_read.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        cls.lib.bta_read.restype = ctypes.c_size_t
        cls.lib.bta_status.restype = ctypes.c_char_p
        cls.lib.bta_start.argtypes = [ctypes.POINTER(HW), ctypes.c_char_p, ctypes.c_char_p]

    @classmethod
    def tearDownClass(cls):
        if cls.tmp:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def status(self):
        return self.lib.bta_status().decode()

    def read_all(self):
        buf = ctypes.create_string_buffer(65536)
        n = self.lib.bta_read(buf, len(buf))
        return buf.raw[:n]

    def start(self, **kw):
        sim = Sim(self.lib, **kw)
        self.sim = sim
        self.lib.bta_start(ctypes.byref(sim.hw), b"PS3 oracle", b"4821")
        sim.poll()
        return sim

    def connect(self, sim, mtu=1013, frag=27):
        sim.event(0x04, Sim.PC + b"\x0c\x01\x1a" + b"\x01")
        sim.poll()
        accept = [c for c in sim.cmds if c[0] == 0x0409]
        self.assertEqual(accept[-1][1], Sim.PC + b"\x01")
        sim.event(0x03, b"\x00" + Sim.HANDLE.to_bytes(2, "little") + Sim.PC + b"\x01\x00")
        sim.poll()
        self.assertIn("11:22:33:44:55:66 connected", self.status())
        # L2CAP: information request, connection, configuration both ways
        sim.sig(0x0A, 1, b"\x02\x00")
        sim.poll()
        (code, ident, data), = sim.sigs(sim.take())
        self.assertEqual((code, ident, data), (0x0B, 1, b"\x02\x00\x00\x00" + b"\x00" * 4))
        sim.sig(0x02, 2, b"\x03\x00\x41\x00")
        sim.poll()
        got = sim.sigs(sim.take())
        self.assertEqual(got[0], (0x03, 2, b"\x40\x00\x41\x00\x00\x00\x00\x00"))
        self.assertEqual(got[1][0], 0x04)
        self.assertEqual(got[1][2][:4], b"\x41\x00\x00\x00")
        self.assertEqual(got[1][2][4:], b"\x01\x02\x00\x04")
        sim.sig(0x05, got[1][1], b"\x40\x00\x00\x00\x00\x00")
        sim.sig(0x04, 3, b"\x40\x00\x00\x00" + b"\x01\x02" + mtu.to_bytes(2, "little"))
        sim.poll()
        (code, ident, data), = sim.sigs(sim.take())
        self.assertEqual((code, ident, data), (0x05, 3, b"\x41\x00\x00\x00\x00\x00"))
        # RFCOMM: the multiplexer
        sabm0 = rfc(0x03, 0x3F)
        self.assertEqual(sabm0, bytes.fromhex("033f011c"))
        sim.l2cap(0x40, sabm0)
        sim.poll()
        (cid, ua), = sim.take()
        self.assertEqual((cid, ua), (0x41, bytes.fromhex("037301d7")))
        # parameter negotiation for DLCI 2 (server channel 1): credit flow, 7 credits for the console
        pn = bytes([0x83, 0x11, 0x02, 0xF0, 0x07, 0x00]) + (1013).to_bytes(2, "little") + b"\x00\x07"
        sim.l2cap(0x40, rfc(0x03, 0xEF, pn), frag=frag)
        sim.poll()
        (cid, f), = sim.take()
        r = parse_rfc(f)
        self.assertEqual((r["dlci"], r["cr"], r["kind"]), (0, 0, 0xEF))
        d = r["data"]
        self.assertEqual(d[:2], b"\x81\x11")
        self.assertEqual(d[2], 0x02)
        self.assertEqual(d[3], 0xE0)
        n1 = int.from_bytes(d[6:8], "little")
        self.assertEqual(n1, min(1000, mtu - 6))
        self.assertEqual(d[9], 7)
        # the data channel
        sim.l2cap(0x40, rfc(0x0B, 0x3F))
        sim.poll()
        frames = [parse_rfc(f) for _, f in sim.take()]
        self.assertEqual((frames[0]["dlci"], frames[0]["cr"], frames[0]["kind"], frames[0]["pf"]), (2, 1, 0x63, True))
        msc = frames[1]
        self.assertEqual(msc["dlci"], 0)
        self.assertEqual(msc["data"][:2], b"\xe3\x05")
        self.assertEqual(msc["data"][2], (2 << 2) | 3)
        sim.l2cap(0x40, rfc(0x03, 0xEF, bytes([0xE3, 0x05, 0x0B, 0x8D])))
        sim.l2cap(0x40, rfc(0x03, 0xEF, bytes([0xE1, 0x05, 0x0B, 0x8D])))
        sim.poll()
        (cid, f), = sim.take()
        self.assertEqual(parse_rfc(f)["data"], bytes([0xE1, 0x05, 0x0B, 0x8D]))
        self.assertEqual(self.lib.bta_ready(), 1)
        self.assertIn("linked to PC 11:22:33:44:55:66", self.status())
        return n1

    def test_fcs_known_frames(self):
        self.assertEqual(fcs(bytes([0x03, 0x3F, 0x01])), 0x1C)
        self.assertEqual(fcs(bytes([0x03, 0x73, 0x01])), 0xD7)

    def test_start_up(self):
        sim = self.start()
        ops = [op for op, _ in sim.cmds]
        self.assertEqual(ops, [0x0C03, 0x1005, 0x1009, 0x0C13, 0x0C24, 0x0C1A])
        name = dict(sim.cmds)[0x0C13]
        self.assertEqual(len(name), 248)
        self.assertTrue(name.startswith(b"PS3 oracle\x00"))
        self.assertEqual(dict(sim.cmds)[0x0C1A], b"\x03")
        self.assertIn("ready at 00:1A:7D:DA:71:13 (PIN 4821)", self.status())

    def test_no_answer_fails_after_retries(self):
        sim = self.start(answer_init=False)
        for _ in range(6):
            sim.clock += 2500
            sim.poll(1)
        self.assertIn("didn't answer", self.status())
        self.assertEqual([op for op, _ in sim.cmds], [0x0C03] * 4)

    def test_events_split_across_usb_packets(self):
        sim = Sim(self.lib)
        self.sim = sim
        # answer through 1-byte pieces, as an interrupt endpoint may cut them
        orig = sim.event
        sim.event = lambda code, params, split=0: orig(code, params, split=1)
        self.lib.bta_start(ctypes.byref(sim.hw), b"x", b"0000")
        sim.poll()
        self.assertIn("ready at", self.status())

    def test_full_session(self):
        sim = self.start()
        n1 = self.connect(sim)
        # data from the PC, with credits for the console, cut into odd USB pieces
        sim.l2cap(0x40, rfc(0x0B, 0xFF, b"GET / HTTP/1.1\r\n", credits=3), split=5)
        sim.poll()
        self.assertEqual(self.read_all(), b"GET / HTTP/1.1\r\n")
        # a big reply: 7 + 3 credits, frames no larger than N1, many ACL fragments
        payload = bytes(range(256)) * 30
        given = []

        def refill():
            given.append(1)
            sim.complete_packets()
        sim.on_wait = refill
        self.assertEqual(self.lib.bta_write(payload, len(payload)), 0)
        frames = [parse_rfc(f) for _, f in sim.take()]
        data = [f for f in frames if f["dlci"] == 2 and f["kind"] == 0xEF]
        self.assertTrue(all(len(f["data"]) <= n1 for f in data))
        self.assertEqual(b"".join(f["data"] for f in data), payload)
        self.assertEqual(data[0]["cr"], 0)
        self.assertEqual(len(data), -(-len(payload) // n1))
        self.assertLessEqual(len(data), 10)
        # out of credits: the next write waits until the PC gives some
        sent_before = len(data)

        def give_credit():
            sim.complete_packets()
            sim.l2cap(0x40, rfc(0x0B, 0xFF, b"", credits=2))
            sim.on_wait = sim.complete_packets
        sim.on_wait = give_credit
        self.assertEqual(self.lib.bta_write(b"x" * (2 * n1 + 1), 2 * n1 + 1), 0)
        frames = [parse_rfc(f) for _, f in sim.take()]
        self.assertEqual(len([f for f in frames if f["dlci"] == 2]), 3)
        self.assertGreater(sent_before, 0)
        # the PC sends until the console's credits run low: the console gives more
        sim.on_wait = sim.complete_packets
        for i in range(5):
            sim.l2cap(0x40, rfc(0x0B, 0xEF, bytes([65 + i]) * 100))
        sim.poll()
        self.assertEqual(len(self.read_all()), 500)
        sim.poll()
        frames = [parse_rfc(f) for _, f in sim.take()]
        credit = [f for f in frames if f["dlci"] == 2 and f["credits"]]
        self.assertTrue(credit, frames)
        self.assertEqual(credit[0]["data"], b"")
        # a frame with a bad check is ignored
        bad = bytearray(rfc(0x0B, 0xEF, b"zz"))
        bad[-1] ^= 0xFF
        sim.l2cap(0x40, bytes(bad))
        sim.poll()
        self.assertEqual(self.read_all(), b"")
        # closing: DISC on the channel, L2CAP disconnection, then the link drops
        sim.l2cap(0x40, rfc(0x0B, 0x53))
        sim.poll()
        (cid, f), = sim.take()
        self.assertEqual(parse_rfc(f)["kind"], 0x63)
        self.assertEqual(self.lib.bta_ready(), 0)
        sim.sig(0x06, 9, b"\x40\x00\x41\x00")
        sim.poll()
        self.assertEqual(sim.sigs(sim.take()), [(0x07, 9, b"\x40\x00\x41\x00")])
        sim.event(0x05, b"\x00" + Sim.HANDLE.to_bytes(2, "little") + b"\x13")
        sim.poll()
        self.assertIn("ready at", self.status())
        # and a second PC session works the same way
        self.connect(sim)

    def test_big_request_frame_and_small_pc_mtu(self):
        sim = self.start(acl_len=27, acl_num=1)
        n1 = self.connect(sim, mtu=300, frag=10)
        self.assertEqual(n1, 294)
        sim.on_wait = sim.complete_packets
        body = b"A" * 294
        sim.l2cap(0x40, rfc(0x0B, 0xEF, body), frag=17, split=3)
        sim.poll()
        self.assertEqual(self.read_all(), body)
        self.assertEqual(self.lib.bta_write(b"B" * 600, 600), 0)
        for cid, f in sim.take():
            self.assertLessEqual(len(f), 300)

    def test_refusals(self):
        sim = self.start()
        self.connect(sim)
        # a second PC while one is connected: rejected
        other = bytes([1, 2, 3, 4, 5, 6])
        sim.event(0x04, other + b"\x0c\x01\x1a\x01")
        sim.poll()
        self.assertEqual(sim.cmds[-1], (0x040A, other + b"\x0d"))
        # SDP and a second RFCOMM channel are refused, unknown signals rejected
        sim.sig(0x02, 20, b"\x01\x00\x42\x00")
        sim.sig(0x02, 21, b"\x03\x00\x43\x00")
        sim.sig(0x7E, 22, b"")
        sim.sig(0x08, 23, b"ping")
        sim.poll()
        got = sim.sigs(sim.take())
        self.assertEqual(got[0], (0x03, 20, b"\x00\x00\x42\x00\x02\x00\x00\x00"))
        self.assertEqual(got[1], (0x03, 21, b"\x00\x00\x43\x00\x04\x00\x00\x00"))
        self.assertEqual(got[2], (0x01, 22, b"\x00\x00"))
        self.assertEqual(got[3], (0x09, 23, b"ping"))
        # an unknown multiplexer command gets "not supported"
        sim.l2cap(0x40, rfc(0x03, 0xEF, bytes([0xFF, 0x01])))
        sim.poll()
        (cid, f), = sim.take()
        self.assertEqual(parse_rfc(f)["data"], bytes([0x11, 0x03, 0xFF]))

    def test_pairing(self):
        sim = self.start()
        sim.event(0x17, Sim.PC)
        sim.poll()
        self.assertEqual(sim.cmds[-1], (0x040C, Sim.PC))
        sim.event(0x16, Sim.PC)
        sim.poll()
        self.assertEqual(sim.cmds[-1], (0x040D, Sim.PC + b"\x04" + b"4821" + b"\x00" * 12))
        key = bytes(range(16))
        sim.event(0x18, Sim.PC + key + b"\x00")
        sim.event(0x17, Sim.PC)
        sim.poll()
        self.assertEqual(sim.cmds[-1], (0x040B, Sim.PC + key))

    def test_ertm_refused(self):
        sim = self.start()
        sim.event(0x04, Sim.PC + b"\x0c\x01\x1a\x01")
        sim.event(0x03, b"\x00" + Sim.HANDLE.to_bytes(2, "little") + Sim.PC + b"\x01\x00")
        sim.sig(0x02, 2, b"\x03\x00\x41\x00")
        sim.poll()
        sim.take()
        sim.sig(0x04, 3, b"\x40\x00\x00\x00" + b"\x04\x09" + b"\x03" + b"\x00" * 8)
        sim.poll()
        (code, ident, data), = sim.sigs(sim.take())
        self.assertEqual((code, ident), (0x05, 3))
        self.assertEqual(data[4:6], b"\x01\x00")
        self.assertEqual(data[6:8], b"\x04\x09")
        self.assertEqual(data[8], 0)


SHIM = r"""
#include "link.h"
#include <string.h>
static link_t l;
static uint8_t req[70000], rep[70000];
static int (*out)(const uint8_t *, size_t);
static int wr(const uint8_t *p, size_t n) { return out(p, n); }
void shim_init(int (*w)(const uint8_t *, size_t)) { out = w; link_init(&l, wr, req, sizeof(req) - 1, rep, sizeof(rep)); }
/* Feeds bytes; answers each whole request with its own bytes as the body. */
void shim_feed(const uint8_t *p, size_t n) {
    size_t off = 0;
    while (off < n) {
        size_t used = 0;
        int ready = link_feed(&l, p + off, n - off, &used);
        off += used;
        if (ready) {
            static const char h[] = "HTTP/1.1 200 OK\r\n\r\n";
            link_reply(&l, (const uint8_t *)h, sizeof(h) - 1, l.req, l.req_len);
        }
    }
}
"""


class BridgeOverSocketTest(unittest.TestCase):
    """tools/usb_bridge.py's Link on a socket (as for the Bluetooth adapter link) against oracle/link.c."""

    def test_round_trip(self):
        if not shutil.which("gcc"):
            self.skipTest("gcc not found")
        import socket
        import threading
        sys.dont_write_bytecode = True  # leaves no __pycache__ in tools/
        sys.path.insert(0, str(ROOT / "tools"))
        import usb_bridge
        tmp = tempfile.mkdtemp()
        try:
            shim = os.path.join(tmp, "shim.c")
            with open(shim, "w") as f:
                f.write(SHIM)
            so = os.path.join(tmp, "shim.so")
            subprocess.run(["gcc", "-std=c99", "-O1", "-shared", "-fPIC", "-I", str(ROOT / "oracle"), "-o", so, shim,
                            str(ROOT / "oracle" / "link.c")], check=True)
            lib = ctypes.CDLL(so)
            pc, console = socket.socketpair()
            WR = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t)

            def write(p, n):
                console.sendall(bytes(p[:n]))
                return 0
            keep = WR(write)
            lib.shim_init(keep)
            lib.shim_feed.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
            stop = threading.Event()

            def run():
                console.settimeout(0.2)
                while not stop.is_set():
                    try:
                        b = console.recv(4096)
                    except socket.timeout:
                        continue
                    except OSError:
                        return
                    if not b:
                        return
                    lib.shim_feed(b, len(b))
            t = threading.Thread(target=run, daemon=True)
            t.start()
            pc.setblocking(False)
            link = usb_bridge.Link(pc)
            for size in (10, 3000, 40000):
                raw = b"POST /x HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % size + bytes(range(256)) * (size // 256) + b"z" * (size % 256)
                reply = link.request(raw, 10)
                self.assertEqual(reply, b"HTTP/1.1 200 OK\r\n\r\n" + raw)
            stop.set()
            pc.close()
            console.close()
            t.join(2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(unittest.main())
