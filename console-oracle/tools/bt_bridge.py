#!/usr/bin/env python3
"""Bluetooth link to the PS3: run oracle commands (instructions, sweeps, math) over Bluetooth.

The PC pairs with the PS3 as a Bluetooth keyboard. Requests go to the PS3 as key
presses; answers come back through the keyboard's indicator lights. No plugin is
installed on the PS3 and no network is used: the PS3's own Bluetooth keyboard
support carries everything, and the oracle app (2.x or later) reads it.

This script then serves the usual oracle endpoints on this PC only
(http://127.0.0.1:8097 by default): the web page, /exec, /sweep, /exec-bin, /ops,
/ops-list, /api/status, plus /solve and /verify for math. tools/oracle_client.py,
the builder and the MCP tools work with it unchanged. The API key is still
required: by this script's local server, and by the PS3 (sent once per session).

Speed: requests are fast (about 29 bits per keyboard report, ~3-4 KB/s); answers
are slow (4 bits per light update, ~40-80 bytes/s), so answers are kept compact:
an instruction's result is 10-30 bytes (well under a second), a sweep's 16 bytes.
Big /exec-bin batches are slow; prefer sweeps over Bluetooth.

Setup (Linux with BlueZ):
  1. The builder installs its one extra library (dbus-next) into .runtime/ when you pick
     Bluetooth; by hand: .runtime/env/bin/python -m pip install dbus-next==0.2.3
  2. Let this script, not bluetoothd, take keyboard connections while it runs:
       sudo systemctl stop bluetooth
       sudo /usr/libexec/bluetooth/bluetoothd -n -P input &     (path may be /usr/lib/bluetooth/bluetoothd)
     Undo afterwards with:  sudo kill %1; sudo systemctl start bluetooth
  3. sudo -E .runtime/env/bin/python tools/bt_bridge.py --pair        (first time; root is needed for the HID ports)
     On the PS3: Settings > Accessory Settings > Manage Bluetooth Devices > Register New Device >
     Start Scanning, pick "Oracle Link Keyboard". If the PS3 shows a passkey, type it here.
  4. Start the oracle app on the PS3, then:  sudo -E .runtime/env/bin/python tools/bt_bridge.py
     The TV shows "Bluetooth link: keyboard N, key accepted".

Safety: the link only presses letters, digits and punctuation (never Enter, Esc,
F-keys except the one-time F24 announcement, lock keys or anything the PS3
system reacts to), and the oracle app takes that keyboard over completely, so
the presses never reach the TV menus or the XMB.
"""
from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "oracle"))
import ops_table as T  # noqa: E402

# ----------------------------------------------------------------- protocol
# Must match oracle/btlink.h.
CMD_HELLO, CMD_EXEC, CMD_SWEEP, CMD_BATCH, CMD_SOLVE, CMD_RESEND, CMD_PACE = b"H", b"X", b"S", b"B", b"E", b"R", b"P"
OK, ERR_REQ, ERR_AUTH, ERR_LOCKED, ERR_RETRY, ERR_OFF = 0, 1, 2, 3, 4, 5
MAGIC_KEY = 0x73          # F24
MAX_MSG = 2048
VEC, FPU, GPR, CR, XER, VSCR, FPSCR = 1, 2, 4, 8, 16, 32, 64
FPSCR_IN_MASK = 0xFFFFFF07


def key_usage(index: int) -> int:
    """The 48 data keys: a-z, 1-0, - = [ ] \\ # ; ' ` , . / (HID usages 0x04-0x27, 0x2D-0x38)."""
    return 0x04 + index if index < 36 else 0x2D + (index - 36)


def unrank6(v: int) -> list[int]:
    """The 6-key combination (indices 0..47, ascending) with combinadic rank v."""
    out = []
    for k in range(6, 0, -1):
        c = k - 1
        while math.comb(c + 1, k) <= v:
            c += 1
        out.append(c)
        v -= math.comb(c, k)
    return sorted(out)


def rank6(idx: list[int]) -> int:
    return sum(math.comb(c, i + 1) for i, c in enumerate(sorted(idx)))


START_KEY, RESUME_KEY = 0x04, 0x05   # "a" / "b" with all eight modifiers
BLOCK = 8                             # reply bytes per checked block


def encode_message(payload: bytes) -> list[tuple[int, list[int]]]:
    """Keyboard reports (modifiers, key usages) for one message: the start report, then one
    report per 29-bit symbol (report i + 1 carries symbol i)."""
    if not 0 < len(payload) <= MAX_MSG:
        raise ValueError("message size")
    frame = len(payload).to_bytes(2, "big") + payload + (zlib.crc32(len(payload).to_bytes(2, "big") + payload)
                                                         & 0xFFFFFFFF).to_bytes(4, "big")
    bits = int.from_bytes(frame, "big")
    nbits = len(frame) * 8
    chunks = -(-nbits // 29)
    bits <<= chunks * 29 - nbits                     # pad the last symbol with zeros
    reports = [(0xFF, [START_KEY])]
    for i in range(chunks):
        sym = (bits >> ((chunks - 1 - i) * 29)) & ((1 << 29) - 1)
        data6, rank = sym >> 23, sym & ((1 << 23) - 1)
        reports.append(((data6 << 2) | (i & 3), [key_usage(c) for c in unrank6(rank)]))
    return reports


def request_tag(payload: bytes) -> int:
    """The tag the PS3 puts on the answer: the low 16 bits of the message's CRC-32."""
    return zlib.crc32(len(payload).to_bytes(2, "big") + payload) & 0xFFFF


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def crc8(data: bytes, crc: int = 0) -> int:
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


class ReplyDecoder:
    """Light updates in, reply pieces out. Kana is the clock: a new nibble each time it flips.

    After the sync A 5: a 7-byte header (tag, len, crc16, crc8), then the reply in blocks of
    8 bytes, each with a crc8 over its index and bytes. `first` is the block the PS3 starts at
    (0, or what a RESEND asked for). feed() returns None, ("header", tag, length, crc),
    ("block", index, bytes), ("bad",) when a header or block doesn't check out, or ("end",)."""

    def __init__(self):
        self.clock = None
        self.reset(0)

    def reset(self, first: int = 0):
        self.state = "hunt"
        self.heard = 0                      # nibbles since the reset
        self.nib: list[int] = []
        self.first = first
        self.block = first
        self.length = 0

    @property
    def started(self) -> bool:
        """The sync has been seen and more is coming."""
        return self.state != "hunt"

    @property
    def flowing(self) -> bool:
        """Part of the header or of a block has arrived (so gaps now mean lost updates)."""
        return self.state != "hunt" and bool(self.nib)

    def feed(self, leds: int):
        clock = (leds >> 4) & 1
        if clock == self.clock:
            return None                     # the same state again: not a new nibble
        self.clock = clock
        self.heard += 1
        x = leds & 0xF
        if self.state == "hunt":
            self.nib.append(x)
            if self.nib[-2:] == [0xA, 0x5]:
                self.state, self.nib = "header", []
                return ("sync",)
            del self.nib[:-1]
            return None
        if self.state == "end":
            return None
        self.nib.append(x)
        if self.state == "header":
            if len(self.nib) < 14:
                return None
            h = bytes((self.nib[2 * i] << 4) | self.nib[2 * i + 1] for i in range(7))
            self.nib = []
            if crc8(h[:6]) != h[6] or int.from_bytes(h[2:4], "big") > 4096:
                self.state = "end"
                return ("bad",)
            self.length = int.from_bytes(h[2:4], "big")
            self.state = "block" if self.block * BLOCK < self.length else "end"
            return ("header", int.from_bytes(h[0:2], "big"), self.length, int.from_bytes(h[4:6], "big"))
        size = min(BLOCK, self.length - self.block * BLOCK)
        if len(self.nib) < 2 * size + 2:
            return None
        data = bytes((self.nib[2 * i] << 4) | self.nib[2 * i + 1] for i in range(size + 1))
        self.nib = []
        if crc8(data[:size], crc8(self.block.to_bytes(2, "big"))) != data[size]:
            self.state = "end"
            return ("bad",)
        i = self.block
        self.block += 1
        if self.block * BLOCK >= self.length:
            self.state = "end"
        return ("block", i, data[:size])


class LinkError(Exception):
    pass


class Link:
    """Request/answer over a keyboard transport (send_report, and a queue of light values)."""

    def __init__(self, transport, report_ms: float = 8.0):
        self.t = transport
        self.report_ms = report_ms
        self.led_ms = 12
        self.lock = threading.Lock()
        self.decoder = ReplyDecoder()
        self.clean = 0
        self.fast_led_ms = None
        self.announced = False

    def _send(self, payload: bytes, resume: int = 0):
        """Send a message; resume > 0 sends only the symbols from there on (after a RETRY)."""
        reports = encode_message(payload)
        if resume:
            reports = [(0xFF, [RESUME_KEY])] + reports[1 + resume:]
        for mods, keys in reports:
            self.t.send_report(mods, keys)
            time.sleep(self.report_ms / 1000.0)
        self.t.send_report(0, [])                 # all keys up

    def _quiet(self) -> float:
        return 0.15 + 25 * self.led_ms / 1000.0

    def _next(self, give_up: float):
        """The next decoder event before give_up (or before a gap, once a reply is flowing)."""
        while True:
            now = time.monotonic()
            end = min(give_up, now + self._quiet()) if self.decoder.flowing else give_up
            if end <= now:
                return ("bad",) if self.decoder.flowing else ("timeout",)
            try:
                leds = self.t.leds.get(timeout=end - now)
            except queue.Empty:
                continue
            ev = self.decoder.feed(leds)
            if ev is not None:
                return ev

    def _slower(self):
        self.report_ms = min(40.0, self.report_ms * 1.3)

    def announce(self):
        """Press F24 with all modifiers once: the oracle app takes this keyboard over for the link."""
        self.t.send_report(0xFF, [MAGIC_KEY])
        time.sleep(0.05)
        self.t.send_report(0, [])
        time.sleep(0.1)
        self.announced = True

    def _drain(self, first: int = 0):
        while not self.t.leds.empty():               # stale light updates
            self.decoder.feed(self.t.leds.get_nowait())
        self.decoder.reset(first)

    def request(self, payload: bytes, timeout: float = 120.0) -> bytes:
        with self.lock:
            return self._request(payload, timeout)

    def _request(self, payload: bytes, timeout: float) -> bytes:
        """Send one request and return the answer.

        A request that arrives cut short is resumed where the PS3 says it broke off; one that
        is lost is sent again. Answer blocks that check out are kept, and only the rest is
        asked for again (RESEND <block>). The tag on every answer must be this request's, so
        an old answer is never taken for a new one."""
        if not self.announced:
            self.announce()
        if self.fast_led_ms is None:
            self.fast_led_ms, self.fast_report_ms = self.led_ms, self.report_ms
        tag = request_tag(payload)
        blocks: dict[int, bytes] = {}
        header = None                    # (length, crc16) of this request's answer
        fetch = False                    # the PS3 has the answer: fetch blocks, don't resend
        resume = 0
        fails = 0
        misses = 0
        in_r = out_r = 0                 # trouble with this request on the way in / out
        while fails < 16:
            first = min(set(range(len(blocks) + 1)) - set(blocks)) if fetch else 0
            msg = CMD_RESEND + first.to_bytes(2, "big") if fetch else payload
            self._drain(first)
            self._send(msg, 0 if fetch else resume)
            resume = 0
            give_up = time.monotonic() + 0.4 + 6 * self.led_ms / 1000.0 + 0.05 * misses
            ev = self._next(give_up)
            if ev[0] != "sync":
                fails += 1
                if self.decoder.heard:           # lights changed but no sync: lost on the way back
                    out_r += 1
                    self._maybe_pace(out_r)
                    continue
                misses += 1
                in_r += 1
                if in_r >= 2:
                    self._slower()
                if misses % 4 == 0:              # the app may have restarted: announce again
                    self.announce()
                continue
            # The PS3 has the message. Header next (after the work, for a new request).
            ev = self._next(time.monotonic() + (timeout if not fetch else 2.0 + self._quiet()))
            if ev[0] != "header":
                fails += 1
                if ev[0] == "bad":               # it arrived (the header was damaged): fetch it
                    fetch = True
                    out_r += 1
                    self._maybe_pace(out_r)
                continue
            _, rtag, length, crc = ev
            got: dict[int, bytes] = {}
            progress = False
            while True:
                if self.decoder.state == "end":
                    break
                ev = self._next(time.monotonic() + self._quiet())
                if ev[0] != "block":
                    break
                got[ev[1]] = ev[2]
            if rtag != tag:
                status = got.get(0, b"\xff")
                if rtag == 0 and status[0] == ERR_RETRY and length == 3:
                    if not fetch:                # the request arrived cut short: resume it
                        resume = int.from_bytes(status[1:3], "big")
                    in_r += 1
                    if in_r >= 2:
                        self._slower()
                    fails += 1
                    continue
                fails += 1                       # an old answer: the request itself didn't arrive
                fetch, blocks, header = False, {}, None
                continue
            if header != (length, crc):
                blocks, header = {}, (length, crc)
            for i, data in got.items():
                if i not in blocks:
                    blocks[i] = data
                    progress = True
            nblocks = -(-length // BLOCK)
            if len(blocks) == nblocks:
                body = b"".join(blocks[i] for i in range(nblocks))
                if crc16(body) != crc:           # a block passed its crc8 by chance: start over
                    blocks, header, fetch = {}, None, True
                    fails += 1
                    continue
                self._went_well(in_r, out_r)
                return body
            fetch = True
            if progress:
                fails = max(0, fails - 1)
            else:
                fails += 1
            out_r += 1
            self._maybe_pace(out_r)
        raise LinkError("the PS3 didn't answer over Bluetooth; is the oracle app running and the "
                        "PS3 connected?")

    def _maybe_pace(self, out_r: int):
        self.clean = 0
        if out_r >= 3 and self.led_ms < 40:
            self._pace(min(40, self.led_ms * 3 // 2 + 1))   # updates may come too fast for the PS3

    def _went_well(self, in_r: int, out_r: int):
        """Speed back up after requests that needed no second try (slowed down by _slower and
        _pace when they did): random losses don't keep the link slow for long."""
        if in_r == 0:
            self.report_ms = max(self.fast_report_ms, self.report_ms * 0.85)
        self.clean = self.clean + 1 if out_r == 0 else 0
        if self.clean >= 8 and self.led_ms > self.fast_led_ms:
            self.clean = 0
            self._pace(max(self.fast_led_ms, self.led_ms - 1))

    def _pace(self, ms: int):
        """Change the light update interval (the PS3 may skip updates that come too fast).
        The PS3 sets it as soon as the request arrives, so the sync is enough: the reply
        itself, sent at the new pace, is not waited for."""
        if ms == self.led_ms:
            return
        msg = CMD_PACE + bytes([ms])
        for _ in range(6):
            self._drain()
            self._send(msg)
            if self._next(time.monotonic() + 0.4 + 6 * max(ms, self.led_ms) / 1000.0)[0] == "sync":
                self.led_ms = ms
                return


# ------------------------------------------------- the console's request rules
# Python copies of oracle_common.c's parsing, used only to echo inputs in replies;
# the PS3 returns a CRC of what *it* parsed and a mismatch is reported, never guessed.

def c_u64(tok) -> int | None:
    """strtoull(tok, &end, 0) over the whole token, as json_get_u64 does; None if rejected."""
    if isinstance(tok, bool) or tok is None:
        return None
    s = str(tok) if not isinstance(tok, float) else repr(tok)
    s = s.lstrip(" \t\n\r\f\v")
    if s.startswith("-") or not s:
        return None
    if s.startswith("+"):
        s = s[1:]
    try:
        if s[:2].lower() == "0x":
            v = int(s[2:], 16) if s[2:] else None
        elif len(s) > 1 and s[0] == "0":
            v = int(s, 8)
        else:
            v = int(s, 10) if s.isdigit() else None
    except ValueError:
        return None
    return v if v is not None and v < (1 << 64) else None


def f64_bits(tok) -> int | None:
    s = str(tok) if not isinstance(tok, float) else repr(tok)
    if s[:2].lower() == "0x":
        h = s[2:]
        if not re.fullmatch(r"[0-9a-fA-F]+", h or "x"):
            return None
        if len(h) == 16:
            return int(h, 16)
        if len(h) == 8:
            w = int(h, 16)
            sign = (w >> 31) << 63
            e, m = (w >> 23) & 0xFF, w & 0x7FFFFF
            if e == 0xFF:
                return sign | (0x7FF << 52) | (m << 29)
            if e == 0:
                if m == 0:
                    return sign
                e = 1
                while not (m & 0x800000):
                    m <<= 1
                    e -= 1
                m &= 0x7FFFFF
            return sign | ((e - 127 + 1023) << 52) | (m << 29)
        return None
    try:
        return struct.unpack(">Q", struct.pack(">d", float(s)))[0]
    except (ValueError, OverflowError):
        return None


def parse_state(body: dict):
    """(op name, imm list, state dict) the way the console reads /exec and /sweep, or raises ValueError."""
    op, imm = body.get("op"), body.get("imm", [])   # checked by the PS3, which also picks the op
    st = {"vr": [bytes(16)] * 4, "fpr": [0] * 4, "gpr": [0] * 4, "fpscr": 0, "vscr": 0x00010000, "xer": 0, "cr": 0}
    for i, k in enumerate(("vd", "va", "vb", "vc")):
        if k in body:
            h = str(body[k])
            h = h[2:] if h[:2].lower() == "0x" else h
            if not re.fullmatch(r"[0-9a-fA-F]{32}", h):
                raise ValueError("vector operands are 32 hex digits")
            st["vr"] = st["vr"][:i] + [bytes.fromhex(h)] + st["vr"][i + 1:]
    for i, k in enumerate(("fd", "fa", "fb", "fc")):
        if k in body:
            v = f64_bits(body[k])
            if v is None:
                raise ValueError("float operands: a number, or 0x + 8 or 16 hex digits")
            st["fpr"][i] = v
    for i, k in enumerate(("rd", "ra", "rb", "rc")):
        if k in body:
            v = c_u64(body[k])
            if v is None:
                raise ValueError("integer operands: unsigned, decimal or 0x hex")
            st["gpr"][i] = v
    for k in ("fpscr", "vscr", "xer", "cr"):
        if k in body:
            v = c_u64(body[k])
            if v is None:
                raise ValueError("fpscr, vscr, xer and cr are unsigned, decimal or 0x hex")
            st[k] = v
    st["fpscr"] &= FPSCR_IN_MASK
    st["vscr"] &= 0xFFFFFFFF
    st["cr"] &= 0xFFFFFFFF
    return op, imm, st


def state_crc(st: dict) -> int:
    buf = b"".join(st["vr"]) + b"".join(x.to_bytes(8, "big") for x in st["fpr"]) + \
        b"".join(x.to_bytes(8, "big") for x in st["gpr"]) + st["fpscr"].to_bytes(4, "big") + \
        st["vscr"].to_bytes(4, "big") + st["xer"].to_bytes(8, "big") + st["cr"].to_bytes(4, "big")
    return zlib.crc32(buf) & 0xFFFFFFFF


def take_outputs(data: bytes, pos: int) -> tuple[dict, int]:
    """A flags byte, then each output that differs from its input (see oracle_common.c put_outputs)."""
    if pos >= len(data):
        raise LinkError("short answer from the PS3")
    flags = data[pos]
    pos += 1
    out = {}
    for bit, key, size in ((1, "vd", 16), (2, "fd", 8), (4, "rd", 8), (8, "cr", 4), (16, "xer", 8),
                           (32, "fpscr", 4), (64, "vscr", 4)):
        if flags & bit:
            if pos + size > len(data):
                raise LinkError("short answer from the PS3")
            raw = data[pos:pos + size]
            out[key] = raw if key == "vd" else int.from_bytes(raw, "big")
            pos += size
    return out, pos


def c_g(x: float, digits: int) -> str:
    """printf("%.<digits>g") as the console prints it (including -nan)."""
    if math.isnan(x):
        return "-nan" if math.copysign(1.0, x) < 0 else "nan"
    return f"{x:.{digits}g}"


def exec_json(target: str, op: T.Op, index: int, st: dict, out: dict) -> str:
    """The /exec reply, byte for byte as oracle_common.c's handle_exec_json writes it."""
    vr = list(st["vr"])
    fpr, gpr = list(st["fpr"]), list(st["gpr"])
    if "vd" in out:
        vr[0] = out["vd"]
    if "fd" in out:
        fpr[0] = out["fd"]
    if "rd" in out:
        gpr[0] = out["rd"]
    cr = out.get("cr", st["cr"])
    xer = out.get("xer", st["xer"])
    fpscr = out.get("fpscr", st["fpscr"])
    vscr = out.get("vscr", st["vscr"])
    lanes = [struct.unpack(">f", vr[0][i * 4:i * 4 + 4])[0] for i in range(4)]
    fdv = struct.unpack(">d", fpr[0].to_bytes(8, "big"))[0]
    imm = "[" + ",".join(str(x) for x in op.imm) + "]"
    return ('{"target":"%s","op":"%s","imm":%s,"index":%d,"word":"0x%08x",'
            '"vd":"%s","va":"%s","vb":"%s","vc":"%s",'
            '"vd_f32":["%s","%s","%s","%s"],'
            '"fd":"0x%016x","fa":"0x%016x","fb":"0x%016x","fc":"0x%016x",'
            '"fd_value":"%s",'
            '"rd":"0x%016x","ra":"0x%016x","rb":"0x%016x","rc":"0x%016x",'
            '"cr":"0x%08x","xer":"0x%016x","fpscr":"0x%08x","vscr":"0x%08x"}') % (
        target, op.name, imm, index, op.word, *(v.hex() for v in vr), *(c_g(x, 9) for x in lanes),
        *fpr, c_g(fdv, 17), *gpr, cr, xer, fpscr, vscr)


# ------------------------------------------------------------------- oracle

class Oracle:
    """Oracle requests over the link, answered in the console's own reply formats."""

    def __init__(self, link: Link, key: str):
        self.link = link
        self.key = key
        self.info: dict | None = None
        self.ops: list[T.Op] = []
        self.lock = threading.Lock()

    def _call(self, payload: bytes, timeout: float = 120.0) -> bytes:
        for _ in range(2):
            ans = self.link.request(payload, timeout)
            if ans[0] == ERR_AUTH and payload[:1] != CMD_HELLO:
                self.hello()                     # new session (the app restarted): log in, try again
                continue
            return ans
        return ans

    def hello(self) -> dict:
        ans = self.link.request(CMD_HELLO + self.key.encode("ascii"), 30.0)
        if ans[0] == ERR_LOCKED:
            raise LinkError("the PS3 locked the link after wrong keys; wait and try again")
        if ans[0] != OK or len(ans) < 12:
            raise LinkError("the PS3 refused the key (check PS3_API_KEY)")
        target = "ps3" if ans[1] == 0 else "x360"
        th = ans[2:10].hex()
        count = int.from_bytes(ans[10:12], "big")
        ops = T.table(target)
        if T.table_hash(ops) != th or len(ops) != count:
            raise LinkError(f"the PS3 runs instruction table {th}; this folder has {T.table_hash(ops)}. "
                            "Rebuild and reinstall the app from this folder.")
        self.info, self.ops = {"target": target, "hash": th, "count": count}, ops
        return self.info

    def ensure(self):
        if self.info is None:
            self.hello()

    @staticmethod
    def _err(ans: bytes) -> str:
        text = ans[1:].decode("utf-8", "replace")
        try:
            return json.loads(text).get("error", text)
        except ValueError:
            return text or "request refused"

    def exec_(self, body_text: str) -> tuple[int, str]:
        self.ensure()
        try:
            body = json.loads(body_text)
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return 400, '{"error":"missing op"}'
        try:
            _, _, st = parse_state(body)
        except ValueError:
            st = None
        ans = self._call(CMD_EXEC + body_text.encode("utf-8"))
        if ans[0] != OK:
            return (400 if ans[0] == ERR_REQ else 503), json.dumps({"error": self._err(ans)})
        index = int.from_bytes(ans[1:3], "big")
        crc = int.from_bytes(ans[3:7], "big")
        if index >= len(self.ops):
            raise LinkError("bad op index from the PS3")
        op = self.ops[index]
        if st is None or state_crc(st) != crc:
            return 400, ('{"error":"the PS3 read these operands differently from this bridge; '
                         'send plain values (hex strings, decimal numbers)"}')
        out, _ = take_outputs(ans, 7)
        return 200, exec_json(self.info["target"], op, index, st, out)

    def sweep(self, body_text: str) -> tuple[int, str]:
        self.ensure()
        try:
            body = json.loads(body_text)
            seed = c_u64(body.get("seed", 1))
            start = c_u64(body.get("start", 0))
            count = c_u64(body.get("count"))
        except (ValueError, AttributeError):
            return 400, '{"error":"missing op"}'
        ans = self._call(CMD_SWEEP + body_text.encode("utf-8"), 900.0)
        if ans[0] != OK:
            return (400 if ans[0] == ERR_REQ else 503), json.dumps({"error": self._err(ans)})
        index = int.from_bytes(ans[1:3], "big")
        field = struct.unpack(">b", ans[3:4])[0]
        h = int.from_bytes(ans[4:12], "big")
        ms = int.from_bytes(ans[12:16], "big")
        names = ["vd", "va", "vb", "vc", "fd", "fa", "fb", "fc", "rd", "ra", "rb", "rc"]
        if None in (seed, start, count) or index >= len(self.ops) or field >= len(names):
            raise LinkError("sweep answer doesn't match the request")
        return 200, ('{"target":"%s","op":"%s","index":%d,"mode":"%s","field":"%s","seed":"0x%016x",'
                     '"start":%d,"count":%d,"hash":"0x%016x","ms":%d}') % (
            self.info["target"], self.ops[index].name, index, "counter" if field >= 0 else "random",
            names[field] if field >= 0 else "", seed, start, count, h, ms)

    def exec_bin(self, body: bytes) -> tuple[int, bytes, str]:
        self.ensure()
        if not body or len(body) % 160 or len(body) // 160 > 400:
            return 400, b'{"error":"body must be 1-400 records of 160 bytes"}', "application/json"
        recs = [body[i:i + 160] for i in range(0, len(body), 160)]
        out = bytearray()
        i = 0
        while i < len(recs):
            # As many records as fit in one request and one answer.
            req, chunk, ans_size = bytearray(), [], 3
            while i < len(recs):
                packed = self._pack_record(recs[i])
                need = 1 + 53                    # status + the largest possible changed-outputs block
                if chunk and (len(req) + len(packed) + 3 > MAX_MSG - 8 or ans_size + need > 2000):
                    break
                req += packed
                ans_size += need
                chunk.append(recs[i])
                i += 1
            ans = self._call(CMD_BATCH + len(chunk).to_bytes(2, "big") + bytes(req))
            if ans[0] != OK:
                return 400, json.dumps({"error": self._err(ans) or "batch refused"}).encode(), "application/json"
            pos = 3
            for rec in chunk:
                pos = self._unpack_record(rec, ans, pos, out)
        return 200, bytes(out), "application/octet-stream"

    def _pack_record(self, rec: bytes) -> bytes:
        idx = int.from_bytes(rec[0:4], "big")
        cr, fpscr, vscr = (int.from_bytes(rec[o:o + 4], "big") for o in (4, 8, 12))
        xer = int.from_bytes(rec[16:24], "big")
        fields = [rec[96 + 16 * k:112 + 16 * k] for k in range(4)] + \
                 [rec[56 + 8 * k:64 + 8 * k] for k in range(4)] + [rec[24 + 8 * k:32 + 8 * k] for k in range(4)] + \
                 [cr.to_bytes(4, "big"), xer.to_bytes(8, "big"), fpscr.to_bytes(4, "big"), vscr.to_bytes(4, "big")]
        defaults = [bytes(16)] * 4 + [bytes(8)] * 8 + [bytes(4), bytes(8), bytes(4), (0x00010000).to_bytes(4, "big")]
        mask, data = 0, b""
        for k, (v, d) in enumerate(zip(fields, defaults)):
            if v != d:
                mask |= 1 << k
                data += v
        return min(idx, 0xFFFF).to_bytes(2, "big") + mask.to_bytes(2, "big") + data  # 0xFFFF: no such op

    def _unpack_record(self, rec: bytes, ans: bytes, pos: int, out: bytearray) -> int:
        idx = int.from_bytes(rec[0:4], "big")
        status = ans[pos]
        pos += 1
        if status != 0 or idx >= len(self.ops):
            out += (1).to_bytes(4, "big") + bytes(156)
            return pos
        op = self.ops[idx]
        o, pos = take_outputs(ans, pos)
        r = bytearray(rec)
        r[0:4] = bytes(4)
        r[8:12] = (o.get("fpscr", int.from_bytes(rec[8:12], "big") & FPSCR_IN_MASK)).to_bytes(4, "big")
        if "cr" in o:
            r[4:8] = o["cr"].to_bytes(4, "big")
        if "vscr" in o:
            r[12:16] = o["vscr"].to_bytes(4, "big")
        if "xer" in o:
            r[16:24] = o["xer"].to_bytes(8, "big")
        if "rd" in o:
            r[24:32] = o["rd"].to_bytes(8, "big")
        if "fd" in o:
            r[56:64] = o["fd"].to_bytes(8, "big")
        r[88:92] = op.word.to_bytes(4, "big")
        r[92:96] = bytes(4)
        if "vd" in o:
            r[96:112] = o["vd"]
        out += r
        return pos

    def solve(self, expr: str) -> float:
        self.ensure()
        ans = self._call(CMD_SOLVE + expr.encode("utf-8"))
        if ans[0] != OK or len(ans) < 9:
            raise ValueError(self._err(ans))
        return struct.unpack(">d", ans[1:9])[0]


# ------------------------------------------------------------- local server

def make_handler(oracle: Oracle, key: str):
    page = (ROOT / "oracle" / "page.html").read_bytes()

    class H(BaseHTTPRequestHandler):
        server_version = "oracle-bt-bridge"

        def log_message(self, *a):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if ctype.startswith("text/html"):
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                                 "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _checks(self) -> bool:
            host = self.headers.get("Host", "")
            if not re.fullmatch(r"127\.0\.0\.1(:\d{1,5})?", host):
                self._send(403, b'{"error":"open http://127.0.0.1:PORT/ (not a host name)"}')
                return False
            origin = self.headers.get("Origin")
            if origin is not None and origin != f"http://{host}":
                self._send(403, b'{"error":"requests from other sites are refused"}')
                return False
            return True

        def _authed(self) -> bool:
            if hmac.compare_digest(self.headers.get("X-API-Key", "").encode(), key.encode()):
                return True
            self._send(401, b'{"error":"Invalid or missing X-API-Key"}')
            return False

        def do_GET(self):
            if not self._checks():
                return
            if self.path in ("/", "/index.html"):
                return self._send(200, page, "text/html; charset=utf-8")
            if not self._authed():
                return
            try:
                info = oracle.ensure() or oracle.info
                if self.path == "/ops":
                    return self._send(200, json.dumps({"target": info["target"], "model": "PlayStation 3 Cell PPU "
                                       "(Bluetooth)", "hash": info["hash"], "count": info["count"],
                                       "record_size": 160, "max_batch": 400}).encode())
                if self.path == "/ops-list":
                    return self._send(200, T.ops_json(info["target"]).encode())
                if self.path == "/api/status":
                    return self._send(200, json.dumps({"ip": "bluetooth", "port": self.server.server_port,
                                       "running": True, "requests": 0, "blocked": 0, "model": "PlayStation 3 Cell "
                                       "PPU (Bluetooth)", "oracle": {"target": info["target"], "hash": info["hash"],
                                                                    "ops": info["count"]}}).encode())
            except LinkError as e:
                return self._send(502, json.dumps({"error": str(e)}).encode())
            self._send(404, b'{"error":"Unknown endpoint"}')

        def do_POST(self):
            if not self._checks() or not self._authed():
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._send(400, b'{"error":"Invalid Content-Length"}')
            if n < 0 or n > 64000 + 4096:
                return self._send(413, b'{"error":"Request too large"}')
            body = self.rfile.read(n)
            try:
                if self.path == "/exec":
                    code, text = oracle.exec_(body.decode("utf-8", "replace"))
                    return self._send(code, text.encode())
                if self.path == "/sweep":
                    code, text = oracle.sweep(body.decode("utf-8", "replace"))
                    return self._send(code, text.encode())
                if self.path == "/exec-bin":
                    code, data, ctype = oracle.exec_bin(body)
                    return self._send(code, data, ctype)
                if self.path in ("/solve", "/verify"):
                    req = json.loads(body or b"{}")
                    lhs = oracle.solve(str(req.get("expression", "")))
                    if self.path == "/solve":
                        return self._send(200, json.dumps({"numeric": c_g(lhs, 15)}).encode())
                    rhs = oracle.solve(str(req.get("expected", "")))
                    diff = abs(lhs - rhs)
                    ok = diff <= 1e-9 * max(abs(lhs), abs(rhs)) or diff <= 1e-12
                    return self._send(200, ('{"is_correct":%s,"computed_numeric":"%s","difference":"%s"}' % (
                        "true" if ok else "false", c_g(lhs, 15), c_g(lhs - rhs, 15))).encode())
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e) or "bad request"}).encode())
            except LinkError as e:
                return self._send(502, json.dumps({"error": f"Bluetooth link: {e}"}).encode())
            self._send(404, b'{"error":"Unknown endpoint (over Bluetooth: /exec /sweep /exec-bin /solve /verify)"}')

    return H


# --------------------------------------------------- Bluetooth HID keyboard

HID_DESCRIPTOR = bytes([
    0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x85, 0x01,       # Generic Desktop, Keyboard, Application, Report ID 1
    0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x08, 0x81, 0x02,  # modifiers
    0x95, 0x01, 0x75, 0x08, 0x81, 0x01,                     # reserved byte
    0x05, 0x08, 0x19, 0x01, 0x29, 0x05, 0x95, 0x05, 0x75, 0x01, 0x91, 0x02,  # 5 LEDs
    0x95, 0x01, 0x75, 0x03, 0x91, 0x01,                     # LED padding
    0x05, 0x07, 0x19, 0x00, 0x2A, 0xFF, 0x00, 0x15, 0x00, 0x26, 0xFF, 0x00, 0x95, 0x06, 0x75, 0x08, 0x81, 0x00,
    0xC0,
])


def sdp_record() -> str:
    desc = HID_DESCRIPTOR.hex()
    return f"""<?xml version="1.0" encoding="UTF-8" ?>
<record>
  <attribute id="0x0001"><sequence><uuid value="0x1124" /></sequence></attribute>
  <attribute id="0x0004"><sequence>
    <sequence><uuid value="0x0100" /><uint16 value="0x0011" /></sequence>
    <sequence><uuid value="0x0011" /></sequence></sequence></attribute>
  <attribute id="0x0005"><sequence><uuid value="0x1002" /></sequence></attribute>
  <attribute id="0x0006"><sequence><uint16 value="0x656e" /><uint16 value="0x006a" /><uint16 value="0x0100" /></sequence></attribute>
  <attribute id="0x0009"><sequence><sequence><uuid value="0x1124" /><uint16 value="0x0100" /></sequence></sequence></attribute>
  <attribute id="0x000d"><sequence><sequence>
    <sequence><uuid value="0x0100" /><uint16 value="0x0013" /></sequence>
    <sequence><uuid value="0x0011" /></sequence></sequence></sequence></attribute>
  <attribute id="0x0100"><text value="Oracle Link Keyboard" /></attribute>
  <attribute id="0x0101"><text value="Keyboard" /></attribute>
  <attribute id="0x0102"><text value="oracle" /></attribute>
  <attribute id="0x0200"><uint16 value="0x0100" /></attribute>
  <attribute id="0x0201"><uint16 value="0x0111" /></attribute>
  <attribute id="0x0202"><uint8 value="0x40" /></attribute>
  <attribute id="0x0203"><uint8 value="0x00" /></attribute>
  <attribute id="0x0204"><boolean value="false" /></attribute>
  <attribute id="0x0205"><boolean value="true" /></attribute>
  <attribute id="0x0206"><sequence><sequence><uint8 value="0x22" /><text encoding="hex" value="{desc}" /></sequence></sequence></attribute>
  <attribute id="0x0207"><sequence><sequence><uint16 value="0x0409" /><uint16 value="0x0100" /></sequence></sequence></attribute>
  <attribute id="0x020b"><uint16 value="0x0100" /></attribute>
  <attribute id="0x020c"><uint16 value="0x0c80" /></attribute>
  <attribute id="0x020d"><boolean value="false" /></attribute>
  <attribute id="0x020e"><boolean value="true" /></attribute>
</record>"""


class HidKeyboard:
    """This PC as a Bluetooth HID keyboard (BlueZ). Needs root for the HID ports (PSMs 17 and 19)."""

    PSM_CTRL, PSM_INTR = 0x11, 0x13

    def __init__(self, adapter: str, state_file: Path):
        self.adapter = adapter
        self.state_file = state_file
        self.leds: queue.Queue = queue.Queue()
        self.ctrl = self.intr = None
        self.boot = False
        self.send_lock = threading.Lock()
        self.connected = threading.Event()

    # -- BlueZ (D-Bus): SDP record, agent, adapter settings
    def start_bluez(self, pair: bool):
        try:
            import asyncio
            from dbus_next import BusType, DBusError, Variant
            from dbus_next.aio import MessageBus
            from dbus_next.service import ServiceInterface, method
        except ImportError:
            raise SystemExit("dbus-next is missing: .runtime/env/bin/python -m pip install dbus-next==0.2.3 "
                             "(or pick Bluetooth in the builder's Settings, which installs it)")

        def dbus(fn, **types):
            """D-Bus method with signature types (set directly: this file postpones annotations)."""
            fn.__annotations__ = dict(types)
            return method()(fn)

        class Profile(ServiceInterface):
            def __init__(self):
                super().__init__("org.bluez.Profile1")

            def Release(self):
                pass

            def NewConnection(self, device, fd, props):
                pass

            def RequestDisconnection(self, device):
                pass

            Release = dbus(Release)
            NewConnection = dbus(NewConnection, device="o", fd="h", props="a{sv}")
            RequestDisconnection = dbus(RequestDisconnection, device="o")

        class Agent(ServiceInterface):
            """Pairing: shows or asks for the PS3's passkey on this terminal."""

            def __init__(self):
                super().__init__("org.bluez.Agent1")

            def Release(self):
                pass

            def RequestPinCode(self, device):
                return input("PIN shown on the TV (or 0000): ").strip() or "0000"

            def DisplayPinCode(self, device, pincode):
                print(f"PIN: {pincode}")

            def RequestPasskey(self, device):
                v = input("Passkey shown on the TV: ").strip()
                return int(v) if v.isdigit() else 0

            def DisplayPasskey(self, device, passkey, entered):
                print(f"Passkey: {passkey:06d}")

            def RequestConfirmation(self, device, passkey):
                if input(f"Does the TV show {passkey:06d}? [y/N] ").strip().lower() != "y":
                    raise DBusError("org.bluez.Error.Rejected", "not confirmed")

            def RequestAuthorization(self, device):
                pass

            def AuthorizeService(self, device, uuid):
                pass

            def Cancel(self):
                pass

            Release = dbus(Release)
            RequestPinCode = dbus(RequestPinCode, device="o", **{"return": "s"})
            DisplayPinCode = dbus(DisplayPinCode, device="o", pincode="s")
            RequestPasskey = dbus(RequestPasskey, device="o", **{"return": "u"})
            DisplayPasskey = dbus(DisplayPasskey, device="o", passkey="u", entered="q")
            RequestConfirmation = dbus(RequestConfirmation, device="o", passkey="u")
            RequestAuthorization = dbus(RequestAuthorization, device="o")
            AuthorizeService = dbus(AuthorizeService, device="o", uuid="s")
            Cancel = dbus(Cancel)

        async def setup():
            bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()
            bus.export("/oracle/hid", Profile())
            bus.export("/oracle/agent", Agent())
            intro = await bus.introspect("org.bluez", "/org/bluez")
            pm = bus.get_proxy_object("org.bluez", "/org/bluez", intro).get_interface("org.bluez.ProfileManager1")
            await pm.call_register_profile("/oracle/hid", "00001124-0000-1000-8000-00805f9b34fb", {
                "ServiceRecord": Variant("s", sdp_record()), "Role": Variant("s", "server"),
                "RequireAuthentication": Variant("b", True), "RequireAuthorization": Variant("b", False)})
            am = bus.get_proxy_object("org.bluez", "/org/bluez", intro).get_interface("org.bluez.AgentManager1")
            await am.call_register_agent("/oracle/agent", "KeyboardDisplay")
            await am.call_request_default_agent("/oracle/agent")
            path = f"/org/bluez/{self.adapter}"
            ai = await bus.introspect("org.bluez", path)
            props = bus.get_proxy_object("org.bluez", path, ai).get_interface("org.freedesktop.DBus.Properties")
            await props.call_set("org.bluez.Adapter1", "Powered", Variant("b", True))
            if pair:
                await props.call_set("org.bluez.Adapter1", "Alias", Variant("s", "Oracle Link Keyboard"))
                await props.call_set("org.bluez.Adapter1", "Pairable", Variant("b", True))
                await props.call_set("org.bluez.Adapter1", "DiscoverableTimeout", Variant("u", 180))
                await props.call_set("org.bluez.Adapter1", "Discoverable", Variant("b", True))
                print("Discoverable for 3 minutes: register 'Oracle Link Keyboard' on the PS3 now.")
            await asyncio.Event().wait()      # keep the D-Bus objects alive

        problem: list = []
        ready = threading.Event()

        async def guarded():
            try:
                await setup()
            except Exception as e:        # report it on the main thread
                problem.append(e)
                ready.set()

        def run():
            asyncio.run(guarded())
        threading.Thread(target=run, daemon=True).start()
        ready.wait(3.0)
        if problem:
            raise SystemExit(f"BlueZ refused the keyboard profile: {problem[0]}\n"
                             "Is bluetoothd running (with -P input, see --help) and are you root (sudo -E)?")
        # Keyboard device class (peripheral, keyboard), so the PS3 lists us as one.
        try:
            subprocess.run(
                ["btmgmt", "--index", self.adapter.replace("hci", ""), "class", "5", "64"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    # -- L2CAP channels
    def listen(self):
        socks = []
        for psm in (self.PSM_CTRL, self.PSM_INTR):
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((socket.BDADDR_ANY, psm))
            except PermissionError:
                raise SystemExit("Binding the HID ports needs root: run with sudo -E.")
            except OSError as e:
                raise SystemExit(f"HID port {psm} is taken ({e}). bluetoothd's input plugin is holding it: "
                                 "see step 2 in this script's help (--help).")
            s.listen(1)
            socks.append(s)
        threading.Thread(target=self._accept, args=socks, daemon=True).start()
        ps3 = self._saved_ps3()
        if ps3:
            threading.Thread(target=self._reconnect, args=(ps3,), daemon=True).start()

    def _saved_ps3(self) -> str | None:
        try:
            v = json.loads(self.state_file.read_text()).get("ps3")
            return v if re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", v or "") else None
        except (OSError, ValueError):
            return None

    def _save_ps3(self, addr: str):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.state_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"ps3": addr.upper()}, f)

    def _accept(self, sc, si):
        while True:
            c, addr = sc.accept()
            i, _ = si.accept()
            self._attach(c, i, addr[0])

    def _reconnect(self, addr: str):
        """After pairing, a keyboard connects to its host itself."""
        while not self.connected.is_set():
            try:
                c = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
                c.connect((addr, self.PSM_CTRL))
                i = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
                i.connect((addr, self.PSM_INTR))
                self._attach(c, i, addr)
                return
            except OSError:
                time.sleep(3.0)

    def _attach(self, c, i, addr: str):
        self.ctrl, self.intr = c, i
        self._save_ps3(addr)
        print(f"PS3 {addr} connected.", flush=True)
        self.connected.set()
        threading.Thread(target=self._read_ctrl, daemon=True).start()
        threading.Thread(target=self._read_intr, daemon=True).start()

    def _drop(self):
        self.connected.clear()
        for s in (self.ctrl, self.intr):
            try:
                s.close()
            except (OSError, AttributeError):
                pass
        print("PS3 disconnected; waiting for it to reconnect.", flush=True)
        ps3 = self._saved_ps3()
        if ps3:
            threading.Thread(target=self._reconnect, args=(ps3,), daemon=True).start()

    def _read_ctrl(self):
        sock = self.ctrl
        while True:
            try:
                d = sock.recv(64)
            except OSError:
                d = b""
            if not d:
                if sock is self.ctrl:
                    self._drop()
                return
            t, p = d[0] >> 4, d[0] & 0xF
            if t == 0x7:            # SET_PROTOCOL
                self.boot = p == 0
                sock.send(b"\x00")
            elif t == 0x5:          # SET_REPORT: output report = the lights
                if (p & 3) == 2 and len(d) >= 2:
                    self.leds.put(d[-1])
                sock.send(b"\x00")
            elif t == 0x4:          # GET_REPORT: an empty keyboard report
                sock.send(bytes([0xA0 | 1]) + (b"" if self.boot else b"\x01") + bytes(8))
            elif t == 0x6:          # GET_PROTOCOL
                sock.send(bytes([0xA0, 0 if self.boot else 1]))
            elif t == 0x1 and p == 5:   # HID_CONTROL VIRTUAL_CABLE_UNPLUG
                self._drop()
                return
            elif t in (0x9, 0xB):       # GET_IDLE / SET_IDLE
                sock.send(b"\xA0\x00" if t == 0x9 else b"\x00")
            else:
                sock.send(b"\x03")      # HANDSHAKE: unsupported request

    def _read_intr(self):
        sock = self.intr
        while True:
            try:
                d = sock.recv(64)
            except OSError:
                d = b""
            if not d:
                if sock is self.intr:
                    self._drop()
                return
            if d[0] == 0xA2 and len(d) >= 2:    # DATA, output: the lights
                self.leds.put(d[-1])

    def send_report(self, mods: int, keys: list[int]):
        if not self.connected.wait(timeout=30):
            raise LinkError("the PS3 isn't connected over Bluetooth")
        keys = list(keys)[:6] + [0] * (6 - min(6, len(keys)))
        payload = bytes([0xA1]) + (b"" if self.boot else b"\x01") + bytes([mods, 0]) + bytes(keys)
        with self.send_lock:
            try:
                self.intr.send(payload)
            except OSError as e:
                raise LinkError(f"Bluetooth send failed: {e}")


class PipeTransport:
    """Tests only: reports to a simulator over a pipe (8 bytes each), light values back (1 byte each)."""

    def __init__(self, wfd: int, rfd: int):
        self.wfd, self.rfd = wfd, rfd
        self.leds: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            d = os.read(self.rfd, 256)
            if not d:
                return
            for b in d:
                self.leds.put(b)

    def send_report(self, mods: int, keys: list[int]):
        keys = list(keys)[:6] + [0] * (6 - min(6, len(keys)))
        os.write(self.wfd, bytes([mods, len([k for k in keys if k])]) + bytes(keys))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--adapter", default="hci0", help="Bluetooth adapter (default hci0)")
    ap.add_argument("--port", type=int, default=8097, help="local port (127.0.0.1 only)")
    ap.add_argument("--pair", action="store_true", help="be discoverable for 3 minutes, to register with the PS3")
    ap.add_argument("--key-env", default="PS3_API_KEY", help="environment variable holding the PS3's API key")
    a = ap.parse_args(argv)
    key = os.environ.get(a.key_env, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,60}", key):
        raise SystemExit(f"Set {a.key_env} to the PS3's API key (sudo -E keeps it).")
    if not re.fullmatch(r"hci\d{1,2}", a.adapter):
        raise SystemExit("--adapter is like hci0")
    if not 1024 <= a.port <= 65535:
        raise SystemExit("--port must be 1024-65535")
    kb = HidKeyboard(a.adapter, ROOT / ".local_state" / "bt_link.json")
    kb.start_bluez(a.pair)
    kb.listen()
    oracle = Oracle(Link(kb), key)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(oracle, key))
    print(f"Bluetooth link ready: http://127.0.0.1:{a.port}/ (this PC only). Waiting for the PS3...", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
