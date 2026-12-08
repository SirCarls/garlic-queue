#!/usr/bin/env python3
"""USB link bridge: reach a console over a USB-to-serial cable instead of the network.

Wiring: two USB-to-TTL serial adapters (3.3 V), joined back to back. The console end
must have a Prolific PL2303 chip (USB id 067b:2303, often listed as "PL2303HX" or
"PL2303TA"); the PC end can be any chip Linux supports.

    console adapter TX  --[1 kΩ]-->  PC adapter RX
    console adapter RX  <--[1 kΩ]--  PC adapter TX
    console adapter GND -----------  PC adapter GND     (never connect the 5V / 3.3V / VCC pins)

The 1 kΩ resistors in the TX wires make a wiring mistake harmless (at most ~3 mA flows).
Set both adapters to 3.3 V. See "Wiring safely" in the README.

WARNING: never join the console and the PC with a plain USB cable (A-A, A-C, C-C or with plug
adapters). Both are USB hosts with 5 V on their ports; such a cable can damage a port and carries
no data. "USB data transfer" cables, FTDI null-modem cables and RS-232 (DB9) adapters don't work
for this link either. Check the console-end adapter with `lsusb`: it must be 067b:2303.

Plug one into the console (any USB port) and the other into the PC. The PC end
can be any USB-serial chip Linux knows (it shows up as /dev/ttyUSB0 or similar);
only the console end must be a PL2303.

Run this on the PC; it listens on 127.0.0.1 only and passes each HTTP request
over the cable, so everything else works unchanged with http://127.0.0.1:PORT:
the console's web page, tools/oracle_client.py, the builder and the MCP bridge.
The API key is still required and checked by the console. Nothing here touches
the network beyond this PC's own loopback address.

    python3 tools/usb_bridge.py --serial /dev/ttyUSB0 --port 8095
    python3 tools/oracle_client.py selftest --x360 http://127.0.0.1:8095

Your user needs access to the serial device (on most Linux systems: be in the
"dialout" group, then log in again).

Bluetooth adapter instead of a cable: plug a USB Bluetooth adapter into the
console (any plain, standard one; a cheap CSR8510 "Bluetooth 4.0" dongle,
0a12:0001, is the safe pick). The TV shows its address once it is
ready; the PC connects to it as an ordinary Bluetooth serial port, no pairing:

    python3 tools/usb_bridge.py --bluetooth 00:1A:7D:DA:71:13 --port 8095

This works on Linux and Windows with the PC's own Bluetooth (built in or a
second USB adapter). If the PC asks for a PIN, it is the one on the TV.

The framing (oracle/link.h) has a CRC on every frame and an ACK for every frame
the PC sends, so lost or damaged bytes are sent again instead of giving wrong results.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import select
import socket
import sys
import threading
import time
import zlib

try:  # serial ports are Linux only; the Bluetooth adapter link also works on Windows
    import fcntl
    import termios
    import tty
except ImportError:
    fcntl = termios = tty = None

T_RESET, T_DATA, T_LAST, T_RESEND = 0x01, 0x02, 0x03, 0x04
T_ACK, T_NAK, T_RDATA, T_RLAST = 0x81, 0x82, 0x83, 0x84
MAX_IN, MAX_OUT = 256, 514
MAX_REQUEST = 1 << 20


def frame(ftype: int, seq: int, data: bytes = b"") -> bytes:
    hdr = bytes([ftype, seq & 0xFF]) + len(data).to_bytes(2, "big")
    return b"\xa5\x5a" + hdr + data + (zlib.crc32(hdr + data) & 0xFFFFFFFF).to_bytes(4, "big")


class LinkError(Exception):
    pass


class Link:
    """One request at a time over a byte stream: a serial port (or a pty in tests) given as a file
    descriptor, or a connected socket (the Bluetooth adapter link)."""

    def __init__(self, fd, ack_timeout: float = 0.5, retries: int = 10):
        self.fd = fd
        self.sock = fd if isinstance(fd, socket.socket) else None
        self.dead = False   # the device went away (unplugged): a new Link is needed
        self.ack_timeout = ack_timeout
        self.retries = retries
        self.buf = bytearray()
        self.bad_frames = 0
        self.lock = threading.Lock()

    # ---- bytes
    def _write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            _, w, _ = select.select([], [self.fd], [], 5.0)
            if not w:
                raise LinkError("serial write timed out")
            try:
                n = self.sock.send(view) if self.sock else os.write(self.fd, view)
            except BlockingIOError:
                continue
            except OSError as e:
                self.dead = True
                raise LinkError(f"serial write failed: {e}") from e
            view = view[n:]

    def _read_frame(self, deadline: float):
        """The next good frame as (type, seq, payload), or None at the deadline."""
        while True:
            f = self._parse()
            if f is not None:
                return f
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            r, _, _ = select.select([self.fd], [], [], min(left, 0.25))
            if r:
                try:
                    chunk = self.sock.recv(65536) if self.sock else os.read(self.fd, 65536)
                except BlockingIOError:
                    continue
                except OSError as e:
                    self.dead = True
                    raise LinkError(f"serial read failed: {e}") from e
                if not chunk:
                    self.dead = True
                    raise LinkError("serial port closed")
                self.buf += chunk

    def _parse(self):
        b = self.buf
        while True:
            i = b.find(b"\xa5\x5a")
            if i < 0:
                del b[:max(0, len(b) - 1)]
                return None
            del b[:i]
            if len(b) < 6:
                return None
            n = int.from_bytes(b[4:6], "big")
            if n > MAX_OUT:
                del b[:2]
                self.bad_frames += 1
                continue
            if len(b) < 6 + n + 4:
                # Not complete yet. But a damaged length could make us wait for bytes that belong to
                # later frames: if a whole, valid frame starts further on, drop the false start.
                if self._valid_frame_after(b):
                    del b[:2]
                    self.bad_frames += 1
                    continue
                return None
            body = bytes(b[2:6 + n])
            crc = int.from_bytes(b[6 + n:10 + n], "big")
            if zlib.crc32(body) & 0xFFFFFFFF != crc:
                del b[:2]
                self.bad_frames += 1
                continue
            del b[:10 + n]
            return body[0], body[1], body[4:]

    @staticmethod
    def _valid_frame_after(b: bytearray) -> bool:
        j = b.find(b"\xa5\x5a", 2)
        while j >= 0:
            if len(b) - j >= 10:
                n = int.from_bytes(b[j + 4:j + 6], "big")
                if n <= MAX_OUT and len(b) - j >= 10 + n:
                    body = bytes(b[j + 2:j + 6 + n])
                    if zlib.crc32(body) & 0xFFFFFFFF == int.from_bytes(b[j + 6 + n:j + 10 + n], "big"):
                        return True
            j = b.find(b"\xa5\x5a", j + 2)
        return False

    def _flush_input(self) -> None:
        if self.sock is None and termios is not None:
            try:
                termios.tcflush(self.fd, termios.TCIFLUSH)
            except termios.error:
                pass
        while select.select([self.fd], [], [], 0)[0]:
            try:
                if not (self.sock.recv(65536) if self.sock else os.read(self.fd, 65536)):
                    break
            except BlockingIOError:
                break
        self.buf.clear()

    # ---- protocol
    def _send_acked(self, ftype: int, seq: int, data: bytes, early: list) -> None:
        """Send one frame until the console ACKs it. Reply frames that arrive first are kept in `early`."""
        for _ in range(self.retries):
            self._write(frame(ftype, seq, data))
            deadline = time.monotonic() + self.ack_timeout
            while True:
                f = self._read_frame(deadline)
                if f is None:
                    break                       # no answer: send again
                t, s, payload = f
                mine = payload[:1] == bytes([self.tag])
                if t == T_ACK and s == seq & 0xFF and mine:
                    return
                if t == T_NAK and mine:
                    break                       # damaged on the way: send again
                if t in (T_RDATA, T_RLAST) and ftype == T_LAST and s == getattr(self, "tag", -1):
                    early.append(f)             # the request arrived; its ACK was lost
                    return
        raise LinkError("the console doesn't answer on the USB link (check the cable, the wiring and the baud rate)")

    def request(self, raw: bytes, timeout: float) -> bytes:
        if len(raw) > MAX_REQUEST:
            raise LinkError("request too large")
        with self.lock:
            self._flush_input()
            # A fresh tag per request: reply frames carry it, so a late reply to an earlier
            # (timed-out) request is never mistaken for this one.
            self.tag = (self.tag % 255) + 1 if hasattr(self, "tag") else secrets.randbelow(255) + 1
            early: list = []
            self._send_acked(T_RESET, self.tag, b"", early)
            chunks = [raw[i:i + MAX_IN] for i in range(0, len(raw), MAX_IN)] or [b""]
            self._send_window(chunks, early)
            return self._collect([f for f in early if f[1] == self.tag], timeout)

    def _send_window(self, chunks: list, early: list) -> None:
        """Send the request frames with several in flight (go-back-N on cumulative ACKs).

        The window starts at 4 frames and grows to 16 while nothing is lost; a loss halves
        it. 16 frames (about 4 KB) stay well inside the consoles' receive buffers."""
        n = len(chunks)
        frames = [frame(T_LAST if k == n - 1 else T_DATA, self.tag + 1 + k, c) for k, c in enumerate(chunks)]
        seq_of = [(self.tag + 1 + k) & 0xFF for k in range(n)]
        base = nxt = 0                  # first frame not yet acknowledged / next to send
        sent = 0                        # frames sent at least once (an ACK can cover any of them)
        window, good, stalls = 4, 0, 0
        rewound_at = -1                 # base we last went back to on a NAK (ignore the NAKs that follow)
        while base < n:
            while nxt < n and nxt - base < window:
                self._write(frames[nxt])
                nxt += 1
                sent = max(sent, nxt)
            f = self._read_frame(time.monotonic() + self.ack_timeout)
            if f is None:               # nothing back: send again from the first unacknowledged frame
                stalls += 1
                if stalls > self.retries:
                    raise LinkError("the console doesn't answer on the USB link (check the cable, the wiring "
                                    "and the baud rate)")
                nxt, window, rewound_at = base, max(1, window // 2), base
                continue
            t, s, payload = f
            if t in (T_ACK, T_NAK) and payload[:1] != bytes([self.tag]):
                continue                # left over from an earlier request
            ahead = (s - seq_of[base]) & 0xFF
            if t == T_ACK and ahead < sent - base:
                base += ahead + 1       # cumulative: everything up to s arrived
                nxt = max(nxt, base)
                stalls = 0
                good += ahead + 1
                if good >= window:
                    window, good = min(16, window + 1), 0
            elif t == T_NAK and ahead <= sent - base:
                base += ahead           # the console has everything before s; wants s next
                nxt = max(nxt, base)
                if base != rewound_at:
                    nxt, window, rewound_at, good = base, max(1, window // 2), base, 0
            elif t in (T_RDATA, T_RLAST) and s == self.tag:
                early.append(f)         # the reply has started, so the whole request arrived
                return

    def _resend(self, first: int, count: int) -> None:
        # Not waited for: the console may still be busy with the request and reads it afterwards.
        self._write(frame(T_RESEND, 0, first.to_bytes(2, "big") + min(count, 0xFFFF).to_bytes(2, "big")))

    def _collect(self, pending: list, timeout: float) -> bytes:
        got: dict[int, bytes] = {}
        total = None                    # known once the last frame arrives
        give_up = time.monotonic() + timeout
        wait = 2.0                      # before anything arrives: doubles, the console may be busy
        quiet_until = time.monotonic() + wait
        while True:
            f = pending.pop(0) if pending else self._read_frame(min(quiet_until, give_up))
            now = time.monotonic()
            if f is None:
                if now >= give_up:
                    raise LinkError("no reply from the console in time")
                if not got and total is None:
                    self._resend(0, 0xFFFF)
                    wait = min(wait * 2, 60.0)
                else:                       # ask only for what is missing
                    end = total if total is not None else max(got) + 1
                    k = 0
                    while k < end:
                        if k in got:
                            k += 1
                            continue
                        run = k
                        while k < end and k not in got:
                            k += 1
                        self._resend(run, k - run)
                    if total is None:
                        self._resend(end, 0xFFFF)   # and everything after the last one seen
                    wait = 0.3
                quiet_until = now + wait
                continue
            t, tag, payload = f
            if t not in (T_RDATA, T_RLAST) or tag != self.tag or len(payload) < 2:
                continue
            index = int.from_bytes(payload[:2], "big")
            got.setdefault(index, payload[2:])
            if t == T_RLAST:
                total = index + 1
            if total is not None and len(got) >= total and all(k in got for k in range(total)):
                return b"".join(got[k] for k in range(total))
            wait = 0.3
            quiet_until = now + wait


SERIAL_RE = re.compile(r"/dev/(tty[A-Za-z0-9_.-]+|serial/by-(id|path)/[A-Za-z0-9_.:+-]+)")


BT_ADDR_RE = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
BT_CHANNEL = 1  # oracle/btadapter.h: BTA_RFCOMM_CHANNEL


def open_bluetooth(addr: str, channel: int = BT_CHANNEL, timeout: float = 15.0) -> socket.socket:
    """Connect to a console's Bluetooth adapter link (an RFCOMM serial channel). Needs the PC's own
    Bluetooth; works for a normal user on Linux and Windows."""
    if not BT_ADDR_RE.fullmatch(addr):
        raise OSError(f"{addr!r} is not a Bluetooth address (like 00:1A:7D:DA:71:13, shown on the TV)")
    if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
        raise OSError("this Python has no Bluetooth sockets (Linux needs the Bluetooth headers when Python "
                      "was built; on Windows use Python 3.9 or newer)")
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    try:
        s.settimeout(timeout)
        s.connect((addr.upper(), channel))
        s.setblocking(False)
    except OSError as e:
        s.close()
        raise OSError(f"Bluetooth: couldn't connect to {addr} ({e}). Check that the oracle is running, the TV "
                      "shows the adapter as ready, and this PC's Bluetooth is on.") from e
    return s


def close_link(fd) -> None:
    if isinstance(fd, socket.socket):
        fd.close()
    else:
        os.close(fd)


def open_link(name: str, baud: int):
    """A serial port path, or a console's Bluetooth adapter address."""
    return open_bluetooth(name) if BT_ADDR_RE.fullmatch(name) else open_serial(name, baud)


def open_serial(path: str, baud: int) -> int:
    """Open a serial device raw at `baud`. Only /dev/tty* and /dev/serial/by-id|by-path/* names are accepted."""
    if not SERIAL_RE.fullmatch(path):
        raise OSError(f"{path} is not a serial device name (use /dev/ttyUSB0 or /dev/serial/by-id/...)")
    if termios is None:
        raise OSError("the USB link cable needs Linux; on Windows use the Bluetooth adapter link")
    speed = getattr(termios, f"B{baud}", None)
    if speed is None:
        raise OSError(f"baud rate {baud} isn't supported here")
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        if not os.isatty(fd):
            raise OSError(f"{path} is not a serial device")
        # Exclusive: a second bridge (or builder) opening the same port would steal half the bytes.
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OSError(f"{path} is already in use by another bridge or builder") from None
        if hasattr(termios, "TIOCEXCL"):
            fcntl.ioctl(fd, termios.TIOCEXCL)
        tty.setraw(fd)
        attrs = termios.tcgetattr(fd)
        attrs[2] |= termios.CLOCAL | termios.CREAD
        attrs[2] &= ~getattr(termios, "CRTSCTS", 0)
        attrs[2] &= ~termios.CSTOPB
        attrs[2] &= ~termios.PARENB
        attrs[4] = attrs[5] = speed
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except termios.error as e:
        os.close(fd)
        raise OSError(f"{path}: can't set it up as a serial port ({e})") from e
    except OSError:
        os.close(fd)
        raise
    return fd


def read_http_request(conn: socket.socket) -> bytes | None:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            return None
        data += chunk
        if len(data) > 65536:
            return None
    head, _, rest = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            try:
                length = int(value.strip())
            except ValueError:
                return None
        if name.strip().lower() == b"transfer-encoding":
            return None
    if length < 0 or length > MAX_REQUEST:
        return None
    while len(rest) < length:
        chunk = conn.recv(65536)
        if not chunk:
            return None
        rest += chunk
    return head + b"\r\n\r\n" + rest[:length]


def _handle(link: Link, conn: socket.socket, timeout: float) -> None:
    with conn:
        conn.settimeout(30)
        try:
            raw = read_http_request(conn)
            if raw is None:
                conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            reply = link.request(raw, timeout)
            conn.sendall(reply)
        except LinkError as e:
            msg = ('{"error":"USB link: ' + str(e).replace('"', "'") + '"}').encode()
            conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(msg)).encode() + b"\r\nConnection: close\r\n\r\n" + msg)
            print(f"[link] {e}", file=sys.stderr, flush=True)
        except OSError:
            pass


def listen_local(port: int) -> socket.socket:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))   # this PC only
    srv.listen(8)
    return srv


def serve_forever(srv: socket.socket, link: Link, timeout: float) -> None:
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            return                  # closed
        threading.Thread(target=_handle, args=(link, conn, timeout), daemon=True).start()


class PortInUse(OSError):
    pass


class Bridge:
    """A bridge running in the background (used by the builder)."""

    def __init__(self, serial: str, port: int, baud: int = 921600, timeout: float = 600.0):
        self.serial = serial
        self.fd = open_link(serial, baud)
        try:
            self.srv = listen_local(port)
        except OSError as e:
            close_link(self.fd)
            raise PortInUse(str(e)) from e
        self.port = port
        self.link = Link(self.fd)
        threading.Thread(target=serve_forever, args=(self.srv, self.link, timeout), daemon=True).start()

    def close(self) -> None:
        try:
            self.srv.close()
        finally:
            close_link(self.fd)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--serial", help="the PC end of the cable, e.g. /dev/ttyUSB0")
    where.add_argument("--bluetooth", metavar="ADDRESS",
                       help="the console's Bluetooth adapter address, shown on the TV (e.g. 00:1A:7D:DA:71:13)")
    ap.add_argument("--baud", type=int, default=921600, help="must match the console build (default 921600)")
    ap.add_argument("--port", type=int, default=8095, help="local port to listen on (127.0.0.1 only)")
    ap.add_argument("--timeout", type=float, default=600.0, help="seconds to wait for a reply (long sweeps)")
    a = ap.parse_args(argv)
    if not 1024 <= a.port <= 65535:
        raise SystemExit("--port must be 1024-65535")
    name = a.bluetooth or a.serial
    try:
        fd = open_bluetooth(a.bluetooth) if a.bluetooth else open_serial(a.serial, a.baud)
    except PermissionError:
        raise SystemExit(f"{a.serial}: permission denied. Add yourself to the 'dialout' group "
                         "(sudo usermod -aG dialout $USER) and log in again.")
    except OSError as e:
        raise SystemExit(f"{name}: {e}")
    try:
        srv = listen_local(a.port)
        how = "Bluetooth adapter link" if a.bluetooth else "USB link"
        print(f"{how} ready: open http://127.0.0.1:{a.port}/ (this PC only). Ctrl+C stops.", flush=True)
        serve_forever(srv, Link(fd), a.timeout)
    except KeyboardInterrupt:
        pass
    finally:
        close_link(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
