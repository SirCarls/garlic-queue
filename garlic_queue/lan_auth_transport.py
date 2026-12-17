"""Mutually-Authenticated, End-to-End Encrypted Local Transport (`GLK1`), Sealed `.gpkg` (`GLKPKG01`) & `Glk1HttpReverseProxy`.

Intended scope (important):
- `GLK1` (:8083) and sealed `.gpkg` archives protect **PC-to-PC LAN hops**, `Glk1HttpReverseProxy`,
  and authenticated helper endpoints.
- A jailbroken PS4 running GoldHEN does NOT speak `GLK1 :8083` natively; direct PS4 `.pkg` delivery
  uses 1-stream GoldHEN FTP (`:2121` -> `/data/pkg/`) on your private LAN or an exFAT USB drive.

Security & performance hardening:
1. Mutual 3-way `HMAC-SHA256` handshake (`GLKH` -> `GLKS` -> `GLKC`) with ±60s anti-replay window
   AND a bounded server-side handshake nonce replay cache.
2. `BLAKE2b-512` CTR keystream (using `.copy()` from a pre-keyed BLAKE2b state for fast multi-GB
   streaming) + `HMAC-SHA256` Encrypt-then-MAC over `(header || ciphertext)` with monotonic seq.
3. Uses mutable `bytearray` keys directly with `hashlib.blake2b` / `hmac.new` so `zero_bytearray()`
   wipes live key buffers on close.
4. Strict `MAX_FRAME_BYTES` bounds checking BEFORE allocating/reading in `unseal_pkg_bundle()`,
   preamble SHA-256 authentication, atomic `.part` -> `os.replace` writes, 600s upload socket
   timeout, and dual Master Killswitch enforcement (`MASTER_OFF` / `SUITE_OFF.flag`).
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import socketserver
import struct
import threading
import time
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.request

WIRE_MAGIC = b"GLK1"
WIRE_VERSION = 1
PKG_SEAL_MAGIC = b"GLKPKG01"
PKG_CHUNK_BYTES = 1024 * 1024  # 1 MiB streaming chunks
MAX_FRAME_BYTES = 16 * 1024 * 1024  # 16 MiB per frame safety cap
HANDSHAKE_WINDOW_SECONDS = 60
HANDSHAKE_SOCKET_TIMEOUT = 15.0
UPLOAD_SOCKET_TIMEOUT = 600.0

FLAG_JSON_RPC = 0x01
FLAG_BINARY_CHUNK = 0x02
FLAG_CLOSE = 0x04

_HEADER_STRUCT = struct.Struct(">4sBBHQ")
_LEN_STRUCT = struct.Struct(">I")
_CTR_STRUCT = struct.Struct(">Q")
_TAG_LEN = 32

ALLOWED_ARTIFACT_SUFFIXES = frozenset({
    ".pkg", ".xex", ".elf", ".elf32", ".self", ".sprx", ".xbe",
    ".wuhb", ".nro", ".bin", ".z64", ".irx", ".gpkg",
})

NON_GLK1_CONSOLE_PORTS: dict[int, str] = {
    21: "Plain console FTP (:21 — PS3/Xbox 360/PS2/Original Xbox/Wii U). Consoles do not speak GLK1 encryption.",
    80: "PS3 webMAN MOD HTTP (:80). Consoles do not speak GLK1 encryption.",
    2121: "PS4 GoldHEN / PS5 etaHEN FTP (:2121). Direct PS4/PS5 uploads use 1-stream FTP, not GLK1.",
    5000: "Nintendo Switch ftpd (:5000). Consoles do not speak GLK1 encryption.",
    8080: "Plain HTTP LLM / Console Oracle (:8080). Use http:// directly, not GLK1.",
    8082: "PS4 Oracle / Helper HTTP (:8082). Use http:// directly, not GLK1.",
    8091: "Host LAN Bridge HTTP (:8091). Use http:// directly, not GLK1.",
    9021: "PS5 elfldr raw TCP (:9021). Consoles do not speak GLK1 encryption.",
    9090: "PS4 BinLoader raw TCP (:9090). Consoles do not speak GLK1 encryption.",
    9999: "Xbox 360 Aurora NOVA REST HTTP (:9999). Consoles do not speak GLK1 encryption.",
    12800: "PS4 Remote Package Installer HTTP (:12800). Consoles do not speak GLK1 encryption.",
    28200: "Nintendo Switch hbmenu NetLoader (:28200). Consoles do not speak GLK1 encryption.",
}


def assert_glk1_port_safe(port: int) -> int:
    """Block accidentally pointing GLK1 PC-to-PC encryption at a direct console FTP/HTTP/payload port."""
    p = int(port)
    if not 1 <= p <= 65535:
        raise ValueError(f"Invalid GLK1 port: {p}")
    reason = NON_GLK1_CONSOLE_PORTS.get(p)
    if reason:
        raise ValueError(
            f"Refused GLK1 encrypted connection on port {p}: {reason} "
            "Reserve GLK1 (:8083) strictly for PC-to-PC relays."
        )
    return p


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


class _HandshakeReplayCache:
    """Thread-safe bounded anti-replay cache for GLKH handshake client nonces."""

    def __init__(self, max_entries: int = 4096, ttl_seconds: float = HANDSHAKE_WINDOW_SECONDS * 2.0) -> None:
        self._lock = threading.Lock()
        self._seen: OrderedDict[tuple[bytes, bytes], float] = OrderedDict()
        self._max_entries = max(64, int(max_entries))
        self._ttl = float(ttl_seconds)

    def check_and_record(self, key_id: bytes, client_nonce: bytes, now: float | None = None) -> bool:
        ts_now = time.time() if now is None else float(now)
        token = (bytes(key_id), bytes(client_nonce))
        with self._lock:
            cutoff = ts_now - self._ttl
            while self._seen:
                oldest_k, oldest_t = next(iter(self._seen.items()))
                if oldest_t < cutoff:
                    self._seen.pop(oldest_k, None)
                else:
                    break
            if token in self._seen:
                return False
            self._seen[token] = ts_now
            while len(self._seen) > self._max_entries:
                self._seen.popitem(last=False)
            return True


_DEFAULT_HANDSHAKE_REPLAY_CACHE = _HandshakeReplayCache()


def check_dual_killswitch(extra_roots: Sequence[Path | str] = ()) -> str | None:
    """Fail-closed check across env vars and flag files."""
    for env_name in ("GARLIC_MASTER_OFF", "GARLIC_SUITE_OFF"):
        if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
            return f"Master Killswitch engaged ({env_name}=1)"
    roots: list[Path] = [Path(r) for r in extra_roots if r]
    home = os.environ.get("GARLIC_QUEUE_HOME", "").strip()
    if home:
        roots.append(Path(home))
    roots.append(Path.cwd())
    for root in roots:
        for rel in (
            "MASTER_OFF",
            "SUITE_OFF.flag",
            "GARLIC_MASTER_OFF",
            "data/MASTER_OFF",
            ".garlic_portable/state/SUITE_OFF.flag",
        ):
            try:
                if (root / rel).exists():
                    return f"Master Killswitch flag present ({rel})"
            except OSError:
                continue
    return None


def zero_bytearray(buf: bytearray | None) -> None:
    """Overwrite sensitive key material in-place."""
    if isinstance(buf, bytearray):
        for i in range(len(buf)):
            buf[i] = 0


def is_private_or_loopback_ip(host: str) -> bool:
    """True strictly for RFC 1918 private IPv4, loopback, or 0.0.0.0 bind."""
    cleaned = (host or "").strip().strip("[]")
    if cleaned.lower() in ("localhost", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback)


def is_private_client_ip(host: str) -> bool:
    """True strictly for RFC 1918 private IPv4 or loopback peer addresses (never 0.0.0.0)."""
    cleaned = (host or "").strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback)


def resolve_app_secret(
    explicit_key: str | bytes | None = None,
    *,
    env_names: tuple[str, ...] = ("GARLIC_QUEUE_API_KEY", "PS4_API_KEY", "PS3_API_KEY", "X360_API_KEY", "GARLIC_LAN_SECRET"),
    key_server_name: str = "main",
) -> bytes:
    """Resolve the application pre-shared secret from explicit arg, env var, or `~/.config/garlic-queue/keys/`."""
    if explicit_key:
        raw = explicit_key.encode("utf-8") if isinstance(explicit_key, str) else bytes(explicit_key)
        raw = raw.strip()
        if len(raw) < 8:
            raise ValueError("Application authentication key must be at least 8 bytes.")
        return raw

    for env_name in env_names:
        val = os.environ.get(env_name, "").strip()
        if len(val) >= 8:
            return val.encode("utf-8")

    candidates: list[Path] = []
    if os.name == "nt" and os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "garlic-queue" / "keys")
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    candidates.append((Path(xdg) if xdg else (Path.home() / ".config")) / "garlic-queue" / "keys")

    for kdir in candidates:
        for fname in (f"{key_server_name}.key", "ps4.key", "ps3.key", "x360.key", "main.key"):
            kp = kdir / fname
            try:
                if kp.is_file() and not kp.is_symlink():
                    txt = kp.read_text(encoding="utf-8").strip().splitlines()[0].strip()
                    if len(txt) >= 8:
                        return txt.encode("utf-8")
            except (OSError, IndexError):
                continue

    raise ValueError(
        "No secret key set yet! Click 'Make My Secret Key' (or run `python3 -m garlic_queue.easy_connect key`)."
    )


def key_fingerprint(secret: bytes) -> str:
    """Short non-reversible 12-hex key identifier (never reveals the key)."""
    return hashlib.sha256(b"glk-key-id:" + secret).hexdigest()[:12]


def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int = 64) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out = bytearray()
    prev = b""
    counter = 1
    while len(out) < length:
        prev = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha256).digest()
        out.extend(prev)
        counter += 1
    return bytes(out[:length])


def _blake2b_keystream(enc_key: bytes | bytearray, nonce16: bytes, length: int) -> bytes:
    """Generate a BLAKE2b-512 CTR keystream using a cloned pre-keyed hasher for fast streaming."""
    if length <= 0:
        return b""
    key_view = memoryview(enc_key)[:64]
    base = hashlib.blake2b(nonce16, key=key_view, digest_size=64)
    pack_ctr = _CTR_STRUCT.pack
    blocks = (length + 63) // 64
    out = bytearray(blocks * 64)
    pos = 0
    for ctr in range(blocks):
        h = base.copy()
        h.update(pack_ctr(ctr))
        out[pos : pos + 64] = h.digest()
        pos += 64
    return bytes(memoryview(out)[:length])


def _xor_bytes(a: bytes, b: bytes) -> bytes:
    if not a:
        return b""
    ia = int.from_bytes(a, "big")
    ib = int.from_bytes(b, "big")
    return (ia ^ ib).to_bytes(len(a), "big")


class GarlicLanAEAD:
    """Directional Encrypt-then-MAC AEAD cipher with monotonic anti-replay sequence counters."""

    def __init__(self, tx_enc_key: bytes, tx_mac_key: bytes, rx_enc_key: bytes, rx_mac_key: bytes, session_salt: bytes) -> None:
        self._tx_enc = bytearray(tx_enc_key)
        self._tx_mac = bytearray(tx_mac_key)
        self._rx_enc = bytearray(rx_enc_key)
        self._rx_mac = bytearray(rx_mac_key)
        self._salt = bytes(session_salt)
        self._tx_seq = 0
        self._rx_seq = 0
        self._closed = False

    @classmethod
    def from_handshake(cls, secret: bytes, client_nonce: bytes, server_nonce: bytes, *, is_server: bool) -> "GarlicLanAEAD":
        salt = hashlib.sha256(b"GLK1-SESSION:" + client_nonce + server_nonce).digest()
        material = _hkdf_sha256(secret, salt, b"GLK1-KEYS-V1", 128)
        c2s_enc, c2s_mac = material[0:32], material[32:64]
        s2c_enc, s2c_mac = material[64:96], material[96:128]
        if is_server:
            return cls(s2c_enc, s2c_mac, c2s_enc, c2s_mac, salt[:16])
        return cls(c2s_enc, c2s_mac, s2c_enc, s2c_mac, salt[:16])

    def close(self) -> None:
        if not self._closed:
            zero_bytearray(self._tx_enc)
            zero_bytearray(self._tx_mac)
            zero_bytearray(self._rx_enc)
            zero_bytearray(self._rx_mac)
            self._closed = True

    def seal_frame(self, plaintext: bytes, *, flags: int = FLAG_JSON_RPC) -> bytes:
        if self._closed:
            raise RuntimeError("Session cipher is closed.")
        if len(plaintext) > MAX_FRAME_BYTES:
            raise ValueError(f"Plaintext frame exceeds {MAX_FRAME_BYTES} bytes.")
        seq = self._tx_seq
        self._tx_seq += 1
        header = _HEADER_STRUCT.pack(WIRE_MAGIC, WIRE_VERSION, flags & 0xFF, 0, seq)
        nonce16 = self._salt[:8] + seq.to_bytes(8, "big")
        ks = _blake2b_keystream(self._tx_enc, nonce16, len(plaintext))
        ct = _xor_bytes(plaintext, ks)
        tag = hmac.new(self._tx_mac, header + ct, hashlib.sha256).digest()
        body = header + ct + tag
        return _LEN_STRUCT.pack(len(body)) + body

    def open_frame(self, body: bytes) -> tuple[int, bytes]:
        if self._closed:
            raise RuntimeError("Session cipher is closed.")
        min_len = _HEADER_STRUCT.size + _TAG_LEN
        if len(body) < min_len or len(body) > MAX_FRAME_BYTES + min_len:
            raise ValueError("Invalid encrypted frame size.")
        header = body[: _HEADER_STRUCT.size]
        ct = body[_HEADER_STRUCT.size : -_TAG_LEN]
        tag = body[-_TAG_LEN:]
        magic, ver, flags, _, seq = _HEADER_STRUCT.unpack(header)
        if magic != WIRE_MAGIC or ver != WIRE_VERSION:
            raise ValueError("Invalid GLK1 frame header.")
        if seq != self._rx_seq:
            raise ValueError(f"Replay or out-of-order frame detected (expected seq={self._rx_seq}, got {seq}).")
        expected_tag = hmac.new(self._rx_mac, header + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("AEAD authentication tag mismatch (tampered or wrong application key).")
        self._rx_seq += 1
        nonce16 = self._salt[:8] + seq.to_bytes(8, "big")
        ks = _blake2b_keystream(self._rx_enc, nonce16, len(ct))
        return flags, _xor_bytes(ct, ks)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Peer closed socket mid-frame.")
        buf.extend(chunk)
    return bytes(buf)


def send_encrypted_frame(sock: socket.socket, cipher: GarlicLanAEAD, payload: bytes, *, flags: int = FLAG_JSON_RPC) -> None:
    sock.sendall(cipher.seal_frame(payload, flags=flags))


def recv_encrypted_frame(sock: socket.socket, cipher: GarlicLanAEAD) -> tuple[int, bytes]:
    raw_len = _recv_exact(sock, 4)
    (frame_len,) = _LEN_STRUCT.unpack(raw_len)
    if frame_len < (_HEADER_STRUCT.size + _TAG_LEN) or frame_len > MAX_FRAME_BYTES + 128:
        raise ValueError(f"Rejected out-of-bounds encrypted frame length: {frame_len}")
    body = _recv_exact(sock, frame_len)
    return cipher.open_frame(body)


def client_handshake(sock: socket.socket, secret: bytes) -> GarlicLanAEAD:
    c_nonce = secrets.token_bytes(16)
    ts = int(time.time())
    kid = key_fingerprint(secret).encode("ascii")
    helo = b"GLKH" + kid + struct.pack(">Q", ts) + c_nonce
    sock.sendall(helo)

    resp = _recv_exact(sock, 52)
    if not resp.startswith(b"GLKS"):
        raise PermissionError("Server rejected mutual-authentication handshake.")
    s_nonce = resp[4:20]
    s_proof = resp[20:52]
    expected_s_proof = hmac.new(
        secret,
        b"GLK1-SRV-AUTH:" + kid + struct.pack(">Q", ts) + c_nonce + s_nonce,
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(s_proof, expected_s_proof):
        raise PermissionError("Server authentication proof failed (spoofed server or mismatched app key).")

    c_proof = hmac.new(
        secret,
        b"GLK1-CLI-AUTH:" + kid + struct.pack(">Q", ts) + c_nonce + s_nonce,
        hashlib.sha256,
    ).digest()
    sock.sendall(b"GLKC" + c_proof)
    return GarlicLanAEAD.from_handshake(secret, c_nonce, s_nonce, is_server=False)


def server_handshake(
    sock: socket.socket,
    secret: bytes,
    *,
    replay_cache: _HandshakeReplayCache | None = None,
) -> GarlicLanAEAD:
    magic = _recv_exact(sock, 4)
    if magic != b"GLKH":
        raise PermissionError("Unauthenticated connection rejected (missing GLKH hello).")
    helo = magic + _recv_exact(sock, 36)
    kid = helo[4:16]
    (ts,) = struct.unpack(">Q", helo[16:24])
    c_nonce = helo[24:40]

    expected_kid = key_fingerprint(secret).encode("ascii")
    if not hmac.compare_digest(kid, expected_kid):
        raise PermissionError("Unknown application key_id.")
    now_s = int(time.time())
    if abs(now_s - ts) > HANDSHAKE_WINDOW_SECONDS:
        raise PermissionError("Handshake timestamp outside ±60s anti-replay window.")
    rc = replay_cache if replay_cache is not None else _DEFAULT_HANDSHAKE_REPLAY_CACHE
    if not rc.check_and_record(kid, c_nonce, now=float(now_s)):
        raise PermissionError("Replayed GLKH handshake nonce rejected.")

    s_nonce = secrets.token_bytes(16)
    s_proof = hmac.new(
        secret,
        b"GLK1-SRV-AUTH:" + kid + struct.pack(">Q", ts) + c_nonce + s_nonce,
        hashlib.sha256,
    ).digest()
    sock.sendall(b"GLKS" + s_nonce + s_proof)

    c_ack = _recv_exact(sock, 36)
    if not c_ack.startswith(b"GLKC"):
        raise PermissionError("Missing client mutual-auth confirmation.")
    c_proof = c_ack[4:36]
    expected_c_proof = hmac.new(
        secret,
        b"GLK1-CLI-AUTH:" + kid + struct.pack(">Q", ts) + c_nonce + s_nonce,
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(c_proof, expected_c_proof):
        raise PermissionError("Client authentication proof invalid.")
    return GarlicLanAEAD.from_handshake(secret, c_nonce, s_nonce, is_server=True)


def seal_pkg_bundle(
    src_pkg: Path | str,
    dst_gpkg: Path | str,
    *,
    secret: bytes,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ks = check_dual_killswitch()
    if ks:
        raise RuntimeError(ks)
    src = Path(src_pkg).expanduser().resolve()
    if src.is_symlink() or not src.is_file():
        raise FileNotFoundError(f"Source artifact not found: {src}")
    dst = Path(dst_gpkg).expanduser().resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")

    c_nonce = secrets.token_bytes(16)
    s_nonce = secrets.token_bytes(16)
    preamble = PKG_SEAL_MAGIC + c_nonce + s_nonce
    preamble_sha = hashlib.sha256(preamble).hexdigest()
    cipher = GarlicLanAEAD.from_handshake(secret, c_nonce, s_nonce, is_server=False)
    sha_plain = hashlib.sha256()
    total_plain = 0

    meta_obj = {
        "schema": 1,
        "orig_name": src.name,
        "size_bytes": src.stat().st_size,
        "preamble_sha256": preamble_sha,
        **(dict(metadata) if metadata else {}),
    }
    meta_bytes = json.dumps(meta_obj, separators=(",", ":")).encode("utf-8")

    try:
        with src.open("rb") as fin, tmp.open("wb") as fout:
            fout.write(preamble)
            fout.write(cipher.seal_frame(meta_bytes, flags=FLAG_JSON_RPC))
            while True:
                ks_now = check_dual_killswitch()
                if ks_now:
                    raise RuntimeError(ks_now)
                chunk = fin.read(PKG_CHUNK_BYTES)
                if not chunk:
                    break
                sha_plain.update(chunk)
                total_plain += len(chunk)
                fout.write(cipher.seal_frame(chunk, flags=FLAG_BINARY_CHUNK))
            footer = json.dumps({"sha256": sha_plain.hexdigest(), "bytes": total_plain}).encode("utf-8")
            fout.write(cipher.seal_frame(footer, flags=FLAG_CLOSE))
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        cipher.close()

    return {
        "ok": True,
        "sealed_path": str(dst),
        "orig_bytes": total_plain,
        "sealed_bytes": dst.stat().st_size,
        "plaintext_sha256": sha_plain.hexdigest(),
    }


def unseal_pkg_bundle(
    src_gpkg: Path | str,
    dst_pkg: Path | str,
    *,
    secret: bytes,
) -> dict[str, Any]:
    ks = check_dual_killswitch()
    if ks:
        raise RuntimeError(ks)
    src = Path(src_gpkg).expanduser().resolve()
    if src.is_symlink() or not src.is_file():
        raise FileNotFoundError(f"Sealed .gpkg not found: {src}")
    dst = Path(dst_pkg).expanduser().resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")

    with src.open("rb") as fin:
        preamble = fin.read(40)
        if len(preamble) != 40 or not preamble.startswith(PKG_SEAL_MAGIC):
            raise ValueError("Not a valid GLKPKG01 sealed package file.")
        c_nonce = preamble[8:24]
        s_nonce = preamble[24:40]
        expected_preamble_sha = hashlib.sha256(preamble).hexdigest()
        cipher = GarlicLanAEAD.from_handshake(secret, c_nonce, s_nonce, is_server=True)
        sha_plain = hashlib.sha256()
        total_written = 0
        meta: dict[str, Any] = {}
        min_frame = _HEADER_STRUCT.size + _TAG_LEN
        max_frame = MAX_FRAME_BYTES + 128
        try:
            with tmp.open("wb") as fout:
                while True:
                    ks_now = check_dual_killswitch()
                    if ks_now:
                        raise RuntimeError(ks_now)
                    raw_len = fin.read(4)
                    if not raw_len:
                        raise ValueError("Truncated GLKPKG01 stream (missing closing frame).")
                    if len(raw_len) != 4:
                        raise ValueError("Corrupt frame length in GLKPKG01.")
                    (flen,) = _LEN_STRUCT.unpack(raw_len)
                    if flen < min_frame or flen > max_frame:
                        raise ValueError(f"Rejected out-of-bounds GLKPKG01 frame length: {flen}")
                    body = fin.read(flen)
                    if len(body) != flen:
                        raise ValueError("Truncated frame body in GLKPKG01.")
                    flags, plain = cipher.open_frame(body)
                    if flags == FLAG_JSON_RPC and not meta:
                        meta = json.loads(plain.decode("utf-8"))
                        if "preamble_sha256" in meta and not hmac.compare_digest(
                            str(meta["preamble_sha256"]), expected_preamble_sha
                        ):
                            raise ValueError("GLKPKG01 preamble authentication mismatch!")
                    elif flags == FLAG_BINARY_CHUNK:
                        sha_plain.update(plain)
                        total_written += len(plain)
                        fout.write(plain)
                    elif flags == FLAG_CLOSE:
                        footer = json.loads(plain.decode("utf-8"))
                        if footer.get("sha256") != sha_plain.hexdigest() or int(footer.get("bytes", -1)) != total_written:
                            raise ValueError("Unsealed artifact SHA-256 or byte-count mismatch!")
                        break
            os.replace(tmp, dst)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        finally:
            cipher.close()

    return {
        "ok": True,
        "unsealed_path": str(dst),
        "bytes": total_written,
        "sha256": sha_plain.hexdigest(),
        "metadata": meta,
    }


class _ThreadedTcpServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class AuthenticatedLanServer:
    """Mutually-authenticated `GLK1` AEAD server for PC-to-PC relays, artifact staging & helpers."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8083,
        secret: bytes,
        handler_fn: Callable[[dict[str, Any]], dict[str, Any]],
        upload_dir: Path | str | None = None,
    ) -> None:
        if not is_private_or_loopback_ip(host):
            raise ValueError(f"Refusing non-LAN bind address {host!r}; only RFC 1918 LAN, 0.0.0.0, or loopback allowed.")
        self.host = host
        self.port = int(port)
        self.secret = secret
        self.handler_fn = handler_fn
        self.upload_dir = Path(upload_dir).resolve() if upload_dir else None
        self._replay_cache = _HandshakeReplayCache()
        self._srv: _ThreadedTcpServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        parent = self

        class _Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                if check_dual_killswitch():
                    return
                peer_ip = str(self.client_address[0] if self.client_address else "")
                if not is_private_client_ip(peer_ip):
                    return
                self.request.settimeout(HANDSHAKE_SOCKET_TIMEOUT)
                cipher: GarlicLanAEAD | None = None
                tmp_dest: Path | None = None
                try:
                    cipher = server_handshake(self.request, parent.secret, replay_cache=parent._replay_cache)
                    flags, raw = recv_encrypted_frame(self.request, cipher)
                    if flags != FLAG_JSON_RPC:
                        send_encrypted_frame(self.request, cipher, json.dumps({"ok": False, "error": "expected JSON RPC"}).encode("utf-8"))
                        return
                    req = json.loads(raw.decode("utf-8"))
                    op = str(req.get("op") or "").strip()

                    if op in ("pkg_upload", "artifact_upload"):
                        if parent.upload_dir is None:
                            send_encrypted_frame(self.request, cipher, json.dumps({"ok": False, "error": "artifact_upload not enabled"}).encode("utf-8"))
                            return
                        fname = Path(str(req.get("filename") or "upload.pkg")).name
                        if Path(fname).suffix.lower() not in ALLOWED_ARTIFACT_SUFFIXES:
                            send_encrypted_frame(self.request, cipher, json.dumps({"ok": False, "error": f"disallowed file suffix: {fname}"}).encode("utf-8"))
                            return
                        parent.upload_dir.mkdir(parents=True, exist_ok=True)
                        dest = (parent.upload_dir / fname).resolve()
                        if dest.parent != parent.upload_dir:
                            send_encrypted_frame(self.request, cipher, json.dumps({"ok": False, "error": "invalid upload path"}).encode("utf-8"))
                            return
                        self.request.settimeout(UPLOAD_SOCKET_TIMEOUT)
                        send_encrypted_frame(self.request, cipher, json.dumps({"ok": True, "ready": True}).encode("utf-8"))
                        h = hashlib.sha256()
                        total = 0
                        tmp_dest = dest.with_name(f".{dest.name}.{secrets.token_hex(4)}.part")
                        with tmp_dest.open("wb") as fout:
                            while True:
                                ks_now = check_dual_killswitch()
                                if ks_now:
                                    raise RuntimeError(ks_now)
                                cflags, cdata = recv_encrypted_frame(self.request, cipher)
                                if cflags == FLAG_BINARY_CHUNK:
                                    h.update(cdata)
                                    total += len(cdata)
                                    fout.write(cdata)
                                elif cflags == FLAG_CLOSE:
                                    done_meta = json.loads(cdata.decode("utf-8"))
                                    if done_meta.get("sha256") != h.hexdigest():
                                        tmp_dest.unlink(missing_ok=True)
                                        send_encrypted_frame(self.request, cipher, json.dumps({"ok": False, "error": "SHA-256 mismatch"}).encode("utf-8"))
                                        return
                                    os.replace(tmp_dest, dest)
                                    tmp_dest = None
                                    send_encrypted_frame(
                                        self.request,
                                        cipher,
                                        json.dumps({"ok": True, "saved": str(dest), "bytes": total, "sha256": h.hexdigest()}).encode("utf-8"),
                                    )
                                    return
                                else:
                                    tmp_dest.unlink(missing_ok=True)
                                    return

                    resp = parent.handler_fn(req)
                    send_encrypted_frame(self.request, cipher, json.dumps(resp).encode("utf-8"))
                except Exception:  # noqa: BLE001
                    if tmp_dest is not None:
                        tmp_dest.unlink(missing_ok=True)
                    return
                finally:
                    if cipher is not None:
                        cipher.close()

        self._srv = _ThreadedTcpServer((self.host, self.port), _Handler)
        self.port = int(self._srv.server_address[1])
        self._thread = threading.Thread(target=self._srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None


class Glk1HttpReverseProxy:
    """Wraps a loopback-only OpenAI-compatible LLM (`127.0.0.1:8080`) behind `GLK1` Mutual-Auth AEAD."""

    def __init__(
        self,
        *,
        upstream_url: str = "http://127.0.0.1:8080",
        secret: bytes,
        upstream_api_key: str = "",
        thermal_file: Path | str | None = None,
        listen_host: str = "0.0.0.0",
        listen_port: int = 8083,
    ) -> None:
        self.upstream_url = upstream_url.rstrip("/")
        self.upstream_api_key = upstream_api_key.strip()
        self.thermal_file = Path(thermal_file) if thermal_file else None
        self._server = AuthenticatedLanServer(
            host=listen_host,
            port=listen_port,
            secret=secret,
            handler_fn=self._handle_rpc,
        )

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.upstream_api_key:
            h["Authorization"] = f"Bearer {self.upstream_api_key}"
        return h

    def _handle_rpc(self, req: dict[str, Any]) -> dict[str, Any]:
        ks = check_dual_killswitch()
        if ks:
            return {"ok": False, "error": ks}
        op = str(req.get("op") or "").strip().lower()
        if op == "health":
            try:
                r = urllib.request.Request(self.upstream_url + "/health", headers=self._headers(), method="GET")
                with _LOCAL_OPENER.open(r, timeout=3.0) as resp:
                    return {"ok": 200 <= resp.status < 300, "status": resp.status}
            except urllib.error.HTTPError as e:
                return {"ok": e.code == 404, "status": e.code}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}

        if op == "thermal":
            if self.thermal_file and self.thermal_file.is_file():
                try:
                    return json.loads(self.thermal_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            return {"state": "full-speed", "governor": "on"}

        if op == "models":
            try:
                r = urllib.request.Request(self.upstream_url + "/v1/models", headers=self._headers(), method="GET")
                with _LOCAL_OPENER.open(r, timeout=5.0) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                ctx = None
                for m in data.get("data", []):
                    if isinstance(m, dict):
                        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
                        ctx = m.get("max_model_len") or meta.get("n_ctx") or m.get("context_length")
                        if isinstance(ctx, int) and ctx > 0:
                            break
                return {"ok": True, "context_tokens": ctx or 8192, "data": data.get("data", [])}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}

        if op == "chat_completions":
            body: dict[str, Any] = {
                "messages": req.get("messages") or [],
                "temperature": req.get("temperature", 0.2),
            }
            if req.get("max_tokens"):
                body["max_tokens"] = int(req["max_tokens"])
            if req.get("model"):
                body["model"] = str(req["model"])
            r = urllib.request.Request(
                self.upstream_url + "/v1/chat/completions",
                data=json.dumps(body).encode("utf-8"),
                headers=self._headers(),
                method="POST",
            )
            try:
                with _LOCAL_OPENER.open(r, timeout=600.0) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                choice = (data.get("choices") or [{}])[0]
                ans = (choice.get("message") or {}).get("content") or ""
                return {"ok": True, "answer": ans, "finish_reason": choice.get("finish_reason")}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}

        return {"ok": False, "error": f"Unknown GLK1 proxy op {op!r}"}

    def start(self) -> int:
        return self._server.start()

    def stop(self) -> None:
        self._server.stop()


@dataclass(frozen=True)
class AuthenticatedLanClient:
    """Client for mutually-authenticated, end-to-end encrypted `GLK1` LAN calls & artifact streaming (PC-to-PC)."""

    host: str
    port: int
    secret: bytes
    timeout: float = 15.0

    def __post_init__(self) -> None:
        if not is_private_client_ip(self.host):
            raise ValueError(f"Blocked non-LAN host {self.host!r}; only RFC 1918 LAN or loopback allowed.")
        assert_glk1_port_safe(self.port)

    def request_json(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        ks = check_dual_killswitch()
        if ks:
            raise RuntimeError(ks)
        with socket.create_connection((self.host, int(self.port)), timeout=float(self.timeout)) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            cipher = client_handshake(sock, self.secret)
            try:
                send_encrypted_frame(sock, cipher, json.dumps(dict(payload)).encode("utf-8"), flags=FLAG_JSON_RPC)
                _, raw = recv_encrypted_frame(sock, cipher)
                return json.loads(raw.decode("utf-8"))
            finally:
                cipher.close()

    def upload_artifact_encrypted(self, local_file: Path | str, *, remote_filename: str = "") -> dict[str, Any]:
        ks = check_dual_killswitch()
        if ks:
            raise RuntimeError(ks)
        src = Path(local_file).expanduser().resolve()
        if src.is_symlink() or not src.is_file():
            raise FileNotFoundError(f"Local artifact not found: {src}")
        fname = Path(remote_filename or src.name).name
        if Path(fname).suffix.lower() not in ALLOWED_ARTIFACT_SUFFIXES:
            raise ValueError(f"Unsupported artifact extension for {fname!r}")
        with socket.create_connection((self.host, int(self.port)), timeout=max(UPLOAD_SOCKET_TIMEOUT, float(self.timeout))) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            cipher = client_handshake(sock, self.secret)
            try:
                init_msg = {"op": "artifact_upload", "filename": fname, "size_bytes": src.stat().st_size}
                send_encrypted_frame(sock, cipher, json.dumps(init_msg).encode("utf-8"), flags=FLAG_JSON_RPC)
                _, ack_raw = recv_encrypted_frame(sock, cipher)
                ack = json.loads(ack_raw.decode("utf-8"))
                if not ack.get("ok"):
                    raise RuntimeError(f"Remote receiver refused upload: {ack.get('error')}")
                h = hashlib.sha256()
                total = 0
                with src.open("rb") as fin:
                    while True:
                        ks_now = check_dual_killswitch()
                        if ks_now:
                            raise RuntimeError(ks_now)
                        chunk = fin.read(PKG_CHUNK_BYTES)
                        if not chunk:
                            break
                        h.update(chunk)
                        total += len(chunk)
                        send_encrypted_frame(sock, cipher, chunk, flags=FLAG_BINARY_CHUNK)
                send_encrypted_frame(
                    sock,
                    cipher,
                    json.dumps({"sha256": h.hexdigest(), "bytes": total}).encode("utf-8"),
                    flags=FLAG_CLOSE,
                )
                _, done_raw = recv_encrypted_frame(sock, cipher)
                return json.loads(done_raw.decode("utf-8"))
            finally:
                cipher.close()

    def upload_pkg_encrypted(self, local_pkg: Path | str, *, remote_filename: str = "") -> dict[str, Any]:
        return self.upload_artifact_encrypted(local_pkg, remote_filename=remote_filename)
